"""Projectivy Launcher's own settings backup (.plbackup files).

Projectivy can only export from its own Settings menu on the TV, so this
module does the parts adb can do: find exports on the TV and pull them, and
push a backup back for Projectivy to import.
"""

import shlex
from datetime import datetime, timezone
from pathlib import Path

from . import adb, paths

REMOTE_DIR = "/sdcard/Download"

EXPORT_STEPS = (
    "No Projectivy backup found on the TV. Make one first, with the remote:\n"
    "  Projectivy > Settings > Backup & Restore > Export settings\n"
    f"  and save it to {REMOTE_DIR} (as projectivy-launcher-settings-<date>.plbackup).\n"
    "Then run this again."
)

IMPORT_STEPS = (
    "Backup copied to the TV. To finish, with the remote:\n"
    "  Projectivy > Settings > Backup & Restore > Import settings\n"
    f"  and pick {{name}} in {REMOTE_DIR}."
)


def backups_dir():
    return paths.data_dir() / "projectivy-backups"


def remote_backups():
    result = adb.shell(f"ls {shlex.quote(REMOTE_DIR)}/*.plbackup 2>/dev/null", check=False)
    return [l.strip() for l in result.stdout.splitlines() if l.strip().endswith(".plbackup")]


def local_backups():
    d = backups_dir()
    return sorted(d.glob("*.plbackup")) if d.is_dir() else []


def pull_new():
    """Pull every export on the TV that isn't already here. Returns
    [{remote, local, status}]."""
    have = {p.name for p in local_backups()}
    d = backups_dir()
    d.mkdir(parents=True, exist_ok=True)
    results = []
    for remote in remote_backups():
        name = remote.rsplit("/", 1)[-1]
        # The name comes from the TV; on Windows "\" and ":" would leave the folder.
        if not name or name.startswith(".") or any(c in name for c in '\\:\0'):
            results.append({"remote": remote, "local": None, "status": "skipped-unsafe-name"})
            continue
        if name in have:
            results.append({"remote": remote, "local": str(d / name), "status": "already-here"})
            continue
        adb.pull(remote, d / name)
        results.append({"remote": remote, "local": str(d / name), "status": "pulled"})
    return results


def push(local):
    local = Path(local)
    if local.suffix != ".plbackup" or not local.is_file():
        from .ui import UsageError

        raise UsageError(f"{local} is not a .plbackup file.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    name = local.name if local.name.startswith("projectivy") else f"projectivy-restore-{stamp}.plbackup"
    adb.push(local, f"{REMOTE_DIR}/{name}")
    return {"local": str(local), "remote": f"{REMOTE_DIR}/{name}",
            "next": IMPORT_STEPS.format(name=name)}
