"""Small, atomic local state store for field-operational continuity."""

import json
import os
import tempfile


STATE_FILE = "winlink-forms-state.json"
STATE_VERSION = 1


def _path(directory):
    if not directory:
        return None
    return os.path.join(directory, STATE_FILE)


def load(directory):
    path = _path(directory)
    if not path or not os.path.isfile(path):
        return {"version": STATE_VERSION, "drafts": {}, "received": [],
                "current": None, "current_file": None,
                "variants": {}, "outbox": []}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, ValueError) as error:
        return {"version": STATE_VERSION, "drafts": {}, "received": [],
                "current": None, "current_file": None,
                "variants": {}, "outbox": [],
                "load_error": str(error)}
    if not isinstance(state, dict):
        return {"version": STATE_VERSION, "drafts": {}, "received": [],
                "current": None, "current_file": None,
                "variants": {}, "outbox": [],
                "load_error": "state file is not an object"}
    state.setdefault("version", STATE_VERSION)
    state.setdefault("drafts", {})
    state.setdefault("received", [])
    state.setdefault("current", None)
    state.setdefault("variants", {})
    state.setdefault("current_file", None)
    state.setdefault("outbox", [])
    if not isinstance(state["drafts"], dict):
        state["drafts"] = {}
    if not isinstance(state["variants"], dict):
        state["variants"] = {}
    if not isinstance(state["received"], list):
        state["received"] = []
    if not isinstance(state["outbox"], list):
        state["outbox"] = []
    state["received"] = state["received"][-200:]
    state["outbox"] = state["outbox"][-200:]
    return state


def save(directory, state):
    path = _path(directory)
    if not path:
        return False, "no Ragtime data directory"
    try:
        os.makedirs(directory, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix=".winlink-state-", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(state, handle, ensure_ascii=False, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
        return True, path
    except (OSError, TypeError, ValueError) as error:
        return False, str(error)
