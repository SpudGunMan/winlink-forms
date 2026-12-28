"""Winlink Express template (.txt) parser.

Reads a template file (never modifies it) and returns a structured
dict::

    {
        "form": <display form filename(s), comma-separated>,
        "to": <text after "To:">,
        "subject": <text after "Subject:">,
        "msg": <everything after "Msg:", to EOF>,
        "reply_template": <text after "ReplyTemplate:"> or None,
    }

Lines are matched case-insensitively against `Form:`, `To:`, `Subject:`,
`Msg:` and `ReplyTemplate:`. The first `Form:` line wins for the display
form; anything after `Msg:` is the message body (it runs to EOF).

Template text uses `<var X>` / `<var X>...`-style insertions plus the two
undocumented special insertions `<MsgSender>` and `<ProgramVersion>`
(marked unverified — see README). `fill_template(...)` substitutes values
against a dict and reports what could not be resolved.
"""

import re

_LINE_RE = re.compile(r"^\s*(Form|To|Subject|Msg|ReplyTemplate)\s*:\s*(.*)$", re.IGNORECASE)

#: Special insertions that are not `<var ...>` refs. Undocumented in the
#: Winlink Express documentation; marked unverified.
_SPECIAL_RE = re.compile(r"<(MsgSender|ProgramVersion)>")

#: `<var X>` refs (the documented form).
_VAR_RE = re.compile(r"<var\s+([A-Za-z][A-Za-z0-9_]*)\s*>")

#: `{Operator}` insertions (the operator form used inside HTML forms).
_OPERATOR_RE = re.compile(r"\{([A-Za-z][A-Za-z0-9_]*)\}")


def parse_template_text(text):
    """Parse template text into the structure described above."""
    result = {"form": "", "to": "", "subject": "", "msg": "", "reply_template": None}
    section = None  # which section the next lines go to
    for raw in (text or "").splitlines():
        line = raw.rstrip("\r")
        m = _LINE_RE.match(line)
        if m:
            key = m.group(1).lower()
            value = m.group(2).strip()
            if key == "form" and not result["form"]:
                result["form"] = value
            elif key == "to":
                result["to"] = value
            elif key == "subject":
                result["subject"] = value
            elif key == "msg":
                section = "msg"
                if value:
                    result["msg"] = value
                continue
            elif key == "replytemplate":
                section = "reply_template"
                result["reply_template"] = value or ""
                continue
            else:
                section = None
            continue
        if section == "msg":
            if line.strip() or result["msg"]:
                result["msg"] += ("\n" if result["msg"] else "") + line
        elif section == "reply_template":
            if line.strip() or result["reply_template"]:
                result["reply_template"] = (result["reply_template"] or "") + ("\n" if result["reply_template"] else "") + line
    return result


def parse_template(path):
    """Parse a template file. Returns the same structure."""
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return parse_template_text(f.read())


def display_forms(template):
    """The display form(s) named by the `Form:` line, comma-separated.

    The first entry is the input form.  Every remaining entry is a receiving
    display form.  Keeping this split explicit prevents viewer HTML from
    being loaded as an editable form.
    """
    raw = (template or {}).get("form", "") or ""
    return [p.strip() for p in raw.split(",") if p.strip()]


def form_names(template):
    """Return (input_form, display_forms) from a template."""
    names = display_forms(template)
    return (names[0] if names else ""), names[1:]


def refs_in(text):
    """The set of template variable names referenced in `text`.

    Includes `<var X>` refs and `{X}` operator-style refs, plus the special
    insertions MsgSender / ProgramVersion (as bare names).
    """
    refs = set()
    for m in _VAR_RE.finditer(text or ""):
        refs.add(m.group(1))
    for m in _SPECIAL_RE.finditer(text or ""):
        refs.add(m.group(1))
    for m in _OPERATOR_RE.finditer(text or ""):
        refs.add(m.group(1))
    return refs


def fill_template_text(text, values, unresolved=None):
    """Substitute `<var X>` / `{X}` / special insertions in `text`.

    `values` maps a variable name (e.g. "cmd", "MsgSender") to its value.
    Missing names are left as-is and reported via `unresolved` (a list of
    names). Returns the filled text.
    """
    values = values or {}

    def _var(m):
        name = m.group(1)
        if name in values:
            return str(values[name])
        if unresolved is not None:
            unresolved.append(name)
        return m.group(0)

    def _special(m):
        name = m.group(1)
        if name in values:
            return str(values[name])
        if unresolved is not None:
            unresolved.append(name)
        return m.group(0)

    def _op(m):
        name = m.group(1)
        if name in values:
            return str(values[name])
        if unresolved is not None:
            unresolved.append(name)
        return m.group(0)

    out = _VAR_RE.sub(_var, text or "")
    out = _SPECIAL_RE.sub(_special, out)
    out = _OPERATOR_RE.sub(_op, out)
    return out


def fill_template(template, values, unresolved=None):
    """Fill a parsed template dict against `values`.

    Returns {"to": ..., "subject": ..., "msg": ..., "reply_template": ...}
    with every insertion substituted. The `Form:` line is never filled.
    """
    values = dict(values or {})
    # The display form line is not substituted: it is the .html file the
    # operator opens, not a message field.
    return {
        "to": fill_template_text(template.get("to", ""), values, unresolved),
        "subject": fill_template_text(template.get("subject", ""), values, unresolved),
        "msg": fill_template_text(template.get("msg", ""), values, unresolved),
        "reply_template": fill_template_text(template.get("reply_template", "") or "", values, unresolved),
    }
