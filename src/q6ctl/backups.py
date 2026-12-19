"""App backups: each app's own export, copied between the TV and this PC.

Only an app can make its backup and import it again, from its own menu on the
TV. q6ctl does the parts adb can: find the exports on the TV, copy them into
data/backups/<app>/, and copy one back for the app to import.

Each backup is one file: Projectivy's .plbackup, SmartTube's .zip, TV Bro's
bookmarks. SmartTube names every backup after its first one, so each new backup
replaces the last; q6ctl names a SmartTube backup by its time instead, and puts
one back in Android/media/<package>, where its Restore reads it. Projectivy backs itself up automatically into its own app folder,
which adb can read; an export you save with Projectivy's file picker (anywhere
in shared storage) counts too. A backup's time is its file's, and the newest
backup of an app is the one that matters: `merged` marks it as the latest.
"""

import posixpath
import shlex
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import adb, paths, ui


@dataclass(frozen=True)
class App:
    key: str
    name: str
    package: str
    what: str          # what the backup holds
    remote: str        # the folder the app saves its backups in
    push_to: str = ""  # where a backup goes for the app to import (default: remote)
    anywhere: bool = False  # also look for exports saved anywhere in shared storage
    suffix: str = ""   # a backup's file name ends with this
    prefix: str = ""   # ...and starts with this
    by_time: bool = False  # the app reuses one name, so a backup is named <prefix><its time><suffix>
    export: str = ""   # how to make a backup on the TV
    restore: str = ""  # how to import one, after q6ctl copied it ({name} is its name on the TV)
    note: str = ""


APPS = {a.key: a for a in (
    App("projectivy", "Projectivy", "com.spocky.projengmenu", "all its settings",
        "/sdcard/Android/data/com.spocky.projengmenu/files/backups", suffix=".plbackup",
        push_to="/sdcard/Download", anywhere=True,
        export="Projectivy backs up on its own after changes. To make one now: "
               "Projectivy > Settings > Backup & Restore > Export settings.",
        restore="Projectivy > Settings > Backup & Restore > Import settings, and pick {name} in /sdcard/Download."),
    App("smarttube", "SmartTube", "org.smarttube.stable", "all its settings, including your YouTube sign-in",
        "/sdcard/Documents/SmartTubeBackup", prefix="org.smarttube.stable_", suffix=".zip", by_time=True,
        push_to="/sdcard/Android/media/org.smarttube.stable",
        export="SmartTube > Settings > Backup/Restore > Local backup > Backup app data. "
               "If it asks, allow All files access for SmartTube.",
        restore="SmartTube > Settings > Backup/Restore > Local backup > Restore app data.",
        note="The backup holds your YouTube sign-in: keep the copy on this PC private."),
    App("tvbro", "TV Bro", "com.phlox.tvwebbrowser", "bookmarks only", "/sdcard/Download",
        prefix="tvbro-bookmarks-", suffix=".html",
        export="TV Bro > Bookmarks > ⋮ > Export bookmarks.",
        restore="TV Bro > Bookmarks > ⋮ > Import bookmarks > Other files, and pick {name} in Download."),
)}


def _stamp(seconds):
    return datetime.fromtimestamp(seconds).strftime("%Y%m%d-%H%M%S")


def check_app(key):
    if key not in APPS:
        raise ui.UsageError(f"Unknown app {key!r}. Choose from: {', '.join(APPS)}.")
    return APPS[key]


def local_dir(app):
    return paths.data_dir() / "backups" / app.key


def _safe(name):
    """A name from the TV that stays inside the backups folder, on every OS."""
    return bool(name) and not name.startswith(".") and not any(c in name for c in '/\\:\0')


def _stats(cmd):
    """Run a command on the TV that prints `<mtime> <path>` lines."""
    out = adb.shell(f"{cmd} 2>/dev/null", check=False).stdout
    found = []
    for line in out.splitlines():
        seconds, _, path = line.strip().partition(" ")
        if seconds.isdigit() and path:
            found.append((int(seconds), path))
    return found


def on_tv(app):
    """The app's backups on the TV, newest first: [{"name", "path", "time"}]."""
    stat = "-exec stat -c '%Y %n' {} +"
    found, names = [], set()
    stats = _stats(f"find {shlex.quote(app.remote)} -maxdepth 1 -type f {stat}")
    if app.anywhere:
        # Shared storage only: Android/ holds the apps' own folders. The
        # trailing slash makes find follow the /sdcard symlink.
        stats += _stats(f"find /sdcard/ -path /sdcard/Android -prune -o -type f "
                        f"-name {shlex.quote('*' + app.suffix)} {stat}")
    for seconds, path in stats:
        name = posixpath.basename(path)
        if not _matches(app, name):
            continue
        if app.by_time:
            name = f"{app.prefix}{_stamp(seconds)}{app.suffix}"
        if name not in names:
            found.append({"name": name, "path": path, "time": seconds})
            names.add(name)
    return sorted(found, key=lambda b: b["time"], reverse=True)


def _matches(app, name):
    return name.startswith(app.prefix) and name.endswith(app.suffix) and name != app.prefix + app.suffix


def on_pc(app):
    """The app's backups on this PC, newest first."""
    d = local_dir(app)
    if not d.is_dir():
        return []
    found = [p for p in d.iterdir() if p.is_file() and _matches(app, p.name)]
    return sorted(found, key=lambda p: (int(p.stat().st_mtime), p.name), reverse=True)


def merged(app, tv=None, pc=None):
    """Every backup of the app, on the TV or this PC, newest first:
    [{"name", "time", "tv": {...} or None, "local": Path or None, "latest"}].
    A backup on the TV takes its time from there: a copy pulled before q6ctl
    kept times has the time of the copy."""
    tv = on_tv(app) if tv is None else tv
    pc = on_pc(app) if pc is None else pc
    rows = {b["name"]: {"name": b["name"], "time": b["time"], "tv": b, "local": None} for b in tv}
    for p in pc:
        row = rows.setdefault(p.name, {"name": p.name, "time": int(p.stat().st_mtime), "tv": None, "local": None})
        row["local"] = p
    rows = sorted(rows.values(), key=lambda r: (r["time"], r["name"]), reverse=True)
    for i, row in enumerate(rows):
        row["latest"] = i == 0
    return rows


def when(seconds):
    return datetime.fromtimestamp(seconds).strftime("%Y-%m-%d %H:%M") if seconds else "-"


def installed(app):
    return adb.package_version_name(app.package) is not None


def pull(app, dry_run=False, everything=False):
    """Copy the newest backup on the TV to this PC, unless it's here already.
    everything: every backup on the TV that isn't here yet."""
    have = {p.name for p in on_pc(app)}
    d = local_dir(app)
    results = []
    found = on_tv(app)
    for item in found if everything else found[:1]:
        r = {"app": app.key, "name": item["name"], "remote": item["path"]}
        if not _safe(item["name"]):
            results.append({**r, "status": "skipped-unsafe-name"})
        elif item["name"] in have:
            results.append({**r, "local": str(d / item["name"]), "status": "already-here"})
        elif dry_run:
            results.append({**r, "local": str(d / item["name"]), "status": "would-copy"})
        else:
            d.mkdir(parents=True, exist_ok=True)
            adb.pull(item["path"], d / item["name"], timeout=600, keep_times=True)
            results.append({**r, "local": str(d / item["name"]), "status": "copied"})
    return results


def find_local(app, backup):
    """A backup on this PC by its name (or part of it), or by path."""
    p = Path(backup).expanduser()
    if p.exists():
        return p
    matches = [q for q in on_pc(app) if backup in q.name]
    if not matches:
        raise ui.UsageError(f"No {app.name} backup on this PC matches {backup!r}. See `q6ctl backups list`.")
    if len(matches) > 1 and not any(q.name == backup for q in matches):
        raise ui.UsageError(f"{backup!r} matches several backups: {', '.join(q.name for q in matches)}.")
    return next((q for q in matches if q.name == backup), matches[0])


def push(app, local, dry_run=False):
    """Copy a backup to where the app imports it from. Returns the result,
    with the steps to finish on the TV."""
    local = Path(local)
    if not (local.is_file() and _matches(app, local.name)):
        raise ui.UsageError(f"{local} isn't a {app.name} backup (a {app.prefix}*{app.suffix} file).")
    remote = posixpath.join(app.push_to or app.remote, local.name)
    result = {"app": app.key, "local": str(local), "remote": remote, "next": app.restore.format(name=local.name)}
    if dry_run:
        return {**result, "status": "would-copy"}
    adb.push(local, remote, timeout=600)
    return {**result, "status": "copied"}
