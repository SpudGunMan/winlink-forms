"""Build and send validated RMS Express 1.0 form records over Ragtime."""

import re
import uuid
import xml.etree.ElementTree as ET
from .wire import COMPACT_MAGIC, encode as encode_wire, encode_compact

APP = 0xF002


def build_xml(form_id, fields, template=None, values=None):
    """Build the RMS Express `RMS_Express_Form` XML 1.0 envelope."""
    import datetime

    values = dict(values or {})
    template = template or {}
    subject = template.get("subject", "")
    msg = template.get("msg", "")

    variables = dict(fields)
    variables["submit"] = "Submit"
    variables["msgsubject"] = subject
    variables["msgbody"] = msg
    variables["msgto"] = values.get("msgto", values.get("To", ""))
    variables["msgcc"] = values.get("msgcc", "")
    variables["msgsender"] = values.get("MsgSender", values.get("Callsign", values.get("Call", "")))
    variables["msgp2p"] = str(values.get("msgp2p", "False"))
    variables["msgro"] = str(values.get("msgro", "False"))
    variables["msgpostoffice"] = str(values.get("msgpostoffice", "False"))
    variables["msgisreply"] = str(values.get("msgisreply", "False"))
    variables["msgisforward"] = str(values.get("msgisforward", "False"))
    variables["msgisacknowledgement"] = str(values.get("msgisacknowledgement", "False"))
    variables["msgseqnum"] = str(values.get("msgseqnum", "0"))
    variables["testcall"] = str(values.get("testcall", variables["msgsender"]))

    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S")
    sender = variables["msgsender"]
    root = ET.Element("RMS_Express_Form")
    params = ET.SubElement(root, "form_parameters")
    ET.SubElement(params, "xml_file_version").text = "1.0"
    ET.SubElement(params, "rms_express_version").text = str(values.get("ProgramVersion", "") or "")
    ET.SubElement(params, "submission_datetime").text = str(values.get("SubmissionDateTime", now))
    ET.SubElement(params, "senders_callsign").text = str(sender)
    ET.SubElement(params, "grid_square").text = str(values.get("Position", "") or "")
    ET.SubElement(params, "display_form").text = str(form_id or "")
    ET.SubElement(params, "reply_template").text = str(template.get("reply_template", "") or "")

    variables_node = ET.SubElement(root, "variables")
    for name, value in variables.items():
        tag = re.sub(r"[^A-Za-z0-9_.-]", "_", str(name)).lower()
        ET.SubElement(variables_node, tag).text = "" if value is None else str(value)

    ET.indent(root, space="  ")
    declaration = '<?xml version="1.0"?>\n'
    return (declaration + ET.tostring(root, encoding="unicode")).encode("utf-8")


def build_message(template, form, values):
    """(subject, msg) for a filled form.

    `template` is the parsed template dict; `form` is the parsed form
    dict; `values` is a {name: value} dict of every input's value (text,
    hidden, select, radio-group, checkbox, textarea). The special insertions
    (MsgSender, ProgramVersion, {Callsign}, {DateTime}, ...) are resolved
    from `values` first, so the template fills against the same dict.
    """
    from . import templates as _templates

    filled = dict(values)
    subject = _templates.fill_template_text(template.get("subject", ""), filled)
    msg = _templates.fill_template_text(template.get("msg", ""), filled)
    to = _templates.fill_template_text(template.get("to", ""), filled)
    return subject, msg, to


def form_fields(form, values):
    """The (name, value) list for a parsed form.

    Radio-group values come from the checked option; checkboxes use their
    value when checked; text/hidden/select/textarea use their raw value.
    """
    fields = []
    for inp in form.get("inputs", []):
        kind = inp.get("kind")
        name = inp.get("name")
        if not name:
            continue
        if kind == "radio-group":
            value = values.get(name, inp.get("value", ""))
            if not value:
                value = inp.get("value", "")
            fields.append((name, value))
        elif kind == "checkbox":
            checked = bool(values.get(name, inp.get("checked", False)))
            fields.append((name, inp.get("value", "1") if checked else ""))
        else:
            fields.append((name, values.get(name, inp.get("value", ""))))
    return fields


def pack_message(template, form, values):
    """(subject, msg, to, xml_bytes) for one filled form."""
    subject, msg, to = build_message(template, form, values)
    fields = form_fields(form, values)
    envelope_template = dict(template or {})
    envelope_template["subject"] = subject
    envelope_template["msg"] = msg
    envelope_template["to"] = to
    display_form = form.get("display_form") or form.get("id") or ""
    xml_bytes = build_xml(display_form, fields, envelope_template, values)
    return subject, msg, to, xml_bytes


def validate_form(template, form, values):
    """Return a list of user-actionable send blockers."""
    errors = []
    for inp in form.get("inputs", []):
        if not inp.get("required") or inp.get("disabled"):
            continue
        name = inp.get("name", "")
        value = values.get(name, inp.get("value", ""))
        if not str(value or "").strip():
            errors.append("Missing required field: %s" % (
                inp.get("label") or name or "field"))

    filled = None
    from . import templates as _templates
    for field in ("subject", "msg"):
        unresolved = []
        filled = _templates.fill_template_text(
            template.get(field, ""), values, unresolved)
        if unresolved:
            errors.append("Unresolved %s value%s: %s" % (
                field, "s" if len(unresolved) > 1 else "",
                ", ".join(sorted(set(unresolved)))))
        if field == "subject" and not filled.strip():
            errors.append("Subject is empty")
    return errors


def notice_for(subject, max_bytes=48):
    """A short human-readable notice: plain ASCII, at most max_bytes.

    Ragtime rejects a notice that carries anything outside printable ASCII
    (see `_plain`), so non-plain characters are dropped, never kept.
    """
    text = (subject or "form").strip()
    text = "".join(c if 0x20 <= ord(c) <= 0x7E else " " for c in text)
    text = " ".join(text.split()) or "form"
    data = text.encode("utf-8")
    if len(data) <= max_bytes:
        return text
    # Cut to a byte limit that leaves room for the "..." marker.
    keep = max_bytes - 3
    cut = data[:keep].decode("utf-8", errors="ignore").rstrip()
    return (cut + "...") if cut else "form..."


def send_form(plugin, form, values, template=None, path="session", to=None,
              notice=None, start=False, on_state=None, compact=False):
    """Pack and send one filled form via the plugin's own send.

    `path` is "session" (default, the ragchew) or "broadcast" (D2G).

    Returns a dict:
        {"ok": bool, "outgoing": Outgoing|None, "error": str|None,
         "subject": str, "notice": str, "bytes": int}

    `ok` is False when there is nothing to send (e.g. a zero-input form
    with no template text) or when the data cannot fit the path's limit —
    the caller can tell the operator either way.
    """
    from . import templates as _templates

    template = template or {"subject": "", "msg": "", "to": ""}
    form = dict(form or {})
    if not form.get("display_form"):
        from . import templates as _template_module
        _input_name, display_names = _template_module.form_names(template)
        form["display_form"] = display_names[0] if display_names else form.get("id", "")
    blockers = validate_form(template, form, values)
    if blockers:
        return {
            "ok": False, "outgoing": None, "error": "; ".join(blockers),
            "subject": template.get("subject", ""), "notice": "", "bytes": 0,
        }
    subject, msg, to_default, xml_bytes = pack_message(template, form, values)
    if not xml_bytes:
        return {"ok": False, "outgoing": None, "error": "nothing to send",
                "subject": subject, "notice": "", "bytes": 0}
    payload, compressed = encode_wire(xml_bytes)
    compact_request = ""
    manifest = form.get("manifest") or {}
    if (compact and path == "session" and manifest.get("template_hash")
            and manifest.get("compact_safe", True)):
        compact_request = uuid.uuid4().hex
        indexed_values = [
            values.get(name, "")
            for name in manifest.get("schema", [])
        ]
        metadata = {
            "Callsign": values.get("Callsign", values.get("Call", "")),
            "MsgSender": values.get("MsgSender", values.get("Callsign", "")),
            "DateTime": values.get("DateTime", ""),
            "Position": values.get("Position", ""),
        }
        compact_payload = encode_compact(
            manifest["template_hash"],
            manifest["schema_hash"],
            manifest.get("variant", 0),
            indexed_values,
            metadata,
            compact_request,
        )
        if len(compact_payload) < len(payload):
            payload = compact_payload
            compressed = True
            plugin.compact_pending[compact_request] = {
                "xml": xml_bytes,
                "peer": plugin.partner,
            }
            if len(plugin.compact_pending) > 32:
                oldest = next(iter(plugin.compact_pending))
                plugin.compact_pending.pop(oldest, None)

    # Session (ragchew) sends go to the partner: `to` must be omitted (a
    # `to` on a session send is wrong). Broadcast (D2G) sends may carry the
    # template's To: line, which names the recipient callsign — but only
    # when it names one: a To: line that still holds an unresolved reference
    # (e.g. `<var To>` with no value) is not a callsign, so drop it.
    if path == "session":
        out_to = None
    else:
        out_to = to if to is not None else (to_default or None)
        if out_to and _templates.refs_in(out_to):
            plugin.log("send_form: To: line %r has unresolved references — sending without recipient" % out_to)
            out_to = None

    out_notice = notice if notice is not None else notice_for(subject)

    # The message on this path must fit: data + notice + 1 <= max_data
    # (see PLUGINS.md, "Send"). If the notice does not leave room, retry
    # with no notice. If it still does not fit, refuse honestly.
    notice_candidates = [out_notice] if out_notice else [None]
    if out_notice:
        notice_candidates.append(None)

    for cand in notice_candidates:
        room = plugin.room(path, cand)
        if len(payload) <= room:
            def _send_state(outgoing):
                if outgoing.state == "rejected" and compact_request:
                    plugin.compact_pending.pop(compact_request, None)
                if on_state is not None:
                    on_state(outgoing)

            outgoing = plugin.send(data=payload, path=path, to=out_to,
                                   notice=cand, start=start, on_state=_send_state)
            return {"ok": True, "outgoing": outgoing, "error": None,
                    "subject": subject, "notice": cand or "", "bytes": len(payload),
                    "raw_bytes": len(xml_bytes), "compressed": compressed,
                    "compact": bool(
                        compact_request and payload.startswith(COMPACT_MAGIC))}

    reason = ("form too big: %d bytes%s, room is %d on %s (notice %r)"
              % (len(payload),
                 " compressed from %d" % len(xml_bytes) if compressed else "",
                 plugin.room(path, out_notice), path, out_notice))
    plugin.log("send_form: %s" % reason)
    if compact_request:
        plugin.compact_pending.pop(compact_request, None)
    return {"ok": False, "outgoing": None, "error": reason,
            "subject": subject, "notice": out_notice or "", "bytes": len(payload),
            "raw_bytes": len(xml_bytes), "compressed": compressed}
