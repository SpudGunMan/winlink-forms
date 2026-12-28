"""Receive side: decode an App record back into readable data.

The plugin sends an `<RMS_Express_Form>` XML envelope. On the other side
the same plugin (or anything that understands the schema) decodes it:
`decode_xml` turns the envelope into (form_id, [(name, value), ...]).

`make_receiver` wires an `on_message` handler onto the plugin: it filters
to records addressed to this station, decodes the envelope, keeps the
decoded form on the plugin (`plugin.received`), and shows it both in the
tab and as a chat note. It never raises — a malformed record is logged
and skipped.
"""

import xml.etree.ElementTree as ET
import hashlib
import html
import json
import os
import re
import zlib
from pathlib import Path
from .wire import decode as decode_wire
from .wire import (
    compact_request_id, decode_compact, decode_control, encode_control,
    encode as encode_wire,
)


def decode_xml(data):
    """Decode an `<RMS_Express_Form>` envelope.

    Returns (form_id, fields) where fields is a list of (name, value)
    pairs, or (None, []) when the envelope cannot be parsed. Never raises.
    """
    try:
        data, _compressed = decode_wire(data)
        text = data.decode("utf-8", errors="replace") if isinstance(data, bytes) else str(data)
        root = ET.fromstring(text)
    except Exception:
        return None, []
    if root.tag != "RMS_Express_Form":
        return None, []

    variables = root.find("variables")
    if variables is not None:
        fields = [(child.tag, child.text or "") for child in list(variables)]
        parameters = root.find("form_parameters")
        display_form = ""
        if parameters is not None:
            display = parameters.find("display_form")
            display_form = (display.text or "").strip() if display is not None else ""
        form_id = display_form or root.get("name", "") or ""
        return form_id, fields

    # Compatibility with the plugin's original experimental envelope.
    form_id = root.get("name", "") or ""
    fields = []
    for field in root.iter("field"):
        name = field.get("name")
        if name:
            fields.append((name, field.get("value", "")))
    return form_id, fields


def decode_xml_detail(data):
    """Decode a Winlink envelope and retain form parameters and variables."""
    try:
        data, _compressed = decode_wire(data)
        text = data.decode("utf-8", errors="replace") if isinstance(data, bytes) else str(data)
        root = ET.fromstring(text)
    except Exception:
        return None, {}, {}
    if root.tag != "RMS_Express_Form":
        return None, {}, {}

    parameters = {}
    node = root.find("form_parameters")
    if node is not None:
        parameters = {child.tag: child.text or "" for child in list(node)}
    variables = {}
    node = root.find("variables")
    if node is not None:
        variables = {child.tag: child.text or "" for child in list(node)}
    if not variables:
        variables = dict((field.get("name"), field.get("value", ""))
                         for field in root.iter("field") if field.get("name"))
    form_id = parameters.get("display_form") or root.get("name") or ""
    return form_id or None, parameters, variables


_VAR_RE = re.compile(r"\{var\s+([^}]+)\}", re.IGNORECASE)


def render_display_html(path, variables):
    """Render a Winlink viewer HTML file into readable plain text."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except Exception:
        return None

    lowered = {str(name).lower(): value for name, value in variables.items()}

    def replace(match):
        name = match.group(1).strip()
        return html.escape(str(lowered.get(name.lower(), "")), quote=False)

    text = _VAR_RE.sub(replace, text)
    text = re.sub(r"\{FormFolder\}", "", text, flags=re.IGNORECASE)
    text = re.sub(r"<script\b[^>]*>.*?</script>", "", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<style\b[^>]*>.*?</style>", "", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</(?:p|div|tr|td|h[1-6])>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return "\n".join(line.rstrip() for line in text.splitlines()).strip()


def populated_display_html(path, variables):
    """Build a safe populated browser document from a Winlink viewer."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except Exception:
        return None

    lowered = {str(name).lower(): value for name, value in variables.items()}

    def replace(match):
        name = match.group(1).strip().lower()
        return html.escape(str(lowered.get(name, "")), quote=True)

    text = _VAR_RE.sub(replace, text)
    text = re.sub(r"\{FormFolder\}", "", text, flags=re.IGNORECASE)
    text = re.sub(r"<script\b[^>]*>.*?</script>", "", text,
                   flags=re.IGNORECASE | re.DOTALL)
    folder_uri = Path(path).resolve().parent.as_uri() + "/"
    base = '<base href="%s">' % html.escape(folder_uri, quote=True)
    if re.search(r"<head\b[^>]*>", text, flags=re.IGNORECASE):
        text = re.sub(r"(<head\b[^>]*>)", r"\1\n" + base, text,
                      count=1, flags=re.IGNORECASE)
    else:
        text = "<head>%s</head>%s" % (base, text)
    return text


def editable_document_html(path):
    """Turn a paper-only Winlink worksheet into an editable browser copy."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except Exception:
        return None

    text = re.sub(r"<script\b[^>]*>.*?</script>", "", text,
                  flags=re.IGNORECASE | re.DOTALL)
    folder_uri = Path(path).resolve().parent.as_uri() + "/"
    additions = """<base href="%s">
<style>
#paper-editor-bar { position: sticky; top: 0; z-index: 9999; display: flex;
  gap: 8px; align-items: center; padding: 8px; background: #203040;
  color: white; font: 14px sans-serif; }
#paper-editor-bar button { padding: 6px 12px; cursor: pointer; }
[data-paper-edit] { min-height: 1.2em; outline: 1px dashed #7aa7d9; }
[data-paper-edit]:focus { background: #fffbe6; outline: 2px solid #2583d8; }
@media print { #paper-editor-bar { display: none; } [data-paper-edit] { outline: 0; } }
</style>""" % html.escape(folder_uri, quote=True)
    if re.search(r"<head\b[^>]*>", text, flags=re.IGNORECASE):
        text = re.sub(r"(<head\b[^>]*>)", r"\1\n" + additions, text,
                      count=1, flags=re.IGNORECASE)
    else:
        text = "<head>%s</head>%s" % (additions, text)

    text = re.sub(
        r"<(td|th|div|p|span)(\b[^>]*)>(?!(?:\s*<(?:table|td|th|tr|tbody|thead|div|p|span)\b))",
        r'<\1\2 data-paper-edit="true" contenteditable="true">',
        text,
        flags=re.IGNORECASE,
    )
    toolbar = """<div id="paper-editor-bar">
<strong>Editable paper worksheet</strong>
<button onclick="window.print()">Print / Save PDF</button>
<button onclick="saveCopy()">Save copy</button>
<span>Changes are kept in this file while it is open.</span>
</div>"""
    script = """<script>
function saveCopy() {
  const copy = '<!doctype html>' + document.documentElement.outerHTML;
  const blob = new Blob([copy], {type: 'text/html'});
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = 'completed-worksheet.html';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
document.addEventListener('input', function () {
  try { localStorage.setItem(location.href, document.body.innerHTML); } catch (e) {}
});
try {
  const saved = localStorage.getItem(location.href);
  if (saved) document.body.innerHTML = saved;
} catch (e) {}
</script>"""
    if re.search(r"<body\b[^>]*>", text, flags=re.IGNORECASE):
        text = re.sub(r"(<body\b[^>]*>)", r"\1\n" + toolbar, text,
                      count=1, flags=re.IGNORECASE)
    else:
        text = "<body>%s%s</body>" % (toolbar, text)
    return re.sub(r"</body\s*>", script + "</body>", text,
                  count=1, flags=re.IGNORECASE)


def find_display_form(plugin, display_name):
    """Find a display form anywhere below this plugin's forms directory."""
    wanted = os.path.basename(display_name or "").lower()
    if not wanted:
        return None
    forms_root = os.path.join(plugin.plugin_dir, "forms")
    for root, _dirs, files in os.walk(forms_root):
        for name in files:
            if name.lower() == wanted:
                return os.path.join(root, name)
    return None


def render_form(form_id, fields, sender=""):
    """The readable rendering of one decoded form (a chat note's text)."""
    lines = []
    head = "Form"
    if form_id:
        head += " %s" % form_id
    if sender:
        head += " from %s" % sender
    lines.append(head)
    for name, value in fields:
        if value is None or value == "":
            lines.append("  %s: (empty)" % name)
        else:
            lines.append("  %s: %s" % (name, value))
    if len(fields) == 0:
        lines.append("  (no fields)")
    return "\n".join(lines)


def _matching_compact_form(plugin, record):
    for spec in getattr(plugin, "forms", []):
        for form in spec.get("forms", []):
            manifest = form.get("manifest") or {}
            if (manifest.get("compact_safe", True)
                    and manifest.get("template_hash") == record["template_hash"]
                    and manifest.get("schema_hash") == record["schema_hash"]
                    and int(manifest.get("variant", 0)) == record["variant"]):
                return spec, form, manifest
    return None, None, None


def _decode_compact_entry(plugin, record):
    from . import templates as _templates

    spec, form, manifest = _matching_compact_form(plugin, record)
    if spec is None:
        return None
    names = manifest.get("schema", [])
    if len(record["values"]) != len(names):
        raise ValueError("compact form value count does not match schema")
    allowed_metadata = {"Callsign", "MsgSender", "DateTime", "Position"}
    metadata = record["metadata"]
    if any(name not in allowed_metadata
           or isinstance(value, (dict, list))
           for name, value in metadata.items()):
        raise ValueError("compact form metadata is invalid")
    values = dict(metadata)
    values.update(dict(zip(names, record["values"])))
    subject = _templates.fill_template_text(
        spec["template"].get("subject", ""), values)
    body = _templates.fill_template_text(
        spec["template"].get("msg", ""), values)
    variables = {str(name).lower(): value for name, value in values.items()}
    variables.update({
        "msgsubject": subject,
        "msgbody": body,
        "msgsender": str(values.get("MsgSender", values.get("Callsign", ""))),
    })
    return {
        "form_id": manifest.get("display_form") or form.get("id") or "",
        "fields": [(name, values.get(name, "")) for name in names],
        "variables": variables,
        "parameters": {
            "display_form": manifest.get("display_form") or "",
            "template_hash": manifest.get("template_hash") or "",
            "schema_hash": manifest.get("schema_hash") or "",
            "compact": "True",
        },
        "display_file": spec.get("display_files", [None])[0]
        if spec.get("display_files") else None,
    }


def make_receiver(plugin, tab, on_received=None):
    """Register an on_message handler on `plugin`.

    The handler decodes any `for_me` record, stores it on
    `plugin.received` (a list of dicts), and appends a chat note. When
    `on_received` is given it is called with the decoded dict (so the tab
    can re-lay out).
    """

    @plugin.on_message
    def on_message(message):
        try:
            if not message.for_me:
                return
            control = decode_control(message.data)
            if control is not None:
                kind = control.get("kind")
                if kind == "capability_query" and message.path == "session":
                    plugin.log("Compact capability query from %s" % (
                        message.sender or "?"))
                    plugin.send(
                        data=encode_control(
                            "capability_ack", version=1, compact=True),
                        path="session")
                elif (kind == "capability_ack"
                      and message.sender == plugin.partner
                      and control.get("compact") is True
                      and control.get("version") == 1
                      and not isinstance(control.get("version"), bool)
                      and message.path == "session"):
                    plugin.peer_compact = True
                    plugin.log("Compact capability acknowledged by %s" % (
                        message.sender or "?"))
                elif kind == "need_full" and message.path == "session":
                    plugin.log("Peer %s requested full XML fallback for %s" % (
                        message.sender or "?", control.get("request_id", "")[:12]))
                    request_id = str(control.get("request_id", ""))
                    pending = plugin.compact_pending.get(request_id)
                    if (pending is not None
                            and pending.get("peer") == message.sender):
                        plugin.compact_pending.pop(request_id, None)
                        payload, _compressed = encode_wire(pending["xml"])
                        if len(payload) <= plugin.room("session"):
                            plugin.send(data=payload, path="session")
                        else:
                            error = (
                                "Full XML fallback is %d bytes; session room is %d"
                                % (len(payload), plugin.room("session")))
                            plugin.log(error)
                            plugin.tell(error, title="Template fallback", tab=tab)
                            plugin.send(
                                data=encode_control(
                                    "fallback_failed", request_id=request_id,
                                    reason=error),
                                path="session")
                elif kind == "fallback_failed" and message.path == "session":
                    reason = str(control.get("reason", "Full XML fallback failed"))
                    plugin.log(reason)
                    plugin.tell(reason, title="Template fallback", tab=tab)
                return
            fingerprint = hashlib.sha256(
                (message.sender or "").encode("utf-8") + b"\0" + message.data
            ).hexdigest()
            if any(item.get("fingerprint") == fingerprint
                   for item in plugin.received):
                return
            try:
                compact = decode_compact(message.data)
            except (TypeError, ValueError, json.JSONDecodeError, zlib.error):
                request_id = compact_request_id(message.data)
                if request_id and message.path == "session":
                    plugin.send(
                        data=encode_control(
                            "need_full", request_id=request_id),
                        path="session")
                return
            decoded = None
            if compact is not None:
                try:
                    decoded = _decode_compact_entry(plugin, compact)
                except (TypeError, ValueError):
                    decoded = None
                if decoded is None:
                    if compact.get("request_id"):
                        plugin.send(
                            data=encode_control(
                                "need_full",
                                request_id=compact["request_id"],
                                template_hash=compact["template_hash"]),
                            path="session")
                    return
                form_id = decoded["form_id"]
                fields = decoded["fields"]
                variables = decoded["variables"]
                parameters = decoded["parameters"]
            else:
                form_id, parameters, variables = decode_xml_detail(message.data)
                if form_id is None:
                    form_id, fields = decode_xml(message.data)
                    variables = dict(fields)
                    parameters = {}
                else:
                    fields = [(name, value) for name, value in variables.items()
                              if name not in ("msgsubject", "msgbody", "msgto", "msgcc",
                                              "msgsender", "msgp2p", "msgro", "msgpostoffice",
                                              "msgisreply", "msgisforward", "msgisacknowledgement",
                                              "msgseqnum", "submit", "parseme")]
            entry = {
                "form_id": form_id,
                "fields": fields,
                "variables": variables,
                "parameters": parameters,
                "sender": message.sender or "",
                "notice": message.notice or "",
                "path": message.path or "",
                "display_text": "",
                "fingerprint": fingerprint,
                "received_at": message.heard or message.time,
                "sent_at": message.time,
            }
            if form_id is None and not fields:
                # Not our schema — leave it alone (maybe the text fallback).
                return

            display_file = decoded.get("display_file") if decoded else None
            display_path = (
                os.path.join(plugin.plugin_dir, display_file)
                if display_file else find_display_form(plugin, form_id))
            if display_path:
                entry["display_path"] = display_path
                entry["display_text"] = render_display_html(display_path, variables) or ""
            plugin.received.append(entry)
            try:
                plugin.note(_one_line_note(form_id, fields, message.sender),
                            tab="broadcast", call=message.sender or None)
            except Exception as e:
                plugin.log("note failed: %s" % e)
            if on_received is not None:
                on_received(entry)
        except Exception as e:
            plugin.log("receiver: %s" % e)

    return on_message


def _one_line_note(form_id, fields, sender):
    """A single-line, plain-ASCII summary of a received form (the chat note)."""
    head = "Form %s" % (form_id or "?")
    if sender:
        head += " from %s" % sender
    if fields:
        parts = []
        for n, v in fields[:5]:
            parts.append("%s=%s" % (n, v if v not in (None, "") else "(empty)"))
        head += " — " + ", ".join(parts)
        if len(fields) > 5:
            head += ", …"
    head = "".join(c if 0x20 <= ord(c) != 0x7F else " " for c in head)
    return head[:200]
