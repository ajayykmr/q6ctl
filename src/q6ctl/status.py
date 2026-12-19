"""One read-only snapshot of the TV: the menu's header and `q6ctl status`."""

from . import adb, connect, debloat, dns, energy, launcher, tweaks, ui


def gather():
    info = connect.device_info()
    home = launcher.state()
    mode, spec = dns.current()
    rows = debloat.plan(debloat.live_inventory())
    counts = {s: sum(1 for r in rows if r["state"] == s) for s in ("done", "pending", "absent")}
    return {
        "device": info,
        "home": home,
        "dns": {"mode": mode or "default", "hostname": spec if mode == "hostname" else None},
        "energy_mode": energy.current(),
        "tweaks": tweaks.status(),
        "debloat": counts,
        "other_users": adb.other_users(),
    }


def render(s, short=False):
    d, h = s["device"], s["home"]
    dns_text = s["dns"]["hostname"] or s["dns"]["mode"]
    deb = s["debloat"]
    home_text = h["home"]
    if home_text.startswith("BOOT-LOOP"):
        home_text = ui.red(home_text)
    lines = [
        f"TV       {d['model']} ({d['codename']}), Android {d['android']}, {d['address']}",
        f"Home     {home_text}",
        f"DNS      {dns_text}",
        f"Energy   {energy.describe(s['energy_mode']) if not short else _energy_short(s['energy_mode'])}",
        f"Debloat  {deb['done']} done, {deb['pending']} pending",
    ]
    if not short:
        projectivy = ("Projectivy " + ("not installed" if not h["projectivy_installed"] else
                                       "installed, preferred Home app" if h["projectivy_preferred"] else
                                       "installed, not the preferred Home app"))
        lines.insert(2, f"         Google TV launcher {h[launcher.STOCK_LAUNCHER]}, "
                        f"its recovery screen {h[launcher.SETUP_WRAITH]}, {projectivy}")
        lines.append(f"Tweaks   {_tweaks_text(s['tweaks'])}")
        if s["other_users"]:
            # Google TV profiles. q6ctl only reads and changes the owner's apps.
            names = ", ".join(f"{u['name']} (user {u['id']})" for u in s["other_users"])
            lines.append(f"Users    owner (user 0), which q6ctl sets up; also {names}")
    return "\n".join(lines)


def _energy_short(mode):
    return energy.MODES[mode]["label"] if mode in energy.MODES else energy.describe(mode)


ANIMATION_KEYS = ("window_animation_scale", "transition_animation_scale", "animator_duration_scale")


def _tweaks_text(values):
    """Animations and screensaver in words; the setting names are in `--json`."""
    scales = {values.get(k) or "1.0" for k in ANIMATION_KEYS}  # unset means Android's 1.0
    if scales == {tweaks.TWEAKS["window_animation_scale"]["value"]}:
        animations = "animations faster (0.5x)"
    elif scales == {"1.0"}:
        animations = "animations at normal speed"
    else:
        animations = "animation scales " + ", ".join(f"{k.split('_')[0]} {values.get(k) or '1.0'}"
                                                     for k in ANIMATION_KEYS)
    screensaver = "screensaver off" if values.get("screensaver_enabled") == "0" else "screensaver on"
    return f"{animations}, {screensaver}"
