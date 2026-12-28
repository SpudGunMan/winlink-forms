"""Winlink Express forms plugin (Ragtime).

Shows parsed Winlink Express HTML forms in a Ragtime tab and sends the
filled data — as a session message or a broadcast — via the plugin's own
send (an RMS Express XML 1.0 envelope in a Ragtime wire record). The HTML
forms are parsed read-only — never POSTed to the
form server.

The tab has a form picker (a menu, like a combo-box), Send/Broadcast/Print
buttons, and one control per editable input of the selected form:
text/textarea as an entry, select/radio-group as a choice row, checkbox as
a tick box, and hidden inputs as read-only notes in the bottom row.
Received forms open in a second tab with a receipt list, paged readable
content, and printing.
"""

import os
import re
import math
import tempfile
import webbrowser
from pathlib import Path
import base64
import datetime
import hashlib
import json

from ragtime_plugin import Plugin, ui

from . import defaults as _defaults
from . import forms as _forms
from . import printing as _printing
from . import receiver as _receiver
from . import sender as _sender
from . import storage as _storage
from . import templates as _templates
from . import wire as _wire
from . import aliases as _aliases

APP = 0xF002
NAME = "Winlink-Forms"
VERSION = "0.4.7"
TAB = "forms"
RECEIVED_TAB = "forms-received"

#: Ragtime allows 64 controls per section (toolbar/side/bottom).
_SECTION_BUDGET = 64

#: Control ids must match this; field names are sanitized into it.
_ID_RE = re.compile(r"[^A-Za-z0-9._:-]")

def _forms_folder(plugin):
    return os.path.join(plugin.plugin_dir, "forms")


def _find_html(root, display):
    """Resolve a `Form:` display name to an HTML file in `root`."""
    for candidate in (display, display + ".html"):
        path = os.path.join(root, candidate)
        if os.path.isfile(path):
            return path
    wanted = os.path.basename(display).lower()
    if not wanted.endswith(".html"):
        wanted += ".html"
    for name in sorted(os.listdir(root)):
        if name.lower() == wanted:
            return os.path.join(root, name)
    return None


_TITLE_RE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def _html_title(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            match = _TITLE_RE.search(handle.read(65536))
    except OSError:
        return ""
    return " ".join(re.sub(r"<[^>]+>", "", match.group(1)).split()) if match else ""


def _offline_diagnostics(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError:
        return []
    warnings = []
    if re.search(r"<script\b", text, flags=re.IGNORECASE):
        warnings.append("uses JavaScript; behavior is HTML-dependent")
    for match in re.finditer(
            r"<(?:script|img|link)\b[^>]*(?:src|href)\s*=\s*[\"']([^\"']+)",
            text, flags=re.IGNORECASE):
        reference = match.group(1).strip()
        if reference.lower().startswith(("http://", "https://")):
            warnings.append("depends on remote asset %s" % reference[:100])
    return warnings


def _digest_files(*paths):
    digest = hashlib.sha256()
    for path in paths:
        if not path:
            continue
        digest.update(os.path.basename(path).encode("utf-8"))
        with open(path, "rb") as handle:
            digest.update(handle.read())
        digest.update(b"\0")
    return digest.hexdigest()


def _variant_label(form):
    form_id = str(form.get("id") or "").strip()
    known = {
        "RMS_Express_form_syp": "Spot Yourself — POTAGW",
        "RMS_Express_form_sya": "Spot Yourself — APSPOT",
        "RMS_Express_form_vsp": "View Spots — POTAGW",
        "RMS_Express_form_vsa": "View Spots — APSPOT",
    }
    if form_id in known:
        return known[form_id]
    name = re.sub(r"(?i)^rms[_ -]*express[_ -]*form[_ -]*", "", form_id)
    name = re.sub(r"[_-]+", " ", name).strip()
    return name or "Form"


def _append_spec(plugin, tpl, html_path, display_paths, display_names, parsed, root,
                 rel_folder, tpl_path):
    forms = parsed.get("forms", [])
    if not forms:
        return
    title = _html_title(html_path) or os.path.splitext(os.path.basename(html_path))[0]
    absolute_displays = [
        os.path.join(plugin.plugin_dir, path) for path in display_paths]
    template_hash = _digest_files(tpl_path, html_path, *absolute_displays)
    for variant, form in enumerate(forms):
        schema = [
            {"name": inp.get("name", ""), "kind": inp.get("kind", "")}
            for inp in form.get("inputs", [])
            if inp.get("name")
        ]
        schema_bytes = json.dumps(
            schema, ensure_ascii=False, separators=(",", ":"), sort_keys=True
        ).encode("utf-8")
        form["manifest"] = {
            "template_hash": template_hash,
            "schema_hash": hashlib.sha256(schema_bytes).hexdigest(),
            "schema": [item["name"] for item in schema],
            "variant": variant,
            "display_form": display_names[0] if display_names else "",
            "input_file": html_path,
            "compact_safe": len(schema) == len(
                {item["name"] for item in schema}),
        }
    plugin.forms.append({
        "key": "f%d" % len(plugin.forms),
        "id": title,
        "file": os.path.relpath(html_path, plugin.plugin_dir),
        "folder": rel_folder,
        "template": tpl,
        "template_file": (
            os.path.relpath(tpl_path, plugin.plugin_dir) if tpl_path else ""),
        "display_files": display_paths,
        "display_form": display_names[0] if display_names else "",
        "forms": forms,
        "variants": [_variant_label(form) for form in forms],
        "variant": 0,
        "form": forms[0],
    })


def _load_forms(plugin):
    """Parse every `forms/` template + its display forms."""
    folder = _forms_folder(plugin)
    plugin.forms = []
    plugin.load_diagnostics = []
    alias_errors = _aliases.validate(_aliases.load())
    if alias_errors:
        plugin.load_diagnostics.extend(
            "field_aliases.json: %s" % error for error in alias_errors)
    if not os.path.isdir(folder):
        plugin.load_diagnostics.append("Forms folder is missing: %s" % folder)
        return
    paired_html = set()
    for root, _dirs, files in os.walk(folder):
        for fname in sorted(files):
            if not fname.lower().endswith(".txt"):
                continue
            tpl_path = os.path.join(root, fname)
            try:
                tpl = _templates.parse_template(tpl_path)
            except (OSError, UnicodeError) as error:
                plugin.load_diagnostics.append(
                    "%s: cannot read template (%s)" % (tpl_path, error))
                continue
            rel_folder = os.path.relpath(root, folder)
            if rel_folder == ".":
                rel_folder = ""
            defaults = _defaults.default_values(plugin, rel_folder)
            input_name, display_names = _templates.form_names(tpl)
            if not input_name:
                continue
            html_path = _find_html(root, input_name)
            if not html_path:
                plugin.load_diagnostics.append(
                    "%s: input form %r was not found" % (tpl_path, input_name))
                continue
            try:
                parsed = _forms.parse_file(html_path, values=defaults)
            except (OSError, UnicodeError) as error:
                plugin.load_diagnostics.append(
                    "%s: cannot read input HTML (%s)" % (html_path, error))
                continue
            for warning in _offline_diagnostics(html_path):
                plugin.load_diagnostics.append("%s: %s" % (html_path, warning))
            display_paths = []
            for display_name in display_names:
                display_path = _find_html(root, display_name)
                if display_path:
                    display_paths.append(os.path.relpath(display_path, plugin.plugin_dir))
                    paired_html.add(os.path.realpath(display_path))
                else:
                    plugin.load_diagnostics.append(
                        "%s: display form %r was not found" % (
                            tpl_path, display_name))
            if parsed.get("unresolved"):
                plugin.load_diagnostics.append(
                    "%s: unresolved operators %s" % (
                        html_path, ", ".join(sorted(set(parsed["unresolved"])))))
            paired_html.add(os.path.realpath(html_path))
            _append_spec(plugin, tpl, html_path, display_paths, display_names,
                         parsed, root, rel_folder, tpl_path)

    # Some downloaded Winlink packs contain only Initial/Viewer HTML files.
    # Infer the pair so these folders work without a custom text template.
    for root, _dirs, files in os.walk(folder):
        html_files = [os.path.join(root, name) for name in files
                      if name.lower().endswith((".html", ".htm"))]
        inputs = [
            path for path in html_files
            if os.path.realpath(path) not in paired_html
            and not re.search(r"viewer|display", os.path.basename(path), re.IGNORECASE)
        ]
        for html_path in sorted(inputs):
            stem = os.path.splitext(os.path.basename(html_path))[0]
            display_path = next((
                path for path in html_files
                if path != html_path
                and re.search(r"viewer|display", os.path.basename(path), re.IGNORECASE)
            ), None)
            rel_folder = os.path.relpath(root, folder)
            if rel_folder == ".":
                rel_folder = ""
            defaults = _defaults.default_values(plugin, rel_folder)
            try:
                parsed = _forms.parse_file(html_path, values=defaults)
            except (OSError, UnicodeError) as error:
                plugin.load_diagnostics.append(
                    "%s: cannot read inferred input HTML (%s)" % (html_path, error))
                continue
            for warning in _offline_diagnostics(html_path):
                plugin.load_diagnostics.append("%s: %s" % (html_path, warning))
            display_names = [os.path.basename(display_path)] if display_path else []
            display_paths = ([os.path.relpath(display_path, plugin.plugin_dir)]
                             if display_path else [])
            tpl = {
                "form": ",".join([os.path.basename(html_path)] + display_names),
                "to": "",
                "subject": _html_title(html_path) or stem,
                "msg": "",
                "reply_template": "",
            }
            _append_spec(plugin, tpl, html_path, display_paths, display_names,
                         parsed, root, rel_folder, None)
            paired_html.add(os.path.realpath(html_path))
            if display_path:
                paired_html.add(os.path.realpath(display_path))


def _current(plugin):
    for spec in plugin.forms:
        if spec["key"] == plugin.current:
            return spec
    return None


def _sanitize(name):
    return _ID_RE.sub("_", (name or "").strip()) or "f"


def _field_label(inp):
    return (inp.get("label") or "").strip() or (inp.get("name") or "").strip() or "field"


def _input_default(plugin, spec, inp):
    name = inp.get("name", "")
    dynamic = _defaults.default_values(
        plugin, spec.get("folder", "")).get(name)
    if name in _aliases.automatic_names() and dynamic is not None:
        return dynamic
    return inp.get("value", "")


def _mapped_fields(form):
    """(cid, kind, name, input dict) for each editable input, in order."""
    editable, hidden = [], []
    for inp in (form or {}).get("inputs", []):
        kind = inp.get("kind")
        name = (inp.get("name") or "").strip()
        if not name:
            continue
        if kind == "hidden":
            hidden.append(inp)
        else:
            editable.append((kind, name, inp))
    used = set()
    mapped = []
    for kind, name, inp in editable:
        base = "f_%s" % _sanitize(name)
        if len(base) > 32:
            base = base[:32]
        cid = base
        n = 2
        while cid in used:
            suf = "_%d" % n
            cid = base[:32 - len(suf)] + suf
            n += 1
        used.add(cid)
        mapped.append((cid, kind, name, inp))
    return mapped, hidden


def _layout(plugin):
    spec = _current(plugin)
    items = [ui.item(spec["key"], spec["id"]) for spec in plugin.forms]
    pick_label = spec["id"] if spec is not None else "(none)"
    paper_only = bool(spec and not spec["form"].get("inputs"))
    if paper_only:
        toolbar = [
            ui.menu("pick", pick_label, items, tip="Pick a document"),
            ui.button("edit_paper", "Edit Document", tip="Open an editable paper worksheet"),
            ui.button("print", "Print", tip="Print the paper worksheet"),
            ui.button("view_received", "Received", tip="View received Winlink forms"),
            ui.button("diagnostics", "Diagnostics", tip="Show form compatibility diagnostics"),
        ]
    else:
        toolbar = [
            ui.menu("pick", pick_label, items, tip="Pick a form"),
            ui.button("page_prev", "Previous", tip="Previous form page"),
            ui.button("page_next", "Next", tip="Next form page"),
            ui.button("send", "Send", tip="Send the selected form to the session"),
            ui.button("clear", "Clear", tip="Clear operator-entered form values"),
            ui.button("send_broadcast", "Broadcast", tip="Send the selected form on D2G"),
            ui.button("export_xml", "Export XML",
                      tip="Export a Winlink RMS Express XML attachment"),
            ui.button("print", "Print", tip="Print the selected form"),
            ui.button("view_received", "Received", tip="View received Winlink forms"),
            ui.button("diagnostics", "Diagnostics",
                      tip="Show form compatibility diagnostics"),
        ]
    if spec is not None and len(spec.get("forms", [])) > 1:
        toolbar.insert(1, ui.menu(
            "variant",
            spec.get("variants", ["Form"])[spec.get("variant", 0)],
            [ui.item(str(index), label)
             for index, label in enumerate(spec.get("variants", []))],
            tip="Choose the operation within this form",
        ))
    side = [ui.label("Winlink-Forms")]
    bottom = []
    plugin.field_map = {}
    if spec is not None:
        mapped, hidden = _mapped_fields(spec["form"])
        # A choice needs both a question label and its option control. Page
        # conservatively so that no layout can exceed Ragtime's 64 controls.
        page_size = (_SECTION_BUDGET - 2) // 2
        page_count = max(1, int(math.ceil(len(mapped) / page_size)))
        page = max(0, min(getattr(plugin, "form_page", 0), page_count - 1))
        plugin.form_page = page
        start = page * page_size
        shown = mapped[start:start + page_size]
        side.append(ui.label(
            "Legacy Paper worksheet — use Edit Document, print and send PDF" if paper_only
            else "Page %d/%d" % (page + 1, page_count)))
        for cid, kind, name, inp in shown:
            plugin.field_map[cid] = (name, kind)
            auto = name in _aliases.automatic_names()
            cur = plugin.values.get(
                name, _input_default(plugin, spec, inp))
            if kind == "checkbox":
                side.append(ui.check(cid, _field_label(inp), checked=bool(cur)))
            elif kind in ("radio-group", "select"):
                opts = [ui.option(o.get("value", ""), o.get("label", ""))
                        for o in inp.get("options", [])]
                side.append(ui.label(_field_label(inp)))
                side.append(ui.choice(cid, opts, value=str(cur)))
            else:
                if auto:
                    side.append(ui.label(
                        "Auto-filled: %s — edit below" % _field_label(inp)))
                side.append(ui.entry(
                    cid,
                    value=str(cur),
                    placeholder=_field_label(inp),
                    max=inp.get("maxlength") or 200,
                    live=True,
                    tip=("Supplied by Ragtime; you may edit it before sending"
                         if auto else None),
                ))
    if getattr(plugin, "last_result", None) and plugin.last_result.get("export_path"):
        bottom.append(ui.label(
            "Exported XML: %s" % plugin.last_result["export_path"]))
    if plugin.received:
        bottom.append(ui.label("Received forms:"))
        for entry in plugin.received[-3:]:
            sender = entry.get("sender") or "?"
            form_id = entry.get("form_id") or "?"
            n = len(entry.get("fields", []))
            bottom.append(ui.label("  %s from %s (%d field%s)" % (form_id, sender, n, "s" if n != 1 else "")))
    elif spec is None:
        bottom.append(ui.label("No forms loaded — check the forms/ folder"))
    else:
        bottom.append(ui.label("No forms received yet"))
    if spec is None:
        status = "No forms loaded"
    elif getattr(plugin, "last_result", None) and not plugin.last_result.get("ok"):
        status = "SEND BLOCKED — %s" % plugin.last_result.get("error", "send failed")
    elif getattr(plugin, "last_result", None) and plugin.last_result.get("ok"):
        result = plugin.last_result
        if result.get("export_path"):
            status = "Winlink XML exported"
        else:
            outgoing = result.get("outgoing")
            state = outgoing.state if outgoing is not None else "accepted"
            if outgoing is not None and outgoing.lost:
                state = "lost / not delivered"
            status = "Send %s — %s bytes%s" % (
                state,
                result.get("bytes", 0),
                " (compressed)" if result.get("compressed") else "",
            )
            if result.get("compact"):
                status += " — compact local template"
    elif paper_only:
        status = "Paper worksheet: %s — edit and print in the browser" % spec["id"]
    else:
        status = "Form: %s (%s) — %d inputs" % (spec["id"], spec["file"],
                                                len(spec["form"].get("inputs", [])))
    return {
        "title": "Winlink-Forms",
        "toolbar": toolbar,
        "side": side,
        "bottom": bottom,
        "status": status,
    }


def _received_entry(plugin):
    if not plugin.received:
        return None
    index = min(max(getattr(plugin, "received_index", 0), 0), len(plugin.received) - 1)
    plugin.received_index = index
    return plugin.received[index]


def _received_time(entry):
    """Return (local, utc) display strings for one received record."""
    timestamp = entry.get("received_at")
    try:
        moment = datetime.datetime.fromtimestamp(
            float(timestamp), datetime.timezone.utc)
    except (TypeError, ValueError, OSError, OverflowError):
        local = "time unavailable"
        utc = "UTC unavailable"
    else:
        local_zone = datetime.datetime.now().astimezone().tzinfo
        local_time = moment.astimezone(local_zone)
        local = local_time.strftime("%Y-%m-%d %H:%M:%S %Z")
        utc = moment.strftime("%Y-%m-%d %H:%M:%S UTC")
    return local, utc


def _received_lines(entry):
    if not entry:
        return ["No forms received yet."]
    local, utc = _received_time(entry)
    header = [
        "%s from %s" % (entry.get("form_id") or "Form",
                       entry.get("sender") or "?"),
        "Received local: %s" % local,
        "Received UTC:   %s" % utc,
    ]
    text = entry.get("display_text") or ""
    if text:
        return header + text.splitlines()
    lines = list(header)
    for name, value in entry.get("fields", []):
        lines.append("%s: %s" % (name, value if value != "" else "(empty)"))
    return lines


def _received_layout(plugin):
    rows = []
    for index, entry in enumerate(plugin.received):
        sender = entry.get("sender") or "?"
        form_id = entry.get("form_id") or "Form"
        count = len(entry.get("fields", []))
        local, utc = _received_time(entry)
        rows.append(ui.row(
            str(index),
            "%s — %s — %s / %s (%d fields)" % (
                sender, form_id, local, utc, count)))

    entry = _received_entry(plugin)
    lines = _received_lines(entry)
    page_size = _SECTION_BUDGET - 4
    page_count = max(1, int(math.ceil(len(lines) / page_size)))
    page = min(max(getattr(plugin, "received_page", 0), 0), page_count - 1)
    plugin.received_page = page
    visible = lines[page * page_size:(page + 1) * page_size]
    side = [ui.rows("received_pick", rows, value=str(plugin.received_index),
                    tip="Select a received form")]
    toolbar = [
        ui.button("received_prev", "Previous", tip="Previous text page"),
        ui.button("received_next", "Next", tip="Next text page"),
        ui.button("print_received", "Print", tip="Print this received form"),
        ui.button("open_received_browser", "Open in Browser",
                  tip="Open the populated Winlink viewer HTML"),
    ]
    bottom = [ui.label(line if line else " ") for line in visible]
    if entry:
        variables = entry.get("variables", {})
        subject = variables.get("msgsubject", "")
        local, utc = _received_time(entry)
        viewer_status = "viewer" if entry.get("display_path") else "field view"
        wire_status = (
            "compact local template"
            if entry.get("parameters", {}).get("compact") == "True"
            else "full XML"
        )
        status = "%s — RX %s | %s — page %d/%d%s — %s — %s" % (
            entry.get("form_id") or "Received form",
            local,
            utc,
            page + 1,
            page_count,
            " — " + subject if subject else "",
            viewer_status,
            wire_status,
        )
    else:
        status = "No received forms"
    return {
        "title": "Received Winlink Forms",
        "toolbar": toolbar,
        "side": side,
        "bottom": bottom,
        "status": status,
    }


def _open(plugin):
    if not plugin.has_tabs:
        plugin.log("This Ragtime shows no plugin tabs: nothing to show.")
        return
    plugin.open_tab(TAB, focus=True, **_layout(plugin))


def _open_received(plugin, focus=True):
    if not plugin.has_tabs:
        return
    layout = _received_layout(plugin)
    if RECEIVED_TAB in plugin.open_tabs:
        plugin.update_tab(RECEIVED_TAB, focus=focus, **layout)
    else:
        plugin.open_tab(RECEIVED_TAB, focus=focus, **layout)


def make_plugin(**kwargs):
    plugin = Plugin(app=APP, name=NAME, version=VERSION, max_data=4096, **kwargs)
    plugin.received = []
    plugin.values = {}
    plugin.current = None
    plugin.forms = []
    plugin.last_result = None
    plugin.field_map = {}
    plugin.form_page = 0
    plugin.received_index = 0
    plugin.received_page = 0
    plugin.load_diagnostics = []
    plugin.state = _storage.load(plugin.data_dir)
    plugin.received = list(plugin.state.get("received", []))[:200]
    plugin.peer_compact = False
    plugin.compact_pending = {}
    plugin.ragtime_station = {}

    def _draft_key(spec):
        return "%s:%d" % (spec.get("template_file") or spec.get("file"),
                          spec.get("variant", 0))

    def _save_state():
        state = dict(plugin.state)
        state["received"] = plugin.received[-200:]
        state["current"] = plugin.current
        spec = _current(plugin)
        state["current_file"] = spec.get("file") if spec is not None else None
        state["variants"] = {
            spec["file"]: spec.get("variant", 0) for spec in plugin.forms
        }
        if spec is not None:
            state.setdefault("drafts", {})[_draft_key(spec)] = dict(plugin.values)
        plugin.state = state
        ok, detail = _storage.save(plugin.data_dir, state)
        if not ok and plugin.data_dir:
            plugin.log("state save failed: %s" % detail)

    def _re_layout():
        if TAB in plugin.open_tabs:
            plugin.update_tab(TAB, **_layout(plugin))

    def _re_layout_received():
        if RECEIVED_TAB in plugin.open_tabs:
            plugin.update_tab(RECEIVED_TAB, **_received_layout(plugin), focus=True)

    def _on_received(entry):
        plugin.received_index = len(plugin.received) - 1
        plugin.received_page = 0
        _save_state()
        _re_layout()
        _open_received(plugin, focus=True)

    _receiver.make_receiver(plugin, RECEIVED_TAB, on_received=_on_received)

    @plugin.on_session
    def session_changed(state, partner, info):
        plugin.peer_compact = False
        plugin.compact_pending.clear()
        if state == "started" and info.get("has_app"):
            plugin.send(
                data=_wire.encode_control("capability_query", version=1),
                path="session", on_state=None)

    @plugin.on_notice_opened
    def notice_opened(message):
        if not plugin.received:
            return
        plugin.received_index = len(plugin.received) - 1
        plugin.received_page = 0
        _open_received(plugin, focus=True)

    @plugin.on_ready
    def ready():
        _load_forms(plugin)
        if plugin.state.get("load_error"):
            plugin.load_diagnostics.append(
                "Saved state could not be loaded: %s" % plugin.state["load_error"])
        if plugin.forms:
            saved = plugin.state.get("current")
            saved_file = plugin.state.get("current_file")
            restored = next((s for s in plugin.forms if s["file"] == saved_file), None)
            if restored is None:
                restored = next((s for s in plugin.forms if s["key"] == saved), None)
            plugin.current = restored["key"] if restored is not None else plugin.forms[0]["key"]
            spec = _current(plugin)
            raw_variant = plugin.state.get("variants", {}).get(
                spec["file"],
                plugin.state.get("variants", {}).get(plugin.current, 0)
            ) if spec is not None else 0
            try:
                saved_variant = int(raw_variant)
            except (TypeError, ValueError):
                saved_variant = 0
            if spec is not None and 0 <= saved_variant < len(spec.get("forms", [])):
                spec["variant"] = saved_variant
                spec["form"] = spec["forms"][saved_variant]
                plugin.values = dict(plugin.state.get("drafts", {}).get(
                    _draft_key(spec), {}))
        plugin.set_menu([])
        if plugin.desk_read:
            def station_state(result):
                state = result.get("station", {})
                if isinstance(state, dict):
                    plugin.ragtime_station = state
                    _re_layout()

            def station_state_error(error):
                plugin.load_diagnostics.append(
                    "Ragtime station details unavailable: %s" % error)

            plugin.get_state(
                ["station"], on_result=station_state,
                on_error=station_state_error)
        _open(plugin)

        def refresh_clock_defaults():
            if TAB in plugin.open_tabs:
                _re_layout()
            plugin.after(60, refresh_clock_defaults)

        plugin.after(60, refresh_clock_defaults)

    @plugin.on_station
    def station_changed(call, locator):
        plugin.ragtime_station = dict(plugin.ragtime_station)
        plugin.ragtime_station.update({
            "call": call,
            "locator": locator,
            "report_locator": plugin.report_locator or locator,
        })
        _re_layout()

    @plugin.on_window_raise
    def show():
        _open(plugin)

    def _values(spec):
        # Seed with the form's own input defaults (hidden inputs included),
        # so the subject/body fill even before the operator touches a control.
        defaults = {}
        for inp in spec["form"].get("inputs", []):
            name = inp.get("name")
            if not name:
                continue
            kind = inp.get("kind")
            if kind == "checkbox":
                defaults[name] = bool(inp.get("checked"))
            elif kind == "radio-group":
                defaults[name] = inp.get("value", "")
            else:
                defaults[name] = inp.get("value", "")
        values = dict(defaults)
        values.update(plugin.values)
        values.update({
            name: value
            for name, value in _defaults.default_values(
                plugin, spec["folder"]).items()
            if name not in plugin.values
        })
        return values

    def _send(path):
        spec = _current(plugin)
        if spec is None:
            plugin.log("Nothing to send: no form selected")
            return
        def _remember_outgoing(outgoing):
            record = {
                "id": outgoing.id,
                "path": outgoing.path,
                "to": outgoing.to,
                "notice": outgoing.notice,
                "state": outgoing.state,
                "reason": outgoing.reason,
                "lost": bool(outgoing.lost),
                "time": outgoing.time,
                "made": outgoing.made,
                "bytes": len(outgoing.data),
                "data": base64.b64encode(outgoing.data).decode("ascii"),
            }
            if outgoing.data.startswith(_wire.COMPACT_MAGIC):
                record["wire"] = "compact"
                request_id = _wire.compact_request_id(outgoing.data)
                pending = plugin.compact_pending.get(request_id)
                if pending:
                    record["raw_bytes"] = len(pending.get("xml", b""))
                    record["savings"] = max(
                        0, record["raw_bytes"] - record["bytes"])
                    record["request_id"] = request_id[:12]
            else:
                record["wire"] = "full XML"
            spec = _current(plugin)
            if spec is not None:
                manifest = spec["form"].get("manifest") or {}
                record["template_hash"] = manifest.get("template_hash", "")[:12]
                record["schema_hash"] = manifest.get("schema_hash", "")[:12]
                record["template_file"] = (
                    spec.get("template_file") or spec.get("file"))
            history = list(plugin.state.get("outbox", []))
            history = [item for item in history if item.get("id") != outgoing.id]
            history.append(record)
            plugin.state["outbox"] = history[-200:]
            _save_state()
            _re_layout()
            if outgoing.state == "rejected":
                plugin.last_result = {
                    "ok": False,
                    "error": outgoing.reason or "Ragtime rejected the send",
                }
                _send_failure(plugin.last_result["error"])
                _re_layout()

        result = _sender.send_form(
            plugin, spec["form"], _values(spec), spec["template"], path=path,
            on_state=_remember_outgoing, compact=plugin.peer_compact)
        plugin.last_result = result
        if not result.get("ok"):
            plugin.log("send failed: %s" % result.get("error"))
            _send_failure(result.get("error") or "Send failed")
        else:
            _save_state()
        _re_layout()

    def _send_failure(error):
        plugin.bell()
        plugin.tell(
            str(error),
            title="Send blocked",
            tab=TAB,
        )

    def _show_diagnostics():
        lines = [
            "PLUGIN SETUP",
            "Version: %s" % VERSION,
            "Station: %s" % (plugin.call or "(unknown)"),
            "Locator: %s" % (
                plugin.report_locator or plugin.locator or "(unknown)"),
            "Ragtime: %s" % (plugin.ragtime_version or "(unknown)"),
            "Desk read: %s" % ("enabled" if plugin.desk_read else "disabled"),
            "Loaded forms: %d" % len(plugin.forms),
            "Alias config: %s" % os.path.join(
                plugin.plugin_dir, "ragtime_forms", _aliases.CONFIG_NAME),
            "",
            "COMPACT SESSION",
            "Partner: %s" % (plugin.partner or "(none)"),
            "Peer capability: %s" % (
                "compact acknowledged" if plugin.peer_compact
                else "full XML fallback"),
            "Pending full-XML fallbacks: %d" % len(plugin.compact_pending),
        ]
        spec = _current(plugin)
        if spec is not None:
            manifest = spec["form"].get("manifest") or {}
            lines.extend([
                "",
                "CURRENT TEMPLATE",
                "Form: %s" % spec["id"],
                "File: %s" % spec["file"],
                "Variant: %d" % (spec.get("variant", 0) + 1),
                "Fields: %d" % len(manifest.get("schema", [])),
                "Compact-safe: %s" % (
                    "yes" if manifest.get("compact_safe") else "no"),
                "Template hash: %s" % (
                    manifest.get("template_hash", "")[:24] or "(none)"),
                "Schema hash: %s" % (
                    manifest.get("schema_hash", "")[:24] or "(none)"),
            ])
        if plugin.load_diagnostics or plugin.state.get("load_error"):
            lines.extend(["", "SETUP WARNINGS"])
        if plugin.load_diagnostics:
            lines.extend(plugin.load_diagnostics)
        if plugin.state.get("load_error"):
            lines.append("Saved state: %s" % plugin.state["load_error"])
        if plugin.state.get("outbox"):
            lines.append("")
            lines.append("RECENT OUTBOUND")
            for record in reversed(plugin.state["outbox"][-10:]):
                state = "lost/not delivered" if record.get("lost") else (
                    record.get("state") or "?")
                sent_at = _received_time({
                    "received_at": record.get("made") or record.get("time")
                })
                lines.append(
                    "%s #%s -> %s | %s | %s bytes | %s | %s%s%s" % (
                    record.get("path") or "?",
                    record.get("id") or "?",
                    record.get("to") or "(destination)",
                    state,
                    record.get("bytes") or "?",
                    record.get("wire") or "unknown wire",
                    "TX %s / %s" % sent_at if (
                        record.get("made") or record.get("time")) else "TX pending",
                    " | saved %s bytes" % record["savings"]
                    if record.get("savings") else "",
                    " | %s" % record["reason"]
                    if record.get("reason") else "",
                ))
        if plugin.received:
            lines.extend(["", "RECENT INBOUND"])
            for entry in reversed(plugin.received[-10:]):
                local, utc = _received_time(entry)
                compact = (
                    entry.get("parameters", {}).get("compact") == "True")
                lines.append(
                    "%s <- %s | %s / %s | %s | %s" % (
                        entry.get("path") or "?",
                        entry.get("sender") or "?",
                        local, utc,
                        "compact local template" if compact else "full XML",
                        entry.get("form_id") or "Form",
                    ))
        text = "\n".join(lines)
        if len(text) > 6000:
            text = text[:5995].rstrip() + "\n..."
        plugin.log("Diagnostics:\n%s" % text)
        plugin.tell(text, title="Winlink-Forms diagnostics", tab=TAB)

    def _print():
        spec = _current(plugin)
        if spec is None:
            plugin.log("Nothing to print: no form selected")
            return
        if not spec["form"].get("inputs"):
            source = os.path.join(plugin.plugin_dir, spec["file"])
            ok, detail = _printing.print_html(
                _receiver.editable_document_html(source) or "",
                plugin.data_dir, spec["id"])
            plugin.log("print paper worksheet: %s (%s)" % (
                "ok" if ok else "failed", detail))
            _re_layout()
            return
        values = _values(spec)
        subject = _templates.fill_template_text(
            spec["template"].get("subject", ""), values)
        fields = _sender.form_fields(spec["form"], values)
        ok, detail = _printing.print_form(
            spec["form"].get("id", ""), fields, subject, plugin.data_dir)
        plugin.log("print: %s (%s)" % ("ok" if ok else "failed", detail))
        _re_layout()

    def _export_xml():
        spec = _current(plugin)
        if spec is None or not spec["form"].get("inputs"):
            plugin.log("No electronic form selected for XML export")
            return
        values = _values(spec)
        blockers = _sender.validate_form(
            spec["template"], spec["form"], values)
        if blockers:
            plugin.last_result = {
                "ok": False, "error": "; ".join(blockers),
            }
            _re_layout()
            return
        _subject, _msg, _to, xml_bytes = _sender.pack_message(
            spec["template"], spec["form"], values)
        output_dir = plugin.data_dir or os.getcwd()
        try:
            os.makedirs(output_dir, exist_ok=True)
        except OSError as error:
            plugin.last_result = {
                "ok": False,
                "error": "XML export directory unavailable: %s" % error,
            }
            plugin.log("XML export directory unavailable: %s" % error)
            _re_layout()
            return
        display = spec.get("display_form") or spec["form"].get("id") or "form"
        stem = os.path.basename(display)
        stem = re.sub(r"\.html?$", "", stem, flags=re.IGNORECASE)
        stem = re.sub(r"[^A-Za-z0-9_. -]", "_", stem)
        output = os.path.join(
            output_dir, "RMS_Express_Form_%s.xml" % stem)
        try:
            with open(output, "wb") as handle:
                handle.write(xml_bytes)
        except OSError as error:
            plugin.last_result = {
                "ok": False, "error": "XML export failed: %s" % error,
            }
            plugin.log("XML export failed: %s" % error)
            _re_layout()
            return
        plugin.last_result = {
            "ok": True, "error": None, "export_path": output,
        }
        plugin.log("Exported Winlink XML: %s" % output)
        _re_layout()

    def _print_received():
        entry = _received_entry(plugin)
        if entry is None:
            plugin.log("Nothing to print: no received form selected")
            return
        source = entry.get("display_path") or _receiver.find_display_form(
            plugin, entry.get("form_id", ""))
        if source:
            document = _receiver.populated_display_html(
                source, entry.get("variables", {}))
            ok, detail = _printing.print_html(
                document or "", plugin.data_dir, entry.get("form_id") or "Received Form")
        else:
            text = "\n".join(_received_lines(entry))
            ok, detail = _printing.print_text(
                text, entry.get("form_id") or "Received Form", plugin.data_dir)
        plugin.log("print received: %s (%s)" % ("ok" if ok else "failed", detail))
        _re_layout_received()

    def _open_received_browser():
        entry = _received_entry(plugin)
        if entry is None:
            plugin.log("Nothing to open: no received form selected")
            return
        source = entry.get("display_path")
        if not source:
            source = _receiver.find_display_form(plugin, entry.get("form_id", ""))
            if source:
                entry["display_path"] = source
                entry["display_text"] = _receiver.render_display_html(
                    source, entry.get("variables", {})) or ""
        if not source:
            plugin.log("No display HTML found for %r" % (entry.get("form_id") or "form"))
            _re_layout_received()
            return
        document = _receiver.populated_display_html(
            source, entry.get("variables", {}))
        if document is None:
            plugin.log("Could not read display HTML %s" % source)
            return
        output_dir = plugin.data_dir or tempfile.gettempdir()
        try:
            os.makedirs(output_dir, exist_ok=True)
        except OSError as error:
            plugin.log("Could not create received-form folder: %s" % error)
            return
        stem = re.sub(r"[^A-Za-z0-9_.-]", "_",
                      entry.get("form_id") or "received-form")
        output = os.path.join(output_dir, "received-" + stem)
        if not output.lower().endswith(".html"):
            output += ".html"
        try:
            with open(output, "w", encoding="utf-8") as handle:
                handle.write(document)
        except OSError as error:
            plugin.log("Could not save received form: %s" % error)
            return
        try:
            opened = webbrowser.open(Path(output).resolve().as_uri())
        except Exception as e:
            plugin.log("Could not open browser for received form: %s" % e)
            return
        _re_layout_received()

    def _edit_paper():
        spec = _current(plugin)
        if spec is None or spec["form"].get("inputs"):
            return
        source = os.path.join(plugin.plugin_dir, spec["file"])
        document = _receiver.editable_document_html(source)
        if document is None:
            plugin.log("Could not read paper worksheet %s" % source)
            return
        output_dir = plugin.data_dir or tempfile.gettempdir()
        try:
            os.makedirs(output_dir, exist_ok=True)
        except OSError as error:
            plugin.log("Could not create editable worksheet folder: %s" % error)
            return
        stem = re.sub(r"[^A-Za-z0-9_.-]", "_", spec["id"])
        output = os.path.join(output_dir, stem + "-editable.html")
        try:
            with open(output, "w", encoding="utf-8") as handle:
                handle.write(document)
            opened = webbrowser.open(Path(output).resolve().as_uri())
        except (OSError, ValueError) as error:
            plugin.log("Could not open editable worksheet: %s" % error)
            return
        if not opened:
            plugin.log("Browser did not open editable worksheet: %s" % output)

    @plugin.on_control
    def control(tab, control_id, value, what):
        if control_id == "view_received":
            _open_received(plugin, focus=True)
        elif control_id == "edit_paper":
            _edit_paper()
        elif control_id == "diagnostics":
            _show_diagnostics()
        elif control_id == "variant":
            spec = _current(plugin)
            if spec is None:
                return
            try:
                index = int(value)
            except (TypeError, ValueError):
                return
            if index < 0 or index >= len(spec.get("forms", [])):
                return
            plugin.current = spec["key"]
            spec["variant"] = index
            spec["form"] = spec["forms"][index]
            plugin.values = dict(plugin.state.get("drafts", {}).get(
                _draft_key(spec), {}))
            plugin.form_page = 0
            plugin.last_result = None
            _re_layout()
            _save_state()
        elif control_id == "send":
            _send("session")
        elif control_id == "send_broadcast":
            _send("broadcast")
        elif control_id == "clear":
            plugin.values = {}
            plugin.last_result = None
            _re_layout()
            _save_state()
        elif control_id == "print":
            _print()
        elif control_id == "export_xml":
            _export_xml()
        elif control_id == "print_received":
            _print_received()
        elif control_id == "open_received_browser":
            _open_received_browser()
        elif control_id == "received_pick":
            try:
                plugin.received_index = int(value)
            except (TypeError, ValueError):
                return
            plugin.received_page = 0
            _re_layout_received()
            if what == "open":
                _open_received_browser()
        elif control_id == "received_prev":
            plugin.received_page = max(0, plugin.received_page - 1)
            _re_layout_received()
        elif control_id == "received_next":
            entry = _received_entry(plugin)
            page_count = max(1, int(math.ceil(len(_received_lines(entry)) / (_SECTION_BUDGET - 4))))
            plugin.received_page = min(page_count - 1, plugin.received_page + 1)
            _re_layout_received()
        elif control_id == "page_prev":
            plugin.form_page = max(0, plugin.form_page - 1)
            _re_layout()
            _save_state()
        elif control_id == "page_next":
            spec = _current(plugin)
            if spec is not None:
                mapped, _hidden = _mapped_fields(spec["form"])
                page_size = (_SECTION_BUDGET - 2) // 2
                page_count = max(1, int(math.ceil(len(mapped) / page_size)))
                plugin.form_page = min(page_count - 1, plugin.form_page + 1)
            _re_layout()
            _save_state()
        elif control_id == "pick":  # a menu sends only its item id, no "what"
            # A pick from the form menu: select it and reset the values.
            plugin.current = value
            plugin.values = {}
            plugin.form_page = 0
            plugin.last_result = None
            spec = _current(plugin)
            if spec is not None:
                spec["variant"] = 0
                spec["form"] = spec.get("forms", [spec["form"]])[0]
                for inp in spec["form"].get("inputs", []):
                    kind = inp.get("kind")
                    name = inp.get("name")
                    if not name:
                        continue
                    if name in _aliases.automatic_names():
                        continue
                    if kind == "checkbox":
                        plugin.values[name] = bool(inp.get("checked"))
                    elif kind == "radio-group":
                        plugin.values[name] = inp.get("value", "")
                    else:
                        plugin.values[name] = inp.get("value", "")
                plugin.values.update(plugin.state.get("drafts", {}).get(
                    _draft_key(spec), {}))
            _re_layout()
            _save_state()
        elif control_id.startswith("f_"):
            field = plugin.field_map.get(control_id)
            if field is None:
                return
            name, kind = field
            if kind == "checkbox":
                plugin.values[name] = bool(value)
            elif kind in ("radio-group", "select"):
                plugin.values[name] = str(value)
            else:
                plugin.values[name] = value if isinstance(value, str) else (
                    "" if value is None else str(value))
            plugin.last_result = None
            _re_layout()
            _save_state()

    @plugin.on_tab_closed
    def tab_closed(tab):
        pass

    return plugin
