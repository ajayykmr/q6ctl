"""Debloat: compares the bundled catalog (data/packages.json) with what the TV
reports right now, and changes only what is installed and not yet done.
Restore reads the TV's state too, so it needs no record of what was changed.

Both actions keep the APK on the read-only /system partition, so both are
reversible without root:
  disable   -> pm disable-user --user 0 <pkg>   |  restore: pm enable --user 0 <pkg>
  uninstall -> pm uninstall --user 0 <pkg>       |  restore: cmd package install-existing --user 0 <pkg>
"""

from . import adb, changelog, paths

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
    return paths.bundled_json("packages.json")["packages"]


def categories():
    return sorted({e.get("category", "") for e in load_catalog()
                   if e.get("action") != "skip" and e["id"] not in HARD_BLOCKED})


def live_inventory():
    """What the TV reports now. `-u` also lists packages uninstalled for the user
    whose APK is still on /system."""
    return {
        "installed": set(adb.pm_list_packages()),
        "disabled": set(adb.pm_list_packages("-d")),
        "known": set(adb.pm_list_packages("-u")),
        "user": set(adb.pm_list_packages("-3")),
    }


def entry_state(entry, inv):
    pkg, action = entry["id"], entry["action"]
    if pkg not in inv["known"]:
        return "absent"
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

        results.append({"id": pkg, "status": "applied" if ok else "failed", "detail": detail})
        if ok:
            changelog.append({
                "module": "debloat",
                "package": pkg,
                "action": action,
                "reason": entry.get("note", ""),
            })
    return results


def restorable(inv):
    """Catalogued packages that are disabled, or removed for the user with the
    APK still on /system. Skip entries count too: something else may have
    changed them. The two Home packages are left to `launcher restore`."""
    rows = []
    for entry in load_catalog():
        pkg = entry["id"]
        if pkg in HARD_BLOCKED or pkg not in inv["known"]:
            continue
        if pkg not in inv["installed"]:
            state = "removed"
        elif pkg in inv["disabled"]:
            state = "disabled"
        else:
            continue
        rows.append({"id": pkg, "state": state, "category": entry.get("category", ""),
                     "note": entry.get("note", "")})
    return rows


def restore(row):
    """Bring back one row from restorable(): reinstall it from /system for the
    user, then enable it. Returns {id, status, detail}."""
    pkg = row["id"]
    steps = []
    if row["state"] == "removed":
        steps.append(f"cmd package install-existing --user 0 {pkg}")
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
    if ok:
        changelog.append({"module": "debloat", "package": pkg, "action": "restore", "prior_state": row["state"]})
    return {"id": pkg, "status": "restored" if ok else "failed", "detail": detail}
