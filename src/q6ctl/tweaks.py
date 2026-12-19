"""Small, reversible settings tweaks. Reset writes the TV's stock values, so
it needs no record of what was there before.

Stock values, seen on the TV before any change: window and transition
animation scales 1.0, animator_duration_scale unset (Android then uses 1.0),
screensaver_enabled 1.
"""

from . import adb, ui

TWEAKS = {
    "window_animation_scale": {"namespace": "global", "label": "Window animation scale",
                               "value": "0.5", "stock": "1.0"},
    "transition_animation_scale": {"namespace": "global", "label": "Transition animation scale",
                                   "value": "0.5", "stock": "1.0"},
    "animator_duration_scale": {"namespace": "global", "label": "Animator duration scale",
                                "value": "0.5", "stock": "1.0"},
    "screensaver_enabled": {"namespace": "secure", "label": "Screensaver off", "value": "0", "stock": "1"},
}


def check_keys(keys):
    unknown = [k for k in keys if k not in TWEAKS]
    if unknown:
        raise ui.UsageError(f"Unknown tweak(s): {', '.join(unknown)}. Known: {', '.join(TWEAKS)}.")
    return keys


def status():
    return {key: adb.get_setting(spec["namespace"], key) for key, spec in TWEAKS.items()}


def is_stock(key, value):
    """Unset counts as stock: Android then uses its default, which is the stock value."""
    return value is None or value == TWEAKS[key]["stock"]


def apply(key):
    spec = TWEAKS[key]
    prior = adb.get_setting(spec["namespace"], key)
    adb.shell(f"settings put {spec['namespace']} {key} {spec['value']}")
    return {"key": key, "from": prior, "to": spec["value"]}


def reset(key):
    spec = TWEAKS[key]
    current = adb.get_setting(spec["namespace"], key)
    adb.shell(f"settings put {spec['namespace']} {key} {spec['stock']}")
    return {"key": key, "from": current, "to": spec["stock"]}
