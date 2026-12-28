"""Print forms through the operating system's browser print dialog.

No printer command or PDF package is required. A self-contained, print-styled
HTML file is opened in the default browser. The browser owns the printer
selection, preview, page settings and "Save as PDF" destination.
"""

import html
import os
import tempfile
import webbrowser
from pathlib import Path


PRINT_STYLE = """
@page { size: auto; margin: 0.6in; }
html, body { background: white; color: black; }
body {
  box-sizing: border-box;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif;
  font-size: 11pt;
  line-height: 1.35;
  margin: 0;
}
main { max-width: 10in; margin: 0 auto; }
h1 { font-size: 18pt; margin: 0 0 12pt; }
h2 { font-size: 13pt; margin: 16pt 0 6pt; break-after: avoid; }
pre {
  font: inherit;
  margin: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
table { border-collapse: collapse; margin-top: 10pt; width: 100%; }
th, td { border: 1px solid #777; padding: 5pt 7pt; text-align: left; vertical-align: top; }
th { background: #eee; width: 30%; }
@media screen {
  body { padding: 18px; }
  main { border: 1px solid #ccc; padding: 24px; }
}
@media print {
  .screen-only { display: none; }
}
"""


def _insert_print_style(document):
    marker = "<!-- ragtime-print-style -->"
    if marker in document:
        return document
    style = marker + "<style>%s</style>" % PRINT_STYLE
    if "</head>" in document.lower():
        index = document.lower().find("</head>")
        return document[:index] + style + document[index:]
    return "<html><head>%s</head><body>%s</body></html>" % (style, document)


def _document_for_text(text, title="Winlink Form"):
    safe_title = html.escape(str(title))
    safe_text = html.escape(str(text or ""))
    marked_style = "<!-- ragtime-print-style --><style>%s</style>" % PRINT_STYLE
    return """<!doctype html>
<html><head><meta charset="utf-8"><title>%s</title>
%s</head><body><main>
<h1>%s</h1><pre>%s</pre>
</main><script>window.addEventListener("load", function () {
  window.setTimeout(function () { window.print(); }, 250);
});</script></body></html>""" % (
        safe_title, marked_style, safe_title, safe_text)


def _write_print_file(document, directory=None, name="winlink-form"):
    directory = directory or tempfile.gettempdir()
    os.makedirs(directory, exist_ok=True)
    safe_name = "".join(c if c.isalnum() or c in "._-" else "_" for c in str(name))
    path = Path(directory) / ("%s.html" % (safe_name or "winlink-form"))
    path.write_text(document, encoding="utf-8")
    return path.resolve()


def open_print_page(document, directory=None, name="winlink-form"):
    """Save `document` and open it in the native browser print flow."""
    try:
        path = _write_print_file(_insert_print_style(str(document)), directory, name)
        opened = webbrowser.open(path.as_uri())
        if opened:
            return True, "opened OS print dialog in browser; file: %s" % path
        return False, "browser did not open; printable HTML saved at %s" % path
    except Exception as error:
        return False, "could not create print page: %s" % error


def print_text(text, title="Winlink Form", directory=None):
    """Open a print-ready HTML rendering of plain text."""
    return open_print_page(_document_for_text(text, title), directory, title)


def print_html(document, directory=None, title="Winlink Form"):
    """Open an existing populated HTML viewer in the print flow."""
    styled = _insert_print_style(str(document))
    script = """<script>
window.addEventListener("load", function () {
  window.setTimeout(function () { window.print(); }, 250);
});</script>"""
    if "</body>" in styled.lower():
        index = styled.lower().rfind("</body>")
        styled = styled[:index] + script + styled[index:]
    else:
        styled += script
    return open_print_page(styled, directory, title)


def print_form(form_id, fields, subject="", directory=None):
    """Open a clean field summary in the OS print dialog."""
    from .receiver import render_form

    text = render_form(form_id, fields)
    if subject:
        text = subject + "\n" + text
    return print_text(text, subject or form_id or "Winlink Form", directory)
