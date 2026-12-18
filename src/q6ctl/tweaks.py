"""Small, reversible settings tweaks. Each change logs the value it replaced,
so reset restores what was there, not an assumed default.

Baseline seen on the TV before any change: the three animation scales at 1.0
(animator_duration_scale unset) and screensaver_enabled = 1.
"""

from . import adb, changelog, ui

TWEAKS = {
    "window_animation_scale": {"namespace": "global", "label": "Window animation scale", "value": "0.5"},
    "transition_animation_scale": {"namespace": "global", "label": "Transition animation scale", "value": "0.5"},
    "animator_duration_scale": {"namespace": "global", "label": "Animator duration scale", "value": "0.5"},
    "screensaver_enabled": {"namespace": "secure", "label": "Screensaver off", "value": "0"},
}


def check_keys(keys):
    unknown = [k for k in keys if k not in TWEAKS]
    if unknown:
        raise ui.UsageError(f"Unknown tweak(s): {', '.join(unknown)}. Known: {', '.join(TWEAKS)}.")
    return keys


def status():
    return {key: adb.get_setting(spec["namespace"], key) for key, spec in TWEAKS.items()}


def apply(key):
    spec = TWEAKS[key]
    prior = adb.get_setting(spec["namespace"], key)
    adb.shell(f"settings put {spec['namespace']} {key} {spec['value']}")
    changelog.append({"module": "optimize", "key": key, "prior_value": prior, "new_value": spec["value"]})
    return {"key": key, "from": prior, "to": spec["value"]}


def write(key, value):
    spec = TWEAKS[key]
    if value is None:
        adb.shell(f"settings delete {spec['namespace']} {key}", check=False)
    else:
        adb.shell(f"settings put {spec['namespace']} {key} {value}")


def first_prior(key):
    """The value before q6ctl first changed this key, or (False, None) if it
    never did."""
    entries = [e for e in changelog.read_module("optimize") if e.get("key") == key]
    return (True, entries[0]["prior_value"]) if entries else (False, None)


def reset(key):
    found, prior = first_prior(key)
    if not found:
        return {"key": key, "status": "never-changed"}
    current = adb.get_setting(TWEAKS[key]["namespace"], key)
    write(key, prior)
    changelog.append({"module": "optimize", "key": key, "prior_value": current, "new_value": prior})
    return {"key": key, "status": "reset", "from": current, "to": prior}

