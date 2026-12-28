"""Winlink Express HTML form parser.

Reads a Winlink Express form (never modifies it) and returns a structured
list of forms. Each form is a dict::

    {
        "id": <form id>,
        "action": <form action>,            # resolved, never used to POST
        "enctype": <form enctype>,
        "method": <form method>,
        "inputs": [<input dict>, ...],     # ordered as they appear
    }

Each input dict is::

    {
        "kind": "text" | "hidden" | "radio-group" | "checkbox"
                | "select" | "textarea",
        "name": <name>,
        "label": <pending label text>,     # for radio-group: the group's label
        "value": <default value, resolved>,
        "options": [{"value": str, "label": str, "checked": bool}, ...] | None,
        "checked": bool,                    # checkbox/radio-group
        "required": bool,
        "placeholder": str,
        "maxlength": int | None,
        "size": int | None,
        "rows": int | None,                 # textarea only
        "disabled": bool,
        "style": str,
        "group": <radio group name> | None, # radio-group only
    }

Non-data controls are skipped: submit/reset/button/file/image/regular inputs
and textareas with `display:none` styling (internal plumbing, e.g. `parseme`).
Hidden inputs are kept — they carry the message's To/cmd/testCall.

Radio inputs are grouped by `name` into one "radio-group" input whose
`options` are the individual radios. Option labels come from the `<label>`
right after each radio (the POTA-SOTA example) or from the radio's value.

Insertion operators in attribute values, select option text and textarea
text (e.g. `value="{Callsign}"`) are resolved at load time against the
`values` dict passed to the parse functions. Unknown operators are left as-is
and reported in `unresolved`.
"""

import html.parser
import re
from . import aliases

#: Insertion operators documented in the create_templates.pdf / RMS Express
#: HTML Forms documentation. Resolved against the station state at load.
OPERATORS = (
    "Callsign",
    "DateTime",
    "Position",
    "FormFolder",
    "FormServer",
    "FormPort",
    "MsgSender",
    "ProgramVersion",
)

_OPERATOR_RE = re.compile(
    r"\{(%s)\}" % "|".join(re.escape(op) for op in OPERATORS)
)

#: Input types that are not data (buttons / file pickers / internal plumbing).
_SKIP_TYPES = {"submit", "reset", "button", "file", "image", "regular"}

_DISPLAY_NONE_RE = re.compile(r"display\s*:\s*none", re.IGNORECASE)

#: Block-level tags whose start clears the pending label (their content is
#: never a field label on its own).
_BLOCK_TAGS = {
    "html", "head", "body", "p", "div", "table", "thead", "tbody", "tfoot",
    "tr", "caption", "fieldset", "hr", "ul", "ol",
    "li", "section", "article", "header", "footer", "nav", "main", "aside",
    "h1", "h2", "h3", "h4", "h5", "h6", "figure", "figcaption", "blockquote",
    "pre", "dl", "dt", "dd",
}

#: Tags whose entire subtree (including text) is ignored entirely.
_SKIP_TAGS = {"style", "script"}


def _is_examples_span(tag, attrs):
    if tag != "span":
        return False
    cls = attrs.get("class") or ""
    return "examples" in cls.split()


def resolve_values(text, values, unresolved=None):
    """Resolve `{Operator}` insertions in `text` against `values`.

    Unknown/missing operators are left untouched and reported via the
    `unresolved` list (or skipped entirely when it is None).
    """
    if not text:
        return text

    def _sub(m):
        op = m.group(1)
        if op in values:
            return str(values[op])
        if unresolved is not None:
            unresolved.append(op)
        return m.group(0)

    return _OPERATOR_RE.sub(_sub, str(text))


def _collapse(text):
    return " ".join((text or "").split())


def _int_or_none(v):
    if v is None:
        return None
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


class _FormParser(html.parser.HTMLParser):
    def __init__(self, values=None, automatic_inputs=None):
        super().__init__(convert_charrefs=True)
        self.values = dict(values or {})
        self.unresolved = []
        self.forms = []
        self._form = None            # dict being built
        self._inputs = []            # raw input dicts for the current form
        self._current_select = None  # select dict being built
        self._current_option = None  # option dict being built
        self._textarea = None        # textarea dict being built
        self._label_buf = None       # list of strings while inside a <label>
        self._pending_label = ""     # label text waiting for the next input
        self._pending_required = False
        self._label_class = ""
        self._skip_stack = []        # tags being ignored (style/script/example spans)
        self._legend_buf = None      # list of strings while inside a <legend>
        self._legend_text = ""       # text of the current form's <legend>
        self.automatic_inputs = set(
            automatic_inputs if automatic_inputs is not None
            else aliases.automatic_names())

    # -- parsing callbacks ─────────────────────────────────────────────────

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs or ())
        tag = tag.lower()

        # Ignored subtrees: <style>, <script> bodies and example spans (the
        # POTA-SOTA `<span class="examples">`). Track every tag inside the
        # ignored region so their end tags pop the stack correctly.
        if tag in _SKIP_TAGS or _is_examples_span(tag, attrs) or self._skip_stack:
            self._skip_stack.append(tag)
            return

        if tag == "form":
            if self._form is not None:
                self._close_form()
            self._form = {
                "id": (attrs.get("id") or "form").strip() or "form",
                "action": self._resolve(attrs.get("action", "")),
                "enctype": attrs.get("enctype", ""),
                "method": (attrs.get("method") or "post").strip().lower(),
                "inputs": [],
            }
            self._inputs = []
            self._pending_label = ""
            self._pending_required = False
            self._label_buf = None
            self._legend_buf = None
            self._legend_text = ""
            return
        if self._form is None:
            return
        if tag == "legend":
            # A fieldset caption: never a field label. Capture it so a
            # radio-group (e.g. POTA-SOTA vsp/vsa) can fall back to it.
            self._pending_label = ""
            self._pending_required = False
            self._legend_buf = []
            return
        if tag in _BLOCK_TAGS:
            self._pending_label = ""
            self._pending_required = False
            return
        if tag == "label":
            self._label_buf = []
            self._label_class = attrs.get("class") or ""
            return
        if tag == "input":
            self._flush_label_buffer()
            self._input(attrs)
            return
        if tag == "select":
            self._flush_label_buffer()
            self._select_open(attrs)
            return
        if tag == "option":
            if self._current_select is not None:
                self._option_open(attrs)
            return
        if tag == "textarea":
            self._flush_label_buffer()
            self._textarea_open(attrs)
            return

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self._skip_stack:
            if self._skip_stack[-1] == tag:
                self._skip_stack.pop()
            return
        if tag == "form":
            self._close_form()
            return
        if tag == "legend":
            self._legend_text = _collapse(" ".join(self._legend_buf or []))
            self._legend_buf = None
            return
        if tag == "label":
            self._label_end()
            return
        if tag == "select":
            self._select_close()
            return
        if tag == "option":
            self._option_close()
            return
        if tag == "textarea":
            self._textarea_close()
            return

    def handle_data(self, data):
        if self._skip_stack:
            return
        if self._form is None:
            return
        if self._legend_buf is not None:
            self._legend_buf.append(data)
            return
        if self._label_buf is not None:
            self._label_buf.append(data)
            return
        if self._current_option is not None:
            self._current_option["_buf"] += data
            return
        if self._textarea is not None:
            self._textarea["_buf"] += data
            return
        if data.strip():
            # Plain text between tags accumulates as the pending label for
            # the next field. Block-tag boundaries clear it (see
            # handle_starttag) so text from nav/footer/other cells never
            # leaks into a label.
            self._pending_label = _collapse(
                (self._pending_label + " " + data)
                if self._pending_label else data
            )

    # -- helpers ───────────────────────────────────────────────────────────

    def _resolve(self, text):
        return resolve_values(text, self.values, self.unresolved)

    def _flush_label_buffer(self):
        """Fold an in-progress <label> buffer into the pending label."""
        if self._label_buf is None:
            return
        text = _collapse(" ".join(self._label_buf))
        self._label_buf = None
        if text:
            self._pending_label = (
                (self._pending_label + " " + text).strip()
                if self._pending_label else text
            )
            if "required-field" in self._label_class.split():
                self._pending_required = True
            self._label_class = ""

    def _label_end(self):
        text = _collapse(" ".join(self._label_buf or []))
        self._label_buf = None
        if not text:
            self._label_class = ""
            return
        # The POTA-SOTA example puts the <label> AFTER each radio input:
        # attach it to that radio (if it has none yet) rather than to the
        # next field.
        last = self._inputs[-1] if self._inputs else None
        if (
            last is not None
            and last["kind"] == "radio"
            and not last["option_label"]
        ):
            last["option_label"] = text
            self._label_class = ""
            return
        self._pending_label = (
            (self._pending_label + " " + text).strip()
            if self._pending_label else text
        )
        if "required-field" in self._label_class.split():
            self._pending_required = True
        self._label_class = ""

    def _pending_label_value(self):
        text = self._pending_label
        self._pending_label = ""
        return text

    # -- elements ──────────────────────────────────────────────────────────

    def _input(self, attrs):
        name = (attrs.get("name") or "").strip()
        kind_raw = (attrs.get("type") or "text").strip().lower()
        if kind_raw in _SKIP_TYPES or not name:
            return
        if "disabled" in attrs:
            return
        if "readonly" in attrs and name not in self.automatic_inputs:
            return
        style = attrs.get("style", "")
        if kind_raw == "text" and _DISPLAY_NONE_RE.search(style):
            # display:none text input: internal plumbing, not data.
            return
        group_label = self._pending_label_value()
        required = self._pending_required
        self._pending_required = False
        input_dict = {
            "kind": {"hidden": "hidden", "radio": "radio",
                     "checkbox": "checkbox"}.get(kind_raw, "text"),
            "name": name,
            "label": group_label,
            "option_label": "",
            "value": self._resolve(attrs.get("value", "")),
            "options": None,
            "checked": "checked" in attrs,
            "required": "required" in attrs or required,
            "placeholder": self._resolve(attrs.get("placeholder", "")),
            "maxlength": _int_or_none(attrs.get("maxlength")),
            "size": _int_or_none(attrs.get("size")),
            "rows": None,
            "disabled": "disabled" in attrs,
            "readonly": "readonly" in attrs,
            "style": style,
            "group": name if kind_raw == "radio" else None,
            "legend_text": self._legend_text if kind_raw == "radio" else "",
        }
        if input_dict["kind"] == "checkbox" and not input_dict["value"]:
            input_dict["value"] = "on"
        self._inputs.append(input_dict)

    def _select_open(self, attrs):
        name = (attrs.get("name") or "").strip()
        if not name:
            return
        if "disabled" in attrs:
            return
        self._current_select = {
            "kind": "select",
            "name": name,
            "label": self._pending_label_value(),
            "value": "",
            "options": [],
            "checked": False,
            "required": "required" in attrs or self._pending_required,
            "placeholder": "",
            "maxlength": None,
            "size": _int_or_none(attrs.get("size")),
            "rows": None,
            "disabled": "disabled" in attrs,
            "style": attrs.get("style", ""),
            "group": None,
        }
        self._pending_required = False

    def _option_open(self, attrs):
        self._option_close_if_any()
        self._current_option = {
            "value": self._resolve(attrs.get("value", "")),
            "label": "",
            "checked": "selected" in attrs or "checked" in attrs,
            "_buf": "",
        }

    def _option_close(self):
        if self._current_option is None:
            return
        opt = self._current_option
        self._current_option = None
        label = _collapse(opt.pop("_buf"))
        if not label:
            label = opt["value"]
        if not opt["value"]:
            opt["value"] = label
        opt["label"] = label
        if self._current_select is not None:
            self._current_select["options"].append(opt)

    def _option_close_if_any(self):
        if self._current_option is not None:
            self._option_close()

    def _select_close(self):
        if self._current_select is None:
            return
        self._option_close_if_any()
        sel = self._current_select
        self._current_select = None
        sel["value"] = _selected_value(sel["options"])
        self._inputs.append(sel)

    def _textarea_open(self, attrs):
        name = (attrs.get("name") or "").strip()
        style = attrs.get("style", "")
        if not name:
            return
        if "readonly" in attrs or "disabled" in attrs:
            return
        if _DISPLAY_NONE_RE.search(style):
            # display:none textarea: internal plumbing, not data.
            return
        self._textarea = {
            "kind": "textarea",
            "name": name,
            "label": self._pending_label_value(),
            "value": "",
            "options": None,
            "checked": False,
            "required": "required" in attrs or self._pending_required,
            "placeholder": self._resolve(attrs.get("placeholder", "")),
            "maxlength": _int_or_none(attrs.get("maxlength")),
            "size": _int_or_none(attrs.get("size")),
            "rows": _int_or_none(attrs.get("rows")),
            "disabled": "disabled" in attrs,
            "style": style,
            "group": None,
            "_buf": "",
        }
        self._pending_required = False

    def _textarea_close(self):
        t = self._textarea
        self._textarea = None
        if t is None:
            return
        body = t.pop("_buf")
        t["value"] = self._resolve(body)
        self._inputs.append(t)

    # -- form ──────────────────────────────────────────────────────────────

    def _close_form(self):
        form = self._form
        self._form = None
        if form is None:
            return
        # An in-progress select is still open; close it first.
        if self._current_select is not None:
            self._select_close()
        # An in-progress textarea is still open; close it too.
        if self._textarea is not None:
            self._textarea_close()
        form["inputs"] = self._finalise_inputs(self._inputs)
        self.forms.append(form)
        self._inputs = []

    def _finalise_inputs(self, inputs):
        """Group radio inputs into one group per name; keep the rest as-is."""
        grouped = []
        groups = {}
        for inp in inputs:
            if inp["kind"] != "radio":
                grouped.append(inp)
                continue
            key = inp["group"]
            if key not in groups:
                groups[key] = {
                    "kind": "radio-group",
                    "name": key,
                    "label": inp["label"] or inp.get("legend_text") or "",
                    "value": "",
                    "options": [],
                    "checked": False,
                    "required": inp["required"],
                    "placeholder": "",
                    "maxlength": None,
                    "size": None,
                    "rows": None,
                    "disabled": inp["disabled"],
                    "style": "",
                    "group": key,
                }
                grouped.append(groups[key])
            groups[key]["options"].append({
                "value": inp["value"],
                "label": inp["option_label"] or inp["value"],
                "checked": inp["checked"],
            })
            if inp["required"]:
                groups[key]["required"] = True
        for inp in grouped:
            if inp["kind"] != "radio-group":
                continue
            checked = [o for o in inp["options"] if o["checked"]]
            if checked:
                inp["value"] = checked[0]["value"]
                inp["checked"] = True
            elif inp["options"]:
                inp["value"] = inp["options"][0]["value"]
        return grouped

    def get_forms(self):
        if self._form is not None:
            self._close_form()
        return self.forms


def _selected_value(options):
    for o in options:
        if o.get("checked"):
            return o["value"]
    return options[0]["value"] if options else ""


def parse_html(text, values=None, automatic_inputs=None):
    """Parse HTML text into {"forms": [...], "unresolved": [...]}."""
    parser = _FormParser(
        values=values, automatic_inputs=automatic_inputs)
    parser.feed(text)
    parser.close()
    forms = parser.get_forms()
    return {"forms": forms, "unresolved": parser.unresolved}


def parse_file(path, values=None, automatic_inputs=None):
    """Parse a Winlink Express HTML file.

    Returns {"forms": [...], "unresolved": [...]}.
    """
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    return parse_html(
        text, values=values, automatic_inputs=automatic_inputs)
