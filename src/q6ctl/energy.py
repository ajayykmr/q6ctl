"""The TV's Energy mode (Settings > System > Power & Energy > Energy modes):
what stays on the network while the TV is in standby.

adb has no command for it. TV Settings' energy mode provider sets it the same
way its own screen does, and adb's shell user holds the permission it checks
(MANAGE_LOW_POWER_STANDBY). The current mode is read from `dumpsys power`,
which changes nothing.

In Low, Wi-Fi goes off in standby, and Android then turns Wireless debugging
off. Nothing turns it back on by itself: after the TV wakes, switch it on in
Developer options. Optimized keeps the network up, so Wireless debugging
survives standby and the TV wakes over Wake-on-LAN, at some power cost.
"""

import re

from . import adb, ui

URI = "content://com.android.tv.settings.device.eco.energymodes"

MODES = {
    "low": {"id": "low_energy_use", "label": "Low",
            "info": "network off in standby; Wireless debugging turns off then",
            "standby": "network off", "debugging": "off: switch it on from the TV"},
    "optimized": {"id": "moderate_energy_use", "label": "Optimized",
                  "info": "networked standby: Cast and Wake-on-LAN wake the TV, Wireless debugging stays on",
                  "standby": "network on: Cast and Wake-on-LAN wake the TV", "debugging": "stays on"},
    "increased": {"id": "high_energy_use", "label": "Increased",
                  "info": "always connected: network features keep running in standby",
                  "standby": "always connected", "debugging": "stays on"},
}


def current():
    """The mode's name (a MODES key), "off" when low power standby is off, or
    the TV's own identifier for a mode q6ctl doesn't know."""
    if adb.get_setting("global", "low_power_standby_enabled") == "0":
        return "off"
    out = adb.shell("dumpsys power | grep mIdentifier=", check=False, timeout=20).stdout
    m = re.search(r"mIdentifier=(\S+)", out)
    if not m:
        return None
    return next((name for name, spec in MODES.items() if spec["id"] == m.group(1)), m.group(1))


def describe(mode):
    if mode in MODES:
        return f"{MODES[mode]['label']} ({MODES[mode]['info']})"
    if mode == "off":
        return "low power standby off (network stays on in standby)"
    return mode or "unknown"


def check_mode(mode):
    if mode not in MODES:
        raise ui.UsageError(f"Unknown energy mode {mode!r}. Known: {', '.join(MODES)}.")
    return mode


def set_mode(mode):
    """Set it through TV Settings, then read it back."""
    prior = current()
    result = adb.shell(f"content call --uri {URI} --method setEnergyMode --arg {MODES[check_mode(mode)]['id']}",
                       check=False, timeout=20)
    text = adb.output(result)
    if result.returncode != 0 or "Exception" in text:
        raise ui.Failure(f"TV Settings refused the energy mode change: {text.strip() or result.returncode}")
    now = current()
    if now != mode:
        raise ui.Failure(f"The energy mode is {describe(now)}, not {MODES[mode]['label']}, after the change.")
    return {"mode": mode, "id": MODES[mode]["id"], "prior": prior}
