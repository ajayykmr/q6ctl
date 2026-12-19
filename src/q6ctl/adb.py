"""Thin wrapper around the adb binary. Every other module goes through this, so
device targeting and error handling stay in one place. connect.ensure() picks
the device and calls use()."""

import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from . import paths, ui

_serial = None


class AdbError(ui.Failure):
    pass


PLATFORM_TOOLS_URL = "https://dl.google.com/android/repository/platform-tools-latest-{}.zip"
_adb_path = None


def _own_adb():
    """adb from the platform-tools q6ctl downloaded itself, in its cache folder."""
    return paths.cache_dir() / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb")


def _adb_binary():
    """adb on PATH, else q6ctl's own copy, else download Google's platform-tools
    after asking (or with --yes)."""
    global _adb_path
    if _adb_path is None:
        own = _own_adb()
        _adb_path = shutil.which("adb") or (str(own) if own.is_file() else None) or _get_platform_tools()
    return _adb_path


def _get_platform_tools():
    folder = paths.cache_dir()
    system = {"darwin": "darwin", "win32": "windows"}.get(sys.platform, "linux")
    url = PLATFORM_TOOLS_URL.format(system)
    if not ui.opts.yes and not ui.interactive():
        raise ui.UsageError(f"adb isn't installed. Pass --yes to let q6ctl download Google's Android "
                            f"platform-tools into {folder}, or install them and put adb on PATH.")
    if ui.opts.dry_run:
        raise ui.Failure(f"adb isn't installed; without --dry-run q6ctl offers to download it from {url}.")
    ui.info("q6ctl talks to the TV with adb, from Google's Android platform-tools, which aren't installed.")
    ui.confirm(f"Download platform-tools (about 10-17 MB) from {url} into {folder}?")
    folder.mkdir(parents=True, exist_ok=True)
    ui.info("Downloading Android platform-tools...")
    with tempfile.TemporaryDirectory(prefix="q6ctl-", dir=folder) as tmp:
        archive = Path(tmp) / "platform-tools.zip"
        with urllib.request.urlopen(url, timeout=120) as resp, open(archive, "wb") as f:
            shutil.copyfileobj(resp, f)
        with zipfile.ZipFile(archive) as z:
            z.extractall(tmp)
        if (folder / "platform-tools").exists():
            shutil.rmtree(folder / "platform-tools")
        (Path(tmp) / "platform-tools").replace(folder / "platform-tools")
    own = _own_adb()
    if not own.is_file():
        raise ui.Failure(f"The platform-tools download had no {own.name}.")
    own.chmod(0o755)  # zip files don't keep the executable bit
    ui.info(f"Installed adb at {own}.")
    return str(own)


def use(serial):
    global _serial
    _serial = serial


def serial():
    if not _serial:
        raise AdbError("Not connected to the TV. Run `q6ctl connect`.")
    return _serial


def run(args, check=True, timeout=30):
    """Run a raw adb command, e.g. run(['pair', host_port, code])."""
    cmd = [_adb_binary()] + list(args)
    shown = ["<code>" if args[:1] == ["pair"] and i == 2 else a for i, a in enumerate(args)]
    ui.debug("$ adb " + " ".join(shlex.quote(a) for a in shown))
    try:
        # UTF-8 explicitly: Windows would otherwise decode with its code page.
        result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise AdbError(f"adb {' '.join(shown)} timed out after {timeout}s.") from e
    if check and result.returncode != 0:
        raise AdbError(
            f"adb {' '.join(shown)} failed (exit {result.returncode}): "
            f"{result.stderr.strip() or result.stdout.strip()}"
        )
    return result


def devices():
    """{serial: state} for everything adb lists (device, unauthorized, offline)."""
    result = run(["devices"], check=False)
    found = {}
    for line in result.stdout.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2:
            found[parts[0]] = parts[1]
    return found


def attached_serials():
    """Serials adb reports as `device` (not offline or unauthorized)."""
    return [s for s, state in devices().items() if state == "device"]


def get_state(s):
    result = run(["-s", s, "get-state"], check=False, timeout=10)
    return result.stdout.strip()


def shell(cmd, check=True, timeout=30):
    """`adb -s <device> shell <cmd>`. cmd is one string run by the TV's shell,
    so quote anything that comes from outside (see shlex.quote)."""
    return run(["-s", serial(), "shell", cmd], check=check, timeout=timeout)


def shell_lines(cmd, check=True, timeout=30):
    return [l for l in shell(cmd, check=check, timeout=timeout).stdout.splitlines() if l.strip()]


def output(result):
    """pm writes success to stdout but errors to stderr, so a stdout-only
    capture is blank exactly when something went wrong."""
    return " ".join(p for p in (result.stdout.strip(), result.stderr.strip()) if p)


def pull(remote, local, check=True, timeout=120, keep_times=False):
    return run(["-s", serial(), "pull", *(["-a"] if keep_times else []), remote, str(local)],
               check=check, timeout=timeout)


def push(local, remote, check=True, timeout=120):
    return run(["-s", serial(), "push", str(local), remote], check=check, timeout=timeout)


def install(apk_path, check=True, timeout=180):
    """Install or update an APK, keeping the app's data: always -r -d, never
    uninstall-then-install."""
    return run(["-s", serial(), "install", "-r", "-d", str(apk_path)], check=check, timeout=timeout)


def get_prop(prop):
    return shell(f"getprop {prop}").stdout.strip()


def pm_list_packages(flag=None):
    """Packages of user 0, the TV's owner, whom q6ctl sets up. A Google TV can
    also have profile users, and without --user pm merges every user's
    packages, so an app removed for the owner would still be listed."""
    cmd = "pm list packages" + (f" {flag}" if flag else "") + " --user 0"
    lines = shell_lines(cmd)
    return sorted(l.split(":", 1)[1].strip() for l in lines if l.startswith("package:"))


def package_version_name(package):
    """The installed version for user 0, or None. dumpsys lists a package
    installed for any user, so its `User 0:` line decides. For an updated system
    app the update's lines come first."""
    result = shell(f"dumpsys package {package}", check=False)
    if result.returncode != 0:
        return None
    version = None
    for line in result.stdout.splitlines():
        line = line.strip()
        if line.startswith("versionName=") and version is None:
            version = line.split("=", 1)[1].strip()
        elif line.startswith("User 0:"):
            return version if " installed=true" in line else None
    return None


def other_users():
    """Users besides the owner (user 0), as [{"id", "name"}]."""
    users = []
    for line in shell_lines("pm list users", check=False):
        m = re.search(r"UserInfo\{(\d+):([^:}]*)", line)
        if m and m.group(1) != "0":
            users.append({"id": int(m.group(1)), "name": m.group(2)})
    return users


def get_setting(namespace, key):
    val = shell(f"settings get {namespace} {key}", check=False).stdout.strip()
    return None if val in ("", "null") else val


def is_preferred_home_activity(package):
    """Whether `package` is registered as the user's preferred Home app.

    NOT the same question as `cmd package resolve-activity -c ...HOME`, which
    resolves by raw intent-filter priority and doesn't reflect the user's
    preferred-activity override (confirmed live: resolve-activity kept reporting
    the stock launcher right after set-home-activity had succeeded). The source of
    truth is the "Preferred Activities" section of dumpsys, where a correctly set
    preference shows `mAlways=true` next to this package, under the HOME category.

    Scoped to "Preferred Activities User 0:" and to one entry at a time. A
    fixed-size lookback around the HOME category would spill into a neighbouring
    entry and read ITS mAlways flag, which matters because this function is the
    only gate on disabling the stock launcher: a false positive there can
    boot-loop the TV."""
    text = shell(f"dumpsys package {package}", check=False).stdout
    for entry in _preferred_activity_entries(text, user=0):
        if entry["package"] != package:
            continue
        if entry["always"] and "android.intent.category.HOME" in entry["categories"]:
            return True
    return False


# A preferred-activity entry opens with "<hash> <package>/<activity>".
_PREFERRED_ENTRY_RE = re.compile(r"^\s+[0-9a-f]+ (\S+?)/(\S+)\s*$")


def _preferred_activity_entries(text, user=0):
    """Yield each entry under `Preferred Activities User <user>:` as
    {package, activity, always, categories}."""
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if line.strip() == f"Preferred Activities User {user}:":
            start = i + 1
            break
    if start is None:
        return

    entry = None
    for line in lines[start:]:
        # A non-indented, non-blank line means we've left the section.
        if line.strip() and not line.startswith(" "):
            break
        match = _PREFERRED_ENTRY_RE.match(line)
        if match:
            if entry:
                yield entry
            entry = {
                "package": match.group(1),
                "activity": match.group(2),
                "always": False,
                "categories": [],
            }
            continue
        if entry is None:
            continue
        if "mAlways=true" in line:
            entry["always"] = True
        category = re.search(r'Category: "([^"]+)"', line)
        if category:
            entry["categories"].append(category.group(1))
    if entry:
        yield entry
