"""Thin wrapper around the adb binary. Every other module goes through this, so
device targeting and error handling stay in one place. connect.ensure() picks
the device and calls use()."""

import re
import shlex
import shutil
import subprocess

from . import ui

_serial = None


class AdbError(ui.Failure):
    pass


def _adb_binary():
    path = shutil.which("adb")
    if not path:
        raise AdbError(
            "adb was not found on PATH. Install Android platform-tools "
            "(https://developer.android.com/tools/releases/platform-tools) and try again."
        )
    return path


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


def pull(remote, local, timeout=120):
    return run(["-s", serial(), "pull", remote, str(local)], timeout=timeout)


def push(local, remote, check=True, timeout=120):
    return run(["-s", serial(), "push", str(local), remote], check=check, timeout=timeout)


def install(apk_path, check=True, timeout=180):
    """Install or update an APK, keeping the app's data: always -r -d, never
    uninstall-then-install."""
    return run(["-s", serial(), "install", "-r", "-d", str(apk_path)], check=check, timeout=timeout)


def get_prop(prop):
    return shell(f"getprop {prop}").stdout.strip()


def pm_list_packages(flag=None):
    cmd = "pm list packages" + (f" {flag}" if flag else "")
    lines = shell_lines(cmd)
    return sorted(l.split(":", 1)[1].strip() for l in lines if l.startswith("package:"))


def package_version_name(package):
    result = shell(f"dumpsys package {package}", check=False)
    if result.returncode != 0:
        return None
    for line in result.stdout.splitlines():
        line = line.strip()
        if line.startswith("versionName="):
            return line.split("=", 1)[1].strip()
    return None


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
