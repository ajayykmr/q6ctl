"""Make Projectivy Launcher the real Home app by disabling both stock Home
packages. troubleshooting.md explains why, lists what else was tried and why it
failed, and has the steps to get the stock launcher back by hand.

Order is safety-critical in both directions: setupwraith goes down first and
comes back last. Leaving setupwraith enabled while launcherx is disabled makes
its broken RecoveryActivity the top Home candidate, which boot-loops this TV.
"""

from . import adb, ui

PACKAGE = "com.spocky.projengmenu"
HOME_ACTIVITY = f"{PACKAGE}/{PACKAGE}.ui.home.MainActivity"
STOCK_LAUNCHER = "com.google.android.apps.tv.launcherx"
SETUP_WRAITH = "com.google.android.tungsten.setupwraith"

# The boot-loop behaviour was mapped on this codename only.
SUPPORTED_CODENAME = "G08"

# Disable in this order; enable in the reverse.
_DISABLE_ORDER = [SETUP_WRAITH, STOCK_LAUNCHER]
_ENABLE_ORDER = list(reversed(_DISABLE_ORDER))

REVERT_COMMAND = " && ".join(f"adb shell pm enable --user 0 {p}" for p in _ENABLE_ORDER)


class HomeNotReadyError(ui.Failure):
    pass


def model_warning():
    """None on the tested model; otherwise the risk to show before asking."""
    codename = adb.get_prop("ro.product.device")
    if codename == SUPPORTED_CODENAME:
        return None
    return (f"Warning: this TV reports codename {codename!r}, not {SUPPORTED_CODENAME!r} (TCL Q6C), "
            "the only model q6ctl was tested on. Disabling the stock launcher boot-looped the Q6C "
            "when done in the wrong order, and other models may fail in ways q6ctl doesn't know "
            "about. Go ahead only at your own risk; troubleshooting.md in q6ctl's repository has the way back.")


def state():
    """Facts about where Home goes. Read-only."""
    disabled = set(adb.pm_list_packages("-d"))
    installed = set(adb.pm_list_packages())
    projectivy = PACKAGE in installed
    preferred = projectivy and adb.is_preferred_home_activity(PACKAGE)
    lx = "disabled" if STOCK_LAUNCHER in disabled else "enabled"
    sw = "disabled" if SETUP_WRAITH in disabled else "enabled"
    if lx == "disabled" and sw == "enabled":
        home = "BOOT-LOOP RISK: setupwraith enabled while launcherx is disabled. Run `q6ctl launcher restore` now."
    elif lx == "enabled":
        home = "Google TV (stock launcher)"
    elif preferred:
        home = "Projectivy"
    else:
        home = "Projectivy is not the preferred Home app (Android falls back to Settings)"
    return {
        "home": home,
        "projectivy_installed": projectivy,
        "projectivy_preferred": preferred,
        STOCK_LAUNCHER: lx,
        SETUP_WRAITH: sw,
    }


def ensure_home():
    """Register Projectivy as preferred Home. Necessary but not sufficient on
    Google TV: the preference is ignored entirely while launcherx is enabled."""
    adb.shell(f"cmd package set-home-activity --user 0 {HOME_ACTIVITY}", check=False)
    return adb.is_preferred_home_activity(PACKAGE)


def disable_stock_launcher(force=False):
    """Disable (never uninstall) both stock Home packages so Projectivy becomes
    the genuine Home app, surviving cold boots.

    Refuses unless Projectivy is already the preferred Home app; pass force=True
    only to deliberately override. Rolls back if the second step fails.

    Costs: the remote's cog button and Google TV's Quick Settings panel stop
    working (both open launcherx's panel; the ≡ button's TCL panel still works),
    and notifications can't be opened, TV update notices included."""
    if not force and not adb.is_preferred_home_activity(PACKAGE):
        raise HomeNotReadyError(
            f"{PACKAGE} is not confirmed as the preferred Home app, so the stock "
            "launcher stays enabled. Is Projectivy installed (`q6ctl apps install Projectivy`)?"
        )

    details = {}
    disabled = []
    for package in _DISABLE_ORDER:
        result = adb.shell(f"pm disable-user --user 0 {package}", check=False)
        details[package] = adb.output(result)
        if result.returncode != 0 or "Failure" in details[package]:
            # Undo only what THIS call disabled. Blanket-enabling both would
            # silently revert a working setup if the very first command failed
            # for a transient reason.
            rollback = _enable(disabled) if disabled else {"status": "nothing-to-undo"}
            return {
                "status": "failed",
                "detail": details,
                "rolled_back": rollback,
                "revert_command": REVERT_COMMAND,
            }
        disabled.append(package)

    return {"status": "disabled", "detail": details, "revert_command": REVERT_COMMAND}


def _enable(packages):
    """Enable `packages` in mirror order, STOPPING at the first failure.

    Carrying on past a failed launcherx enable to then succeed at setupwraith
    would leave setupwraith enabled with launcherx still disabled: the boot-loop
    state this ordering exists to avoid. Better to halt and report."""
    ordered = [p for p in _ENABLE_ORDER if p in packages]
    details = {}
    for package in ordered:
        result = adb.shell(f"pm enable --user 0 {package}", check=False)
        details[package] = adb.output(result)
        if result.returncode != 0:
            return {
                "status": "failed",
                "detail": details,
                "note": (f"{package} could not be enabled. Stopped here rather than "
                         "continuing, which could leave the TV in the boot-loop "
                         f"state. Finish by hand: {REVERT_COMMAND}"),
            }
    return {"status": "enabled", "detail": details}


def enable_stock_launcher():
    """Revert disable_stock_launcher(). Safe to call when nothing was disabled
    (`pm enable` on an enabled package is a no-op)."""
    return _enable(_ENABLE_ORDER)
