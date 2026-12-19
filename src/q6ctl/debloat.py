"""Debloat: compares the bundled catalog (configs/packages.json) with what the TV
reports right now, and changes only what is installed and not yet done.
Restore reads the TV's state too, so it needs no record of what was changed.

Every action keeps the APK on the read-only /system partition, so each is
reversible without root:
  disable   -> pm disable-user --user 0 <pkg>   |  restore: pm enable --user 0 <pkg>
  uninstall -> pm uninstall --user 0 <pkg>       |  restore: cmd package install-existing --user 0 <pkg>
  suspend   -> pm suspend --user 0 <pkg>         |  restore: pm unsuspend --user 0 <pkg>

Suspend is for the apps TCL's updater (com.tcl.ttvs) keeps updating: an update
installs the app for the user again and enables it again, but leaves it
suspended. Disabling ttvs itself isn't an option: it also updates
com.tcl.waterfall.overseas, which must not be touched.
"""

import re

from . import adb, paths

# Never touched regardless of what packages.json says. Genuine system-safety
# blocks only.
HARD_BLOCKED = {
    "com.tcl.waterfall.overseas",
    "com.android.location.fused",
    # Both Home packages. Managed as a PAIR, in a specific order, by
    # launcher.disable_stock_launcher(), never through debloat, which has no
    # concept of ordering. Disabling launcherx alone boot-loops this TV.
    "com.google.android.apps.tv.launcherx",
    "com.google.android.tungsten.setupwraith",
}


def load_catalog():
    return paths.config_json("packages.json")["packages"]


def categories():
    return sorted({e.get("category", "") for e in load_catalog()
                   if e.get("action") != "skip" and e["id"] not in HARD_BLOCKED})


def suspended(packages):
    """Which of `packages` are suspended for user 0. pm can't list suspended
    packages, so this reads each one's user line from `dumpsys package`, in one
    adb call. An updated system app has two (the update and the /system copy):
    the active one is the first."""
    packages = sorted(p for p in packages if re.fullmatch(r"[A-Za-z0-9_.]+", p))
    if not packages:
        return set()
    script = "; ".join(f"echo '== {p}'; dumpsys package {p} | grep -m1 'User 0:'" for p in packages)
    found, current = set(), None
    for line in adb.shell_lines(script, check=False):
        line = line.strip()
        if line.startswith("== "):
            current = line[3:]
        elif current and "suspended=true" in line:
            found.add(current)
    return found


def live_inventory():
    """What the TV reports now. `-u` also lists packages uninstalled for the user
    whose APK is still on /system."""
    installed = set(adb.pm_list_packages())
    to_suspend = {e["id"] for e in load_catalog() if e.get("action") == "suspend"}
    return {
        "installed": installed,
        "disabled": set(adb.pm_list_packages("-d")),
        "suspended": suspended(to_suspend & installed),
        "known": set(adb.pm_list_packages("-u")),
        "user": set(adb.pm_list_packages("-3")),
    }


def entry_state(entry, inv):
    pkg, action = entry["id"], entry["action"]
    if pkg not in inv["known"]:
        return "absent"
    if action == "suspend":
        # Removed for the user (by an older q6ctl) is as good as suspended
        # until an update brings it back; then it's pending again.
        return "done" if pkg in inv.get("suspended", ()) or pkg not in inv["installed"] else "pending"
    if action == "disable" and pkg in inv["disabled"]:
        return "done"
    if action == "uninstall" and pkg not in inv["installed"]:
        return "done"
    if pkg not in inv["installed"]:
        return "absent"
    return "pending"


def plan(inv, category=None):
    """Every catalog entry with its live state. Never changes anything."""
    rows = []
    for entry in load_catalog():
        pkg = entry["id"]
        if pkg in HARD_BLOCKED or entry.get("action") == "skip":
            continue
        if category and entry.get("category") != category:
            continue
        rows.append({
            "id": pkg,
            "action": entry["action"],
            "category": entry.get("category", ""),
            "risk": entry.get("risk", "unknown"),
            "note": entry.get("note", ""),
            "state": entry_state(entry, inv),
        })
    return rows


def apply(entries):
    """Apply entries from plan() whose state is pending."""
    results = []
    for entry in entries:
        pkg, action = entry["id"], entry["action"]
        if pkg in HARD_BLOCKED:
            results.append({"id": pkg, "status": "skipped", "detail": "hard-blocked"})
            continue
        if entry["state"] != "pending":
            results.append({"id": pkg, "status": "skipped", "detail": entry["state"]})
            continue
        if action == "disable":
            result = adb.shell(f"pm disable-user --user 0 {pkg}", check=False)
        elif action == "uninstall":
            result = adb.shell(f"pm uninstall --user 0 {pkg}", check=False)
        elif action == "suspend":
            result = adb.shell(f"pm suspend --user 0 {pkg}", check=False)
        else:
            results.append({"id": pkg, "status": "skipped", "detail": f"unknown action {action}"})
            continue

        detail = adb.output(result)
        ok = result.returncode == 0 and "Failure" not in detail
        # Never trust pm's exit code alone: `pm uninstall --user 0` reports
        # Success on a third-party app while leaving it installed.
        if ok and action == "uninstall" and pkg in adb.pm_list_packages():
            ok = False
            detail = f"{detail} [pm reported success but {pkg} is still installed]".strip()
        if ok and action == "suspend" and pkg not in suspended([pkg]):
            ok = False
            detail = f"{detail} [pm reported success but {pkg} isn't suspended]".strip()

        results.append({"id": pkg, "status": "applied" if ok else "failed", "detail": detail})
    return results


def restorable(inv):
    """Catalogued packages that are disabled, suspended, or removed for the user
    with the APK still on /system. Skip entries count too: something else may have
    changed them. The two Home packages are left to `launcher restore`."""
    rows = []
    for entry in load_catalog():
        pkg = entry["id"]
        if pkg in HARD_BLOCKED or pkg not in inv["known"]:
            continue
        is_suspended = pkg in inv.get("suspended", ())
        if pkg not in inv["installed"]:
            state = "removed"
        elif pkg in inv["disabled"]:
            state = "disabled"
        elif is_suspended:
            state = "suspended"
        else:
            continue
        rows.append({"id": pkg, "state": state, "suspended": is_suspended,
                     "category": entry.get("category", ""), "note": entry.get("note", "")})
    return rows


def restore(row):
    """Bring back one row from restorable(): reinstall it from /system for the
    user, unsuspend it, then enable it. Returns {id, status, detail}."""
    pkg = row["id"]
    steps = []
    if row["state"] == "removed":
        steps.append(f"cmd package install-existing --user 0 {pkg}")
    if row.get("suspended"):
        steps.append(f"pm unsuspend --user 0 {pkg}")
    steps.append(f"pm enable --user 0 {pkg}")
    details, ok = [], True
    for cmd in steps:
        result = adb.shell(cmd, check=False)
        detail = adb.output(result)
        details.append(detail)
        if result.returncode != 0 or "Failure" in detail:
            ok = False
            break
    detail = " / ".join(d for d in details if d)
    # Never trust the exit code alone: install-existing can report success for
    # a package with no /system copy.
    if ok and (pkg not in adb.pm_list_packages() or pkg in adb.pm_list_packages("-d")):
        ok = False
        detail = f"{detail} [reported success but {pkg} is not installed and enabled]".strip()
    if ok and row.get("suspended") and pkg in suspended([pkg]):
        ok = False
        detail = f"{detail} [reported success but {pkg} is still suspended]".strip()
    return {"id": pkg, "status": "restored" if ok else "failed", "detail": detail}
