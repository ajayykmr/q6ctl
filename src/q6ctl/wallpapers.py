"""Video and image wallpapers for Projectivy's home screen.

Keep files in the wallpapers folder on this PC, push them to DEVICE_DIR,
and point Projectivy at that folder once (Settings > Wallpaper > Provider >
Custom folder). After that, adding or removing a wallpaper is a push or a
remove.

Pushing is idempotent: a file already on the TV at the same size is skipped.
verify=True compares md5 instead, which catches an interrupted push.
"""

import hashlib
import shlex
from pathlib import Path

from . import adb, changelog, ui

DEVICE_DIR = "/sdcard/Movies/ProjectivyWallpapers"

MEDIA_EXTENSIONS = {
    ".mp4", ".mkv", ".webm", ".m4v", ".mov",
    ".jpg", ".jpeg", ".png", ".webp",
}

SETUP = (
    "One-time setup on the TV, with the remote:\n"
    "  Projectivy > Settings > Wallpaper > Provider > Custom folder\n"
    f"  then browse to {DEVICE_DIR}\n"
    "4K wallpapers loop behind the UI and cost real decode time on this TV; if\n"
    "the launcher feels slow, try a 1080p file."
)


def check_name(name):
    """A wallpaper name is a bare file name. Anything with a path separator or
    `..` could reach outside DEVICE_DIR."""
    if not name or name in (".", "..") or "/" in name or "\\" in name or "\0" in name:
        raise ui.UsageError(f"{name!r} is not a plain file name.")
    return name


def _remote(name):
    return shlex.quote(f"{DEVICE_DIR}/{check_name(name)}")


def local_files(directory):
    directory = Path(directory)
    if not directory.is_dir():
        return []
    return sorted(p for p in directory.iterdir()
                  if p.is_file() and p.suffix.lower() in MEDIA_EXTENSIONS)


def device_files():
    """{file name: size in bytes} on the TV."""
    result = adb.shell(f"stat -c '%s %n' {shlex.quote(DEVICE_DIR)}/* 2>/dev/null", check=False)
    found = {}
    for line in result.stdout.splitlines():
        size, _, path = line.strip().partition(" ")
        try:
            found[path.rsplit("/", 1)[-1]] = int(size)
        except ValueError:
            continue
    return found


def _local_md5(path):
    digest = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _device_md5(name):
    result = adb.shell(f"md5sum {_remote(name)}", check=False)
    parts = result.stdout.split()
    return parts[0] if result.returncode == 0 and parts else None


def free_space():
    result = adb.shell("df -B1 /sdcard", check=False)
    lines = [l for l in result.stdout.splitlines() if l.strip()]
    try:
        return int(lines[1].split()[3])
    except (IndexError, ValueError):
        return None


def status(directory):
    on_device = device_files()
    rows = []
    for path in local_files(directory):
        size = path.stat().st_size
        dsize = on_device.get(path.name)
        state = "not pushed" if dsize is None else ("on TV" if dsize == size else "differs")
        rows.append({"name": path.name, "local_size": size, "device_size": dsize, "state": state})
    local_names = {r["name"] for r in rows}
    for name, size in sorted(on_device.items()):
        if name not in local_names:
            rows.append({"name": name, "local_size": None, "device_size": size, "state": "TV only"})
    return rows


def plan_push(files, force=False):
    on_device = device_files()
    return [(p, "push" if force or on_device.get(p.name) != p.stat().st_size else "already-there")
            for p in files]


def push(files, force=False, verify=False):
    """Copy files to the TV. A failure on one never stops the rest."""
    for p in files:
        check_name(p.name)
    planned = plan_push(files, force)
    needed = sum(p.stat().st_size for p, action in planned if action == "push")
    free = free_space()
    if free is not None and needed > free:
        raise ui.Failure(f"Not enough space on the TV: need {needed / 1e6:.0f} MB, "
                         f"{free / 1e6:.0f} MB free. Remove some wallpapers first.")
    if needed:
        adb.shell(f"mkdir -p {shlex.quote(DEVICE_DIR)}", check=False)

    results = []
    for path, action in planned:
        size = path.stat().st_size
        if action == "already-there":
            results.append({"name": path.name, "status": "already-there", "size": size})
            continue
        ui.info(f"Pushing {path.name} ({size / 1e6:.0f} MB)...")
        # Size-scaled timeout: a timeout mid-push leaves a truncated file.
        result = adb.push(path, f"{DEVICE_DIR}/{path.name}", check=False,
                          timeout=max(120, int(size / 1e6) * 4))
        entry = {"name": path.name, "status": "pushed" if result.returncode == 0 else "failed",
                 "size": size}
        if result.returncode != 0:
            entry["detail"] = adb.output(result)
        elif verify and _device_md5(path.name) != _local_md5(path):
            entry["status"] = "corrupt"
            entry["detail"] = "md5 mismatch after push"
        if entry["status"] == "pushed":
            changelog.append({"module": "wallpapers", "action": "push", "name": path.name,
                              "device_dir": DEVICE_DIR})
        results.append(entry)
    return results


def remove(names):
    """Delete wallpapers from the TV. Local copies are never touched."""
    for name in names:
        check_name(name)
    results = []
    on_tv = device_files()
    for name in names:
        if name not in on_tv:
            results.append({"name": name, "status": "not-on-tv", "detail": ""})
            continue
        result = adb.shell(f"rm -f {_remote(name)}", check=False)
        ok = result.returncode == 0 and name not in device_files()
        results.append({"name": name, "status": "removed" if ok else "failed",
                        "detail": adb.output(result)})
        if ok:
            changelog.append({"module": "wallpapers", "action": "remove", "name": name,
                              "device_dir": DEVICE_DIR})
    return results
