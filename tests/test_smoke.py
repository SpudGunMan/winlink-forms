"""Smoke tests: the plugin builds, loads forms, opens a tab, sends,
and the per-field controls record values."""

import os
import sys
import unittest
import tempfile
import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

try:
    import ragtime_plugin
except ImportError:
    sys.path.insert(0, os.path.expanduser("~/Documents/GitHub/ragtime/plugins/python"))
    import ragtime_plugin

from ragtime_plugin import FakeRagtime  # noqa: E402
from ragtime_forms import APP, NAME, RECEIVED_TAB, TAB, make_plugin  # noqa: E402


def started(**kwargs):
    plugin = make_plugin()
    fake = FakeRagtime(**kwargs)
    fake.attach(plugin)
    fake.pump()
    return fake, plugin


class SmokeTest(unittest.TestCase):
    def test_plugin_builds(self):
        plugin = make_plugin()
        self.assertEqual(plugin.name, NAME)
        self.assertEqual(plugin.app, APP)
        self.assertEqual(plugin.received, [])

    def test_forms_load(self):
        fake, plugin = started()
        self.assertTrue(plugin.forms, "expected forms to load from forms/")
        keys = [s["key"] for s in plugin.forms]
        self.assertEqual(len(keys), len(set(keys)), "form keys must be unique")

    def test_html_pair_without_template_is_discovered(self):
        fake, plugin = started()
        self.assertTrue(any(
            "sitrep_island_county_wa_initial.html" in spec["file"].lower()
            for spec in plugin.forms
        ))

    def test_pota_multi_form_html_is_one_template_with_variants(self):
        fake, plugin = started()
        matches = [s for s in plugin.forms if "POTA-SOTA" in s["file"]]
        self.assertEqual(len(matches), 1)
        self.assertEqual(len(matches[0]["forms"]), 4)
        self.assertIn("Spot Yourself — POTAGW", matches[0]["variants"])

    def test_defaults_come_from_ragtime_station(self):
        from ragtime_forms.defaults import default_values
        plugin = make_plugin()
        plugin.call = "K7MHI"
        plugin.locator = "CN88RH"
        plugin.report_locator = "CN88"
        plugin.ragtime_station = {"callsign": "K7ABC", "report_locator": "CN87"}
        values = default_values(plugin, now=datetime.datetime(
            2026, 1, 2, 3, 4, 5, tzinfo=datetime.timezone.utc))
        self.assertEqual(values["Callsign"], "K7ABC")
        self.assertEqual(values["Position"], "CN87")
        self.assertEqual(values["DateTime"], "2026-01-02 03:04:05")
        self.assertEqual(values["DateTimeUTC"], "2026-01-02 03:04:05Z")

    def test_alias_config_covers_common_field_names(self):
        from ragtime_forms import aliases
        config = aliases.load()
        self.assertEqual(aliases.validate(config), [])
        automatic = aliases.automatic_names()
        self.assertIn("UDTGfld", automatic)
        self.assertIn("GridSquare", automatic)
        values = aliases.expand({"Callsign": "K7ABC", "DateTime": "NOW"})
        self.assertEqual(values["MsgSender"], "K7ABC")
        self.assertEqual(values["ActivityDateTime1"], "NOW")

    def test_dynamic_defaults_are_visible_and_editable(self):
        fake, plugin = started()
        spec = next(
            s for s in plugin.forms
            if any(i["name"] == "DateTime"
                   for i in s["form"].get("inputs", [])))
        fake.control(TAB, "pick", spec["key"])
        fake.pump()
        control = next(c for c in fake.tabs[TAB]["side"]
                       if c.get("id") == "f_DateTime")
        self.assertNotIn("enabled", control)
        labels = [c.get("label", "") for c in fake.tabs[TAB]["side"]]
        self.assertTrue(any("Auto-filled:" in label for label in labels), labels)

    def test_javascript_dtg_alias_is_prefilled(self):
        fake, plugin = started()
        spec = next(s for s in plugin.forms
                    if "sitrep_island_county_wa_initial.html"
                    in s["file"].lower())
        inp = next(i for i in spec["form"]["inputs"]
                   if i["name"] == "UDTGfld")
        self.assertTrue(inp["value"].endswith("Z"))
        fake.control(TAB, "pick", spec["key"])
        fake.pump()
        for page in range(8):
            controls = fake.tabs[TAB]["side"]
            control = next((c for c in controls
                            if c.get("id") == "f_UDTGfld"), None)
            if control:
                break
            fake.control(TAB, "page_next", None, "")
            fake.pump()
        self.assertIsNotNone(control)
        self.assertTrue(control["value"].endswith("Z"))
        labels = [c.get("label", "") for c in controls]
        self.assertTrue(any("Auto-filled: DATE/TIME" in label
                            for label in labels), labels)

    def test_paper_only_form_is_presented_as_document(self):
        fake, plugin = started()
        spec = next(s for s in plugin.forms if "Windshield Damage" in s["file"])
        fake.control(TAB, "pick", spec["key"])
        fake.pump()
        toolbar_ids = [c.get("id") for c in fake.tabs[TAB]["toolbar"]]
        self.assertIn("edit_paper", toolbar_ids)
        self.assertNotIn("send", toolbar_ids)
        self.assertNotIn("send_broadcast", toolbar_ids)

    def test_offline_diagnostics_detect_script_and_remote_asset(self):
        from ragtime_forms import _offline_diagnostics
        with tempfile.NamedTemporaryFile(mode="w", suffix=".html", delete=False) as handle:
            handle.write("<script>run()</script><img src='https://example.invalid/a.png'>")
            path = handle.name
        try:
            warnings = _offline_diagnostics(path)
        finally:
            os.unlink(path)
        self.assertTrue(any("JavaScript" in warning for warning in warnings), warnings)
        self.assertTrue(any("remote asset" in warning for warning in warnings), warnings)

    def test_tab_opens_on_ready(self):
        fake, plugin = started()
        self.assertIn(TAB, plugin.open_tabs)
        self.assertIn(TAB, fake.tabs)

    def test_pick_then_send(self):
        fake, plugin = started()
        fake.raise_window()
        fake.pump()
        if plugin.forms:
            spec = next(s for s in plugin.forms if s["form"].get("inputs"))
            fake.control(TAB, "pick", spec["key"])
            fake.pump()
            for inp in spec["form"]["inputs"]:
                if inp.get("required"):
                    plugin.values[inp["name"]] = "X"
            fake.control(TAB, "send", None, "")
            fake.pump()
            self.assertIsNotNone(plugin.last_result)

    def test_send_delivers_with_session(self):
        fake, plugin = started()
        fake.raise_window()
        fake.pump()
        fake.start_session("W3ABC")
        fake.pump()
        spec = next(s for s in plugin.forms if s["form"].get("inputs"))
        fake.control(TAB, "pick", spec["key"])
        fake.pump()
        for inp in spec["form"]["inputs"]:
            if inp.get("required"):
                plugin.values[inp["name"]] = "X"
        fake.control(TAB, "send", None, "")
        fake.pump()
        result = plugin.last_result
        self.assertIsNotNone(result)
        self.assertTrue(result["ok"])
        self.assertEqual(result["outgoing"].state, "delivered")


class FieldControlTest(unittest.TestCase):
    """Per-field controls: entries, checkboxes, choices, overflow, pick-reset."""

    def _start(self):
        fake, plugin = started()
        fake.raise_window()
        fake.pump()
        return fake, plugin

    def _spec(self, plugin, key):
        for s in plugin.forms:
            if s["key"] == key:
                return s
        self.fail("no form %s" % key)

    def test_entry_done_records_value(self):
        fake, plugin = self._start()
        spec = next(s for s in plugin.forms
                    if any(i["name"] == "Alpha"
                           for i in s["form"].get("inputs", [])))
        fake.control(TAB, "pick", spec["key"])
        fake.pump()
        fake.control(TAB, "f_Alpha", "ABC", "done")
        fake.pump()
        self.assertEqual(plugin.values.get("Alpha"), "ABC")
        layout = fake.tabs[TAB]
        entry = next((c for c in layout["side"] if c.get("id") == "f_Alpha"), None)
        self.assertIsNotNone(entry)
        self.assertEqual(entry.get("value"), "ABC")
        self.assertTrue(entry.get("live"), "text fields must capture changes without requiring Enter")

    def test_entry_change_records_live_value(self):
        fake, plugin = self._start()
        spec = next(s for s in plugin.forms
                    if any(i["name"] == "Alpha"
                           for i in s["form"].get("inputs", [])))
        fake.control(TAB, "pick", spec["key"])
        fake.pump()
        fake.control(TAB, "f_Alpha", "LIVE", "change")
        fake.pump()
        self.assertEqual(plugin.values.get("Alpha"), "LIVE")

    def test_choice_pick_records_option_value(self):
        fake, plugin = self._start()
        spec = next(s for s in plugin.forms if "POTA-SOTA" in s["file"])
        fake.control(TAB, "pick", spec["key"])
        fake.pump()
        vsp = spec["variants"].index("View Spots — POTAGW")
        fake.control(TAB, "variant", str(vsp))
        fake.pump()
        fake.control(TAB, "f_cmd", "SEARCH")
        fake.pump()
        self.assertEqual(plugin.values.get("cmd"), "SEARCH")

    def test_checkbox_toggle_records_bool(self):
        fake, plugin = self._start()
        spec = next(s for s in plugin.forms if s["form"].get("inputs"))
        # inject a synthetic checkbox input into the parsed form
        spec["form"]["inputs"].append({
            "kind": "checkbox", "name": "TestCheck", "label": "Test checkbox",
            "value": "1", "checked": False, "options": [],
        })
        fake.control(TAB, "pick", spec["key"])
        fake.pump()
        fake.control(TAB, "f_TestCheck", True)
        fake.pump()
        self.assertEqual(plugin.values.get("TestCheck"), True)
        fake.control(TAB, "f_TestCheck", False)
        fake.pump()
        self.assertEqual(plugin.values.get("TestCheck"), False)

    def test_overflow_note_for_sitrep(self):
        fake, plugin = self._start()
        spec = next(s for s in plugin.forms if "SitRep_King" in s["file"])
        fake.control(TAB, "pick", spec["key"])
        fake.pump()
        layout = fake.tabs[TAB]
        side = layout["side"]
        self.assertLessEqual(len(side), 64, "side section over the 64-control budget")
        side_labels = [c.get("label", "") for c in side]
        self.assertTrue(any("Page " in lbl for lbl in side_labels),
                        "expected paged controls, got %r" % (side_labels,))

    def test_choice_has_question_label(self):
        fake, plugin = self._start()
        spec = next(s for s in plugin.forms if "SitRep_King" in s["file"])
        fake.control(TAB, "pick", spec["key"])
        fake.pump()
        side = fake.tabs[TAB]["side"]
        labels = [c.get("label", "") for c in side if c.get("kind") == "label"]
        self.assertTrue(any("Emergency Proclamation" in label for label in labels), labels)

    def test_required_label_class_is_parsed(self):
        from ragtime_forms.forms import parse_html
        parsed = parse_html(
            '<form><label class="required-field">Park ID</label>'
            '<input name="Park"></form>')
        self.assertTrue(parsed["forms"][0]["inputs"][0]["required"])

    def test_pick_resets_values(self):
        fake, plugin = self._start()
        spec = next(s for s in plugin.forms
                    if any(i["name"] == "Alpha"
                           for i in s["form"].get("inputs", [])))
        fake.control(TAB, "pick", spec["key"])
        fake.pump()
        fake.control(TAB, "f_Alpha", "ABC", "done")
        fake.pump()
        self.assertEqual(plugin.values.get("Alpha"), "ABC")
        other = next(s for s in plugin.forms if s["key"] != spec["key"])
        fake.control(TAB, "pick", other["key"])
        fake.pump()
        self.assertNotEqual(plugin.values.get("Alpha"), "ABC",
                            "picking a form must reset typed values")

    def test_clear_resets_operator_values_after_send_controls(self):
        fake, plugin = self._start()
        spec = next(s for s in plugin.forms
                    if any(i["name"] == "Alpha"
                           for i in s["form"].get("inputs", [])))
        fake.control(TAB, "pick", spec["key"])
        fake.pump()
        fake.control(TAB, "f_Alpha", "ABC", "done")
        fake.pump()
        fake.control(TAB, "clear", None, "")
        fake.pump()
        self.assertEqual(plugin.values, {})
        toolbar_ids = [item.get("id") for item in fake.tabs[TAB]["toolbar"]]
        self.assertLess(toolbar_ids.index("page_prev"), toolbar_ids.index("send"))
        self.assertLess(toolbar_ids.index("page_next"), toolbar_ids.index("send"))
        self.assertEqual(toolbar_ids[toolbar_ids.index("send") + 1], "clear")


class BroadcastTest(unittest.TestCase):
    """The broadcast (D2G) send path."""

    def _start(self):
        fake, plugin = started()
        fake.raise_window()
        fake.pump()
        return fake, plugin

    def test_broadcast_send_transmits(self):
        fake, plugin = self._start()
        from ragtime_forms import sender as _sender
        form = {"id": "synthetic", "inputs": [
            {"kind": "text", "name": "Alpha", "label": "Alpha",
             "value": "X", "options": [], "required": False}
        ]}
        result = _sender.send_form(
            plugin, form, {"Alpha": "X"},
            {"to": "", "subject": "Report", "msg": "X"},
            path="broadcast")
        self.assertTrue(result["ok"], "broadcast send failed: %s" % result.get("error"))
        self.assertEqual(result["outgoing"].state, "transmitted")

    def test_unresolved_to_line_sends_without_recipient(self):
        # A To: line that still holds an unresolved reference (e.g. the
        # pota-sota template's `<var To>` with no value) is not a callsign:
        # sending it would be rejected (bad_to), so it must be dropped.
        from ragtime_forms import sender as _sender
        fake, plugin = self._start()
        form = {"id": "synthetic",
                "inputs": [{"kind": "text", "name": "Alpha", "label": "Alpha",
                            "value": "X", "options": []}]}
        template = {"form": "synthetic", "to": "<var To>",
                    "subject": "SPOT <var Alpha>", "msg": "msg"}
        values = {"Alpha": "X", "Callsign": "AG7EW"}
        result = _sender.send_form(plugin, form, values, template, path="broadcast")
        self.assertTrue(result["ok"], "broadcast send failed: %s" % result.get("error"))
        self.assertIsNone(result["outgoing"].to,
                          "an unresolved To: line must not be sent as a callsign")

    def test_resolved_to_line_is_sent(self):
        # A To: line that names a real callsign is kept.
        from ragtime_forms import sender as _sender
        fake, plugin = self._start()
        form = {"id": "synthetic",
                "inputs": [{"kind": "text", "name": "Alpha", "label": "Alpha",
                            "value": "X", "options": []}]}
        template = {"form": "synthetic", "to": "K7ABC",
                    "subject": "SPOT <var Alpha>", "msg": "msg"}
        values = {"Alpha": "X", "Callsign": "AG7EW"}
        result = _sender.send_form(plugin, form, values, template, path="broadcast")
        self.assertTrue(result["ok"], "broadcast send failed: %s" % result.get("error"))
        self.assertEqual(result["outgoing"].to, "K7ABC")

    def test_required_fields_block_send(self):
        from ragtime_forms import sender as _sender
        fake, plugin = self._start()
        form = {"id": "synthetic", "inputs": [
            {"kind": "text", "name": "Alpha", "label": "Location",
             "value": "", "options": [], "required": True}
        ]}
        template = {"form": "synthetic", "to": "", "subject": "Report",
                    "msg": "Location: <var Alpha>"}
        result = _sender.send_form(
            plugin, form, {"Alpha": ""}, template, path="session")
        self.assertFalse(result["ok"])
        self.assertIn("Location", result["error"])

    def test_send_failure_is_visible_in_status_and_dialog(self):
        fake, plugin = self._start()
        form = {"id": "synthetic", "inputs": [
            {"kind": "text", "name": "Alpha", "label": "Location",
             "value": "", "options": [], "required": True}
        ]}
        spec = plugin.forms[0]
        spec["form"] = form
        spec["forms"] = [form]
        spec["template"] = {
            "form": "synthetic", "to": "", "subject": "Report",
            "msg": "Location: <var Alpha>",
        }
        fake.control(TAB, "pick", spec["key"])
        fake.pump()
        fake.control(TAB, "send", None, "")
        fake.pump()
        self.assertIn("SEND BLOCKED", fake.tabs[TAB]["status"])
        self.assertTrue(fake.asks)
        self.assertIn("Location", fake.asks[-1].text)

    def test_diagnostics_show_setup_and_delivery_sections(self):
        fake, plugin = self._start()
        fake.control(TAB, "diagnostics", None, "")
        fake.pump()
        self.assertTrue(fake.asks)
        text = fake.asks[-1].text
        self.assertIn("PLUGIN SETUP", text)
        self.assertIn("COMPACT SESSION", text)
        self.assertIn("CURRENT TEMPLATE", text)

    def test_session_send_drops_to_line(self):
        # Session sends go to the ragchew partner: a To: line must never
        # be attached, even if the template has one.
        fake, plugin = self._start()
        fake.start_session("W3ABC")
        fake.pump()
        spec = next(s for s in plugin.forms
                    if "<var To>" in s["template"].get("to", ""))
        self.assertIn("<var To>", spec["template"].get("to", ""))
        fake.control(TAB, "pick", spec["key"])
        fake.pump()
        for inp in spec["form"]["inputs"]:
            if inp.get("required"):
                plugin.values[inp["name"]] = "X"
        fake.control(TAB, "send", None, "")
        fake.pump()
        result = plugin.last_result
        self.assertIsNotNone(result)
        self.assertTrue(result["ok"], "session send failed: %s" % result.get("error"))
        self.assertIsNone(result["outgoing"].to,
                          "session sends must not carry a To: line")

 
class WinlinkCompatibilityTest(unittest.TestCase):
    """Compatibility with the RMS Express XML 1.0 envelope."""

    def test_real_xml_decodes_parameters_and_variables(self):
        from ragtime_forms.receiver import decode_xml_detail
        data = b"""<?xml version="1.0"?>
<RMS_Express_Form>
  <form_parameters>
    <xml_file_version>1.0</xml_file_version>
    <senders_callsign>K7MHI</senders_callsign>
    <grid_square>CN88RH</grid_square>
    <display_form>Incident Action Plan Viewer.html</display_form>
  </form_parameters>
  <variables>
    <msgsender>K7MHI</msgsender>
    <msgsubject>IAP-demo-[Initial]</msgsubject>
    <detail_1>demo</detail_1>
  </variables>
</RMS_Express_Form>"""
        form_id, parameters, variables = decode_xml_detail(data)
        self.assertEqual(form_id, "Incident Action Plan Viewer.html")
        self.assertEqual(parameters["grid_square"], "CN88RH")
        self.assertEqual(variables["detail_1"], "demo")

    def test_build_xml_uses_real_envelope_shape(self):
        from ragtime_forms.sender import build_xml
        template = {
            "subject": "IAP-demo-[Initial]",
            "msg": "Incident Action Plan",
            "reply_template": "GenerateReply.txt",
        }
        data = build_xml(
            "Incident Action Plan Viewer.html",
            [("name", "demo"), ("detail_1", "demo")],
            template,
            {"Callsign": "K7MHI", "Position": "CN88RH"},
        )
        text = data.decode("utf-8")
        self.assertIn("<RMS_Express_Form>", text)
        self.assertIn("<form_parameters>", text)
        self.assertIn("<xml_file_version>1.0</xml_file_version>", text)
        self.assertIn("<display_form>Incident Action Plan Viewer.html</display_form>", text)
        self.assertIn("<variables>", text)
        self.assertIn("<detail_1>demo</detail_1>", text)
        self.assertIn("<msgsubject>IAP-demo-[Initial]</msgsubject>", text)

    def test_compressed_payload_round_trips(self):
        from ragtime_forms.wire import MAGIC, decode, encode
        raw = b"<RMS_Express_Form>" + (b"<field>Repeated value</field>" * 100) + b"</RMS_Express_Form>"
        payload, compressed = encode(raw)
        self.assertTrue(compressed)
        self.assertTrue(payload.startswith(MAGIC))
        self.assertLess(len(payload), len(raw))
        decoded, was_compressed = decode(payload)
        self.assertTrue(was_compressed)
        self.assertEqual(decoded, raw)

    def test_small_payload_stays_raw(self):
        from ragtime_forms.wire import decode, encode
        raw = b"abc"
        payload, compressed = encode(raw)
        self.assertFalse(compressed)
        self.assertEqual(payload, raw)
        self.assertEqual(decode(payload), (raw, False))

    def test_compressed_xml_decodes_as_winlink_form(self):
        from ragtime_forms.receiver import decode_xml_detail
        from ragtime_forms.wire import encode
        raw = b"""<RMS_Express_Form><form_parameters>
<display_form>Viewer.html</display_form></form_parameters>
<variables><detail_1>Repeated repeated repeated</detail_1></variables>
</RMS_Express_Form>"""
        payload, _compressed = encode(raw)
        form_id, _parameters, variables = decode_xml_detail(payload)
        self.assertEqual(form_id, "Viewer.html")
        self.assertEqual(variables["detail_1"], "Repeated repeated repeated")

    def test_compact_wire_round_trip(self):
        from ragtime_forms.wire import decode_compact, encode_compact
        payload = encode_compact(
            "template-hash", "schema-hash", 2,
            ["demo", "NO"], {"Callsign": "K7MHI"}, "1" * 32)
        record = decode_compact(payload)
        self.assertEqual(record["template_hash"], "template-hash")
        self.assertEqual(record["values"], ["demo", "NO"])
        self.assertEqual(record["metadata"]["Callsign"], "K7MHI")

    def test_compact_wire_rejects_nested_values(self):
        from ragtime_forms.wire import decode_compact, encode_compact
        payload = encode_compact(
            "template-hash", "schema-hash", 0,
            [{"invalid": True}], {}, "2" * 32)
        with self.assertRaises(ValueError):
            decode_compact(payload)

    def test_compact_request_id_survives_corrupt_body(self):
        from ragtime_forms.wire import (
            compact_request_id, decode_compact, encode_compact)
        request_id = "3" * 32
        payload = encode_compact(
            "template-hash", "schema-hash", 0, ["demo"], {},
            request_id)
        damaged = payload[:-8]
        self.assertEqual(compact_request_id(damaged), request_id)
        with self.assertRaises(ValueError):
            decode_compact(damaged)

    def test_compact_metadata_cannot_override_schema_values(self):
        from ragtime_forms.receiver import _decode_compact_entry

        class Probe:
            forms = [{
                "template": {"subject": "<var Callsign>", "msg": ""},
                "display_files": [],
                "forms": [{
                    "id": "Viewer",
                    "manifest": {
                        "template_hash": "t",
                        "schema_hash": "s",
                        "schema": ["Callsign"],
                        "variant": 0,
                        "display_form": "Viewer",
                    },
                }],
            }]

        decoded = _decode_compact_entry(Probe(), {
            "template_hash": "t", "schema_hash": "s", "variant": 0,
            "values": ["FIELD-CALL"], "metadata": {"Callsign": "META-CALL"},
        })
        self.assertEqual(decoded["variables"]["callsign"], "FIELD-CALL")

    def test_capability_record_is_not_form_xml(self):
        from ragtime_forms.wire import decode_control, encode_control
        record = decode_control(encode_control(
            "capability_ack", version=1, compact=True))
        self.assertEqual(record["kind"], "capability_ack")
        self.assertTrue(record["compact"])

    def test_loader_uses_only_input_form(self):
        fake, plugin = started()
        fake.raise_window()
        fake.pump()
        spec = next((s for s in plugin.forms
                     if s["template_file"].endswith("Incident Action Plan.txt")), None)
        self.assertIsNotNone(spec)
        self.assertEqual(spec["display_form"], "Incident Action Plan Viewer.html")
        names = [i["name"] for i in spec["form"]["inputs"]]
        self.assertNotIn("MsgSender", names)

    def test_viewer_placeholder_rendering(self):
        from ragtime_forms.receiver import render_display_html
        import tempfile
        html = "<h1>{var Name}</h1><p>{var Detail_1}</p><script>bad()</script>"
        with tempfile.NamedTemporaryFile(mode="w", suffix=".html", delete=False) as handle:
            handle.write(html)
            path = handle.name
        try:
            text = render_display_html(path, {"name": "demo", "detail_1": "Road closed"})
        finally:
            os.unlink(path)
        self.assertIn("demo", text)
        self.assertIn("Road closed", text)
        self.assertNotIn("bad()", text)

    def test_populated_browser_document_replaces_viewer_variables(self):
        from ragtime_forms.receiver import populated_display_html
        import tempfile
        html = """<html><head><style>body { color: red; }</style></head>
<body><input value="{var Name}"><p>{var Detail_1}</p>
<script>bad()</script></body></html>"""
        with tempfile.NamedTemporaryFile(mode="w", suffix=".html", delete=False) as handle:
            handle.write(html)
            path = handle.name
        try:
            document = populated_display_html(path, {"name": 'A&B"', "detail_1": "Road"})
        finally:
            os.unlink(path)
        self.assertIn("A&amp;B&quot;", document)
        self.assertIn("Road", document)
        self.assertNotIn("bad()", document)
        self.assertIn("<base href=", document)

    def test_paper_document_is_editable_and_restores_draft(self):
        from ragtime_forms.receiver import editable_document_html
        with tempfile.NamedTemporaryFile(mode="w", suffix=".html", delete=False) as handle:
            handle.write("<html><head></head><body><table><tr><td>Field</td>"
                         "<td>&nbsp;</td></tr></table></body></html>")
            path = handle.name
        try:
            document = editable_document_html(path)
        finally:
            os.unlink(path)
        self.assertIn('contenteditable="true"', document)
        self.assertIn("localStorage.getItem(location.href)", document)
        self.assertIn("Save copy", document)


class CompactSessionTest(unittest.TestCase):
    def _pair(self):
        from ragtime_plugin import FakeRagtime, pair, start_session
        first = make_plugin()
        second = make_plugin()
        a = FakeRagtime(call="AG7EW")
        b = FakeRagtime(call="K7MHI")
        a.attach(first)
        b.attach(second)
        pair(a, b)
        a.pump()
        b.pump()
        start_session(a, b, has_app=True)
        a.pump()
        b.pump()
        self.assertTrue(first.peer_compact)
        self.assertTrue(second.peer_compact)
        return a, b, first, second

    def _pota_values(self, plugin):
        spec = next(s for s in plugin.forms if "POTA-SOTA" in s["file"])
        form = spec["form"]
        values = {"Alpha": "AG7EW", "Bravo": "US-0001",
                  "Charlie": "14310", "Delta": "SSB", "Echo": "CQ"}
        for inp in form["inputs"]:
            values.setdefault(inp["name"], inp.get("value", ""))
        values.update({"Callsign": plugin.call, "MsgSender": plugin.call})
        return spec, values

    def test_matching_session_sends_compact_values(self):
        from ragtime_forms import sender
        a, b, first, second = self._pair()
        spec, values = self._pota_values(first)
        result = sender.send_form(
            first, spec["form"], values, spec["template"],
            path="session", compact=True)
        a.pump()
        b.pump()
        self.assertTrue(result["ok"], result.get("error"))
        self.assertTrue(result["compact"])
        self.assertLess(result["bytes"], result["raw_bytes"])
        self.assertTrue(any(
            entry.get("parameters", {}).get("compact") == "True"
            for entry in second.received))

    def test_template_mismatch_requests_full_xml(self):
        from ragtime_forms import sender
        a, b, first, second = self._pair()
        spec, values = self._pota_values(first)
        receiver_spec = next(s for s in second.forms if "POTA-SOTA" in s["file"])
        receiver_spec["form"]["manifest"]["template_hash"] = "different"
        result = sender.send_form(
            first, spec["form"], values, spec["template"],
            path="session", compact=True)
        a.pump()
        b.pump()
        self.assertTrue(result["compact"])
        received = second.received[-1]
        self.assertEqual(received.get("parameters", {}).get("compact"), None)
        self.assertTrue(received["form_id"])
        self.assertTrue(received["fields"])


class ReceiverTest(unittest.TestCase):
    """The receive path: a heard form lands in the tab's bottom row."""

    def _start(self):
        fake, plugin = started()
        fake.raise_window()
        fake.pump()
        return fake, plugin

    def test_received_form_shown_in_bottom_row(self):
        fake, plugin = self._start()
        before = len(plugin.received)
        fake.hear(b"<RMS_Express_Form name='f4'><field name='Alpha' value='X'/></RMS_Express_Form>",
                  "K7ABC", to="AG7EW")
        fake.pump()
        self.assertEqual(len(plugin.received), before + 1)
        entry = plugin.received[-1]
        self.assertEqual(entry["form_id"], "f4")
        self.assertIn(("Alpha", "X"), entry["fields"])
        layout = fake.tabs[TAB]
        bottom_labels = [c.get("label", "") for c in layout["bottom"]]
        self.assertTrue(any("Received forms" in lbl for lbl in bottom_labels),
                        "expected a 'Received forms:' label, got %r" % (bottom_labels,))
        self.assertTrue(any("f4" in lbl and "K7ABC" in lbl for lbl in bottom_labels),
                        "expected the f4 entry from K7ABC, got %r" % (bottom_labels,))
        self.assertTrue(any("f4" in text and "K7ABC" in text for tab, text, call in fake.notes),
                        "expected a one-line chat note, got %r" % (fake.notes,))

    def test_non_envelope_message_is_ignored(self):
        fake, plugin = self._start()
        before = len(plugin.received)
        fake.hear(b"just some text", "K7ABC", to="AG7EW")
        fake.pump()
        self.assertEqual(len(plugin.received), before)

    def test_duplicate_received_form_is_ignored(self):
        fake, plugin = self._start()
        data = b"<RMS_Express_Form name='one'><field name='Value' value='A'/></RMS_Express_Form>"
        fake.hear(data, "K7ABC", to="AG7EW")
        fake.pump()
        fake.hear(data, "K7ABC", to="AG7EW")
        fake.pump()
        matching = [entry for entry in plugin.received
                    if entry.get("form_id") == "one"]
        self.assertEqual(len(matching), 1)

    def test_received_form_opens_view_tab(self):
        fake, plugin = self._start()
        fake.hear(b"<RMS_Express_Form name='f4'><field name='Alpha' value='X'/></RMS_Express_Form>",
                  "K7ABC", to="AG7EW")
        fake.pump()
        self.assertIn(RECEIVED_TAB, fake.tabs)
        layout = fake.tabs[RECEIVED_TAB]
        labels = [c.get("label", "") for c in layout["bottom"]]
        self.assertTrue(any("Alpha: X" in label for label in labels), labels)
        self.assertTrue(any("Received local:" in label for label in labels), labels)
        self.assertTrue(any("Received UTC:" in label for label in labels), labels)

    def test_received_timestamp_formats_local_and_utc(self):
        from ragtime_forms import _received_time
        local, utc = _received_time({"received_at": 0})
        self.assertRegex(local, r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} ")
        self.assertEqual(utc, "1970-01-01 00:00:00 UTC")

    def test_received_form_list_can_be_selected(self):
        fake, plugin = self._start()
        fake.hear(b"<RMS_Express_Form name='one'><field name='Value' value='A'/></RMS_Express_Form>",
                  "K7ABC", to="AG7EW")
        fake.pump()
        fake.hear(b"<RMS_Express_Form name='two'><field name='Value' value='B'/></RMS_Express_Form>",
                  "K7DEF", to="AG7EW")
        fake.pump()
        fake.control(RECEIVED_TAB, "received_pick", "0", "pick")
        fake.pump()
        layout = fake.tabs[RECEIVED_TAB]
        labels = [c.get("label", "") for c in layout["bottom"]]
        self.assertTrue(any("Value: A" in label for label in labels), labels)


class StorageTest(unittest.TestCase):
    def test_atomic_state_round_trip(self):
        from ragtime_forms import storage
        with tempfile.TemporaryDirectory() as directory:
            state = storage.load(directory)
            state["current_file"] = "forms/example.html"
            state["drafts"]["draft"] = {"Incident": "Road closure"}
            ok, detail = storage.save(directory, state)
            self.assertTrue(ok, detail)
            loaded = storage.load(directory)
            self.assertEqual(loaded["drafts"]["draft"]["Incident"], "Road closure")

    def test_corrupt_state_reports_error_without_crashing(self):
        from ragtime_forms import storage
        with tempfile.TemporaryDirectory() as directory:
            with open(os.path.join(directory, storage.STATE_FILE), "w",
                      encoding="utf-8") as handle:
                handle.write("{")
            state = storage.load(directory)
            self.assertIn("load_error", state)
            self.assertEqual(state["drafts"], {})


class PrintTest(unittest.TestCase):
    """The print path: the button prints the filled form (captured text)."""

    def _start(self):
        fake, plugin = started()
        fake.raise_window()
        fake.pump()
        return fake, plugin

    def test_print_button_captures_form_text(self):
        from ragtime_forms import printing as _printing
        captured = []

        def fake_print_text(text, title="Winlink Form", directory=None):
            captured.append(text)
            return True, "captured"

        fake, plugin = self._start()
        spec = next(s for s in plugin.forms
                    if any(i["name"] == "Alpha"
                           for i in s["form"].get("inputs", [])))
        fake.control(TAB, "pick", spec["key"])
        fake.pump()
        fake.control(TAB, "f_Alpha", "XYZ", "done")
        fake.pump()

        original = _printing.print_text
        _printing.print_text = fake_print_text
        try:
            fake.control(TAB, "print", None, "")
            fake.pump()
        finally:
            _printing.print_text = original

        self.assertEqual(len(captured), 1, "expected exactly one print call")
        text = captured[0]
        self.assertIn(spec["form"].get("id", ""), text)
        self.assertIn("XYZ", text)

    def test_print_document_has_native_dialog_trigger(self):
        from ragtime_forms import printing as _printing
        document = _printing._document_for_text("Report value")
        self.assertIn("window.print()", document)
        self.assertIn("@page", document)
        self.assertIn("Report value", document)


if __name__ == "__main__":
    unittest.main()
