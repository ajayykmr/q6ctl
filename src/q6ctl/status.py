"""One read-only snapshot of the TV: the menu's header and `q6ctl status`."""

from . import connect, debloat, dns, launcher, tweaks, ui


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
        "tweaks": tweaks.status(),
        "debloat": counts,
    }


def render(s, short=False):
    d, h = s["device"], s["home"]
    dns_text = s["dns"]["hostname"] or s["dns"]["mode"]
    deb = s["debloat"]
    home_text = h["home"]
    if home_text.startswith("BOOT-LOOP"):
        home_text = ui.red(home_text)
    lines = [
        f"TV       {d['model']} ({d['codename']}), Android {d['android']}, {d['serial']}",
        f"Home     {home_text}",
        f"DNS      {dns_text}",
        f"Debloat  {deb['done']} done, {deb['pending']} pending",
    ]
    if not short:
        lines.insert(2, f"         launcherx {h[launcher.STOCK_LAUNCHER]}, setupwraith {h[launcher.SETUP_WRAITH]}, "
                        f"Projectivy {'installed' if h['projectivy_installed'] else 'not installed'}"
                        f"{', preferred Home' if h['projectivy_preferred'] else ''}")
        tw = ", ".join(f"{k}={v if v is not None else 'default'}" for k, v in s["tweaks"].items())
        lines.append(f"Tweaks   {tw}")
    return "\n".join(lines)
