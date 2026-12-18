"""Append-only JSONL history of every change q6ctl makes to the TV. Each
entry's timestamp is its id. `tweaks reset` reads the original values from it;
nothing else depends on it.

"""

import json
from datetime import datetime, timezone

from . import paths, ui


def path():
    return paths.state_dir() / "changelog.jsonl"


def append(entry):
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    entry = dict(entry)
    entry["timestamp"] = datetime.now(timezone.utc).isoformat()
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
    return entry


def read_all():
    p = path()
    if not p.exists():
        return []
    entries = []
    with p.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                ui.warn(f"Skipping an unreadable line in {p}.")
    return entries


def read_module(module):
    return [e for e in read_all() if e.get("module") == module]
