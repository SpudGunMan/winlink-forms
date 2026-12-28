"""Station-state defaults used for the `{Operator}` insertions.

The operator names documented in the RMS Express / create_templates PDFs:

- `Callsign`      — this station's callsign
- `DateTime`      — current UTC time in Winlink-compatible display format
- `Position`      — station Maidenhead locator, when available
- `MsgSender`     — the sender's callsign
- `ProgramVersion` — unavailable to the plugin; empty
- `FormFolder`    — the folder the forms were loaded from
- `FormServer`    — unverified; left empty (the sample templates carry an
                    unresolved `{FormServer}` operator)
- `FormPort`      — unverified; left empty

Anything we cannot honestly fill is left empty rather than invented.
"""

import datetime
from . import aliases


def _station_value(state, *names):
    if not isinstance(state, dict):
        return ""
    lowered = {str(key).lower(): value for key, value in state.items()}
    for name in names:
        value = lowered.get(name.lower())
        if value not in (None, ""):
            return str(value).strip()
    return ""


def default_values(plugin, form_folder="", now=None):
    """The {Operator} values to resolve a form against.

    `plugin` is the ragtime_plugin Plugin (uses `.call`).
    `form_folder` is the folder the forms were loaded from.
    `now` is a datetime (defaults to current UTC) — mainly for tests.
    """
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=datetime.timezone.utc)
    state = getattr(plugin, "ragtime_station", {})
    call = (
        _station_value(state, "callsign", "call")
        or (getattr(plugin, "call", "") or "").strip()
    )
    position = (
        _station_value(state, "report_locator")
        or (getattr(plugin, "report_locator", "") or "").strip()
        or _station_value(state, "grid_square")
        or _station_value(state, "locator")
        or (getattr(plugin, "locator", "") or "").strip()
    )
    utc = now.astimezone(datetime.timezone.utc)
    local = now.astimezone()
    operator_name = _station_value(
        state, "operator_name", "operator", "name")
    canonical = {
        "Callsign": call,
        "DateTime": utc.strftime("%Y-%m-%d %H:%M:%S"),
        "DateTimeLocal": local.strftime("%Y-%m-%d %H:%M:%S %Z"),
        "DateTimeUTC": utc.strftime("%Y-%m-%d %H:%M:%SZ"),
        "Date": utc.strftime("%Y-%m-%d"),
        "Time": utc.strftime("%H:%M:%S"),
        "Position": position,
        "ProgramVersion": "",
        "RagtimeVersion": str(
            getattr(plugin, "ragtime_version", "") or ""),
        "FormFolder": form_folder or "",
        "FormServer": "",                                # unverified
        "FormPort": "",                                  # unverified
        "Operator": operator_name,
    }
    return aliases.expand(
        canonical, getattr(plugin, "plugin_dir", None))
