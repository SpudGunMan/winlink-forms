# Winlink-Forms for Ragtime

[Ragtime](https://github.com/baitisj/ragtime) plugin for opening [Winlink Express HTML form packs](https://winlink.org/content/specialized_forms_download_process_instructions), filling forms,
sending compact Ragtime records, receiving/rendering reports, and printing
through the operating system.

The plugin supports common Winlink form packages without converting or
rewriting their original HTML files.

## Current Scope and compatibility notes

- The plugin does not execute arbitrary original form JavaScript in Ragtime.
- JavaScript-dependent forms are flagged under Diagnostics and may require
  browser-based handling not available here today.
- Compact messages are plugin-to-plugin records. Exported RMS XML remains the
  Winlink Express-compatible document format.
- The sample forms under `forms/` are examples, not special cases required by
  the plugin.

## Features

- Loads Winlink `.txt` templates and input/display HTML pairs from `forms/`
- Presents text, select, radio, checkbox, textarea, and hidden routing fields
- Supports Previous/Next paging and Clear to reset operator-entered values
- Preserves template subject/body text and Winlink RMS Express XML exports
- Shows received reports in a dedicated inbox tab
- Opens populated viewer HTML in a browser
- Prints through the browser/OS print dialog, including Save as PDF
- Treats zero-input legacy documents as editable paper worksheets
- Persists drafts, received reports, and outgoing state across restarts
- Validates required fields and shows send failures
- Negotiates compact session payloads when both sides have matching templates
  - Falls back to full RMS Express XML when templates do not match

## Install

In Ragtime:

1. Open **Settings > Plugins > Install plugin**.
2. Select this repository's `plugin.json`.
3. Reload or restart Ragtime.

The plugin manifest currently requests:

- Session messaging
- Broadcast messaging
- Menus and tabs
- Read-only desk state

The `desk: read` permission lets the plugin ask Ragtime for station details.
The plugin still operates without that optional information.

## Form folders

Place Winlink form packs below:

```text
forms/
  example/
    Example Initial.html
    Example Viewer.html
    Example.txt
```

Preferred template format:

```text
Form: Example Initial.html,Example Viewer.html
To: <var To>
Subject: Example report from <var MsgSender>
Msg:
Incident: <var Incident>
```

The first `Form:` filename is the input form. Additional filenames are display
forms. The plugin does not post to the original HTML form server.

If no `.txt` file is present, the loader can infer a pair using names containing:

- `initial` or `input` for the editable form
- `viewer` or `display` for the receiving form

### Multiple forms in one HTML file

Some packs, including the POTA/SOTA sample, contain several `<form>` elements
in one HTML document. The plugin loads the file once and presents its internal
forms as selectable variants.

### Paper-only documents

HTML containing no named editable controls is classified as a paper worksheet.
It gets **Edit Document** instead of Send/Broadcast:

- Opens a generated browser copy
- Preserves the original layout
- Makes worksheet areas editable
- Provides browser Print / Save as PDF and Save copy
- Never modifies the source HTML

## Ragtime auto-filled values

Auto-filled values are visibly shown as normal editable form fields. A label such
as this appears above the entry:

```text
Auto-filled: DATE/TIME — edit below
```

The operator may overwrite the value before sending. Once edited, the operator's
value wins for that draft. Automatic values currently available include:

- Callsign and message sender
- Reporting/station locator
- UTC date/time
- Local date/time
- Operator name, when exposed by Ragtime
- Ragtime version

The `DateTime`, `Date`, and `Time` keys use UTC. `DateTimeLocal` includes the
local timezone.

## `field_aliases.json`

Winlink forms use many names for the same concept. Field-name conventions are
kept in:

```text
ragtime_forms/field_aliases.json
```

Format:

```json
{
  "Callsign": ["Call", "Callsign", "MsgSender"],
  "DateTime": ["DateTime", "UDTGfld", "ActivityDateTime1"],
  "Position": ["Position", "Grid", "GridSquare", "Locator"],
  "automatic": [
    "Call",
    "Callsign",
    "MsgSender",
    "DateTime",
    "UDTGfld",
    "ActivityDateTime1",
    "Position",
    "Grid",
    "GridSquare",
    "Locator"
  ]
}
```

- The top-level key is the canonical Ragtime value.
- Its array contains HTML field names that should receive that value.
- `automatic` identifies fields that should be visibly marked as auto-filled.

Add a newly encountered convention here rather than adding form-specific logic
to Python. Example:

```json
"DateTime": [
  "DateTime",
  "UDTGfld",
  "ActivityDateTime1",
  "IncidentDateTime"
]
```

Also add `IncidentDateTime` to `automatic` if it should be prefilled and marked
editable. Configuration errors appear under the plugin's **Diagnostics** button.

## Sending and compact template matching

The plugin has two wire representations.

### Full RMS Express XML

The default/fallback representation contains:

- `<form_parameters>`
- `<variables>`
- Display form name
- Sender/grid metadata
- Filled subject and message body

This is exported with **Export XML** using a conventional filename:

```text
RMS_Express_Form_<display-name>.xml
```

Full XML is used for:

- Broadcast/D2G
- Legacy peers
- Unknown compact capability
- Template mismatch
- Duplicate-name schemas that cannot safely be indexed
- Recovery from compact payload corruption

### Compact session payload

When a Ragtime session peer acknowledges compact support, the plugin hashes:

- Input HTML
- Display HTML
- Template file
- Ordered field schema

If the hashes and variant index match, it sends indexed field values only. The
receiver recreates subject, message body, and viewer HTML from its installed
form pack.

If exact matching fails, the receiver requests the original full XML. Compact
values are never sent for an unverified or mismatched template.

The received tab identifies the representation as either:

- `compact local template`
- `full XML`

## Receiving

Receiving opens the **Received Winlink Forms** tab automatically. The tab shows:

- Sender
- Form name
- Local receive time and timezone
- UTC receive time
- Fields/viewer text
- Compact/full representation

Actions include Previous/Next, Print, and Open in Browser. A matching viewer HTML
file is populated locally; if unavailable, decoded fields remain readable.

Duplicate received records are ignored using a sender/payload fingerprint.

## Persistence

The plugin atomically stores state in Ragtime's data directory:

```text
winlink-forms-state.json
```

It preserves:

- Draft fields
- Selected form and variant
- Received records
- Outgoing delivery states

Up to 200 received and outgoing records are retained. Corrupt state files are
reported under Diagnostics and replaced with an empty safe state.

Paper worksheet edits are browser-local copies and can be downloaded from the
editor. Original form files are never modified.

## Printing and PDF

Print actions generate HTML and use the platform browser's native print flow.
The operating system/browser handles:

- Printer selection
- Preview
- Paper settings
- Margins
- Save as PDF

No Python PDF library or command-line printer utility is required.

## Validation and diagnostics

Before sending, the plugin checks:

- Required HTML fields
- Required labels such as `class="required-field"`
- Empty subjects
- Unresolved template variables
- Session/broadcast payload size

Send failures appear in a **Send blocked** dialog and the main tab status line.

The **Diagnostics** button contains:

- Plugin, Ragtime, station, locator, and permission setup
- Loaded-form and alias-config paths
- Current template/schema hashes and compact eligibility
- Current session partner and compact capability state
- Pending full-XML fallback count
- Recent outbound recipient, path, byte count, wire type, TX times, delivery
  state, loss, rejection reason, and compression savings
- Recent inbound sender, path, local/UTC time, form, and compact/full mode
- Template load failures
- Missing input/viewer files
- Unresolved insertion operators
- JavaScript-dependent form warnings
- Remote/offline asset warnings
- Alias configuration errors
- Saved-state load errors
- Recent send states

Detailed compatibility information is intentionally kept out of the normal
form workspace.

Important modules:

| File | Purpose |
| --- | --- |
| `ragtime_forms/forms.py` | Winlink HTML input parser |
| `ragtime_forms/templates.py` | `.txt` template parser/substitution |
| `ragtime_forms/defaults.py` | Ragtime station and UTC/local defaults |
| `ragtime_forms/field_aliases.json` | Configurable field-name conventions |
| `ragtime_forms/sender.py` | Validation, XML, compact sending |
| `ragtime_forms/receiver.py` | XML/compact receiving and viewers |
| `ragtime_forms/wire.py` | Compression and compact protocol |
| `ragtime_forms/storage.py` | Atomic persistent state |
| `ragtime_forms/printing.py` | Browser/OS print flow |


