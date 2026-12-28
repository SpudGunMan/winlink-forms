"""Load field-name conventions without embedding them in form logic."""

import json
import os


CONFIG_NAME = "field_aliases.json"

_DEFAULTS = {
    "Callsign": ["Call", "Callsign", "MsgSender"],
    "DateTime": ["DateTime"],
    "Position": ["Position", "Grid", "Locator"],
    "automatic": ["Call", "Callsign", "MsgSender", "DateTime",
                  "Position", "Grid", "Locator"],
}
_CACHE = None


def load(path=None):
    global _CACHE
    if path is None and _CACHE is not None:
        return _CACHE
    config_path = path or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), CONFIG_NAME)
    try:
        with open(config_path, "r", encoding="utf-8") as handle:
            config = json.load(handle)
    except (OSError, ValueError):
        config = dict(_DEFAULTS)
    normalized = {}
    for key, names in config.items():
        if not isinstance(key, str) or not isinstance(names, list):
            continue
        normalized[key] = [
            name for name in names
            if isinstance(name, str) and name
        ]
    if not normalized.get("automatic"):
        normalized["automatic"] = sorted({
            name
            for key, names in normalized.items()
            if key != "automatic"
            for name in names
        })
    if path is None:
        _CACHE = normalized
    return normalized


def automatic_names(path=None):
    return set(load(path).get("automatic", []))


def expand(canonical, plugin_dir=None):
    """Expand canonical defaults to every configured HTML field alias."""
    config = load(
        os.path.join(plugin_dir, "ragtime_forms", CONFIG_NAME)
        if plugin_dir else None)
    expanded = dict(canonical)
    for canonical_name, field_names in config.items():
        if canonical_name == "automatic":
            continue
        value = canonical.get(canonical_name)
        if value is None:
            continue
        for name in field_names:
            expanded.setdefault(name, value)
    return expanded


def validate(config):
    """Return user-actionable configuration errors."""
    errors = []
    for canonical_name, field_names in config.items():
        if not isinstance(field_names, list):
            errors.append("%s must be an array" % canonical_name)
            continue
        for name in field_names:
            if not isinstance(name, str) or not name:
                errors.append("%s contains an invalid field name" % canonical_name)
    if "automatic" not in config:
        errors.append("automatic is missing")
    return errors
