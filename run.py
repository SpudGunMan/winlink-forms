#!/usr/bin/env python3
"""Run Ragtime Forms as a Ragtime plugin.

Bootstraps the ragtime_plugin package the way the Hello example does,
then hands control to the plugin factory.
"""

import os
import sys

# dependencies (scripts/setup_plugin.py), if any.
vendor = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor")
if os.path.isdir(vendor) and vendor not in sys.path:
    sys.path.insert(0, vendor)

try:
    import ragtime_plugin
except ImportError:
    # Not installed next to the plugin (e.g. run from the source folder):
    # use the checkout, or an explicit RAGTIME_PLUGIN_PACKAGE.
    pkg = os.environ.get("RAGTIME_PLUGIN_PACKAGE")
    if not pkg:
        checkout = os.path.expanduser("~/Documents/GitHub/ragtime/plugins/python")
        if os.path.isdir(checkout):
            pkg = checkout
    if pkg:
        sys.path.insert(0, pkg)
        import ragtime_plugin
    else:
        raise SystemExit(
            "ragtime_plugin (The ragtime API) not found: run install.py to install the plugin, "
            "or set RAGTIME_PLUGIN_PACKAGE to the checkout's plugins/python"
        )

from ragtime_forms import make_plugin

if __name__ == "__main__":
    raise SystemExit(make_plugin().run())
