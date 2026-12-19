"""Find the TV and connect to it, with as little typing as possible.

Android's Wireless debugging advertises two services over mDNS:
  _adb-tls-connect  the port every adb command uses (changes on each restart,
                    and sometimes on its own)
  _adb-tls-pairing  the one-time pairing port, only while the TV's "Pair device
                    with pairing code" screen is open
So the IP and both ports are discovered, never typed. Pairing trust survives
restarts, so the pairing code is needed only when the TV has dropped trust.

Note: `adb reboot` left this TV unable to advertise over mDNS. Restart it from
its Settings or with the remote instead.

In a terminal, a TV that can't be found yet gets the steps to turn on Wireless
debugging, and q6ctl waits for it.
"""

import os
import re
import time

from . import adb, ui

PAIR_STEPS = (
    "The TV doesn't trust this PC yet. On the TV, open:\n"
    "  Settings > System > Developer options > Wireless debugging\n"
    "  > Pair device with pairing code\n"
    "and keep that screen open."
)

SETUP_STEPS = (
    "No TV found on the network yet. On the TV:\n"
    "  1. Open Settings > System > Developer options > Wireless debugging, turn it on,\n"
    "     and allow it on this network if the TV asks.\n"
    "  2. No Developer options? Open Settings > System > About, select\n"
    "     Android TV OS build seven times, then do step 1.\n"
    "Also check that this PC is on the same network as the TV.\n"
    "Worked before? In the Low energy mode the TV drops Wi-Fi in standby, and Android\n"
    "then turns Wireless debugging off: switch it back on (step 1). No pairing needed."
)

# How long to wait, in a terminal, while the steps above are followed.
SETUP_WAIT = 300

NOT_FOUND = (
    "No TV found on the network. Check that:\n"
    "  - the TV is on, and Settings > System > Developer options > Wireless debugging is on\n"
    "    (no Developer options: Settings > System > About, select Android TV OS build seven times)\n"
    "  - this PC is on the same network as the TV\n"
    "  - after standby in the Low energy mode, Wireless debugging is off: switch it back on\n"
    "Then run `q6ctl connect` again. If it still isn't found:\n"
    "  - `adb mdns check` shows whether mDNS discovery works on this PC\n"
    "  - after `adb reboot` this TV stops advertising; restart it with the remote instead\n"
    "  - pass the address shown under Wireless debugging: `q6ctl --device <ip>:<port> connect`"
)


def mdns_tvs():
    """[{host, name, connect_port?, pairing_port?}] from `adb mdns services`."""
    result = adb.run(["mdns", "services"], check=False, timeout=15)
    tvs = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 3 or ":" not in parts[-1]:
            continue
        name, kind, hostport = parts[0], parts[1], parts[-1]
        host, _, port = hostport.rpartition(":")
        tv = tvs.setdefault(host, {"host": host, "name": name})
        if "_adb-tls-connect" in kind:
            tv["connect_port"] = port
            tv["name"] = name
        elif "_adb-tls-pairing" in kind:
            tv["pairing_port"] = port
    return [tv for tv in tvs.values() if "connect_port" in tv or "pairing_port" in tv]


def _adb_connect(host, port):
    result = adb.run(["connect", f"{host}:{port}"], check=False, timeout=15)
    out = adb.output(result).lower()
    ok = result.returncode == 0 and "connected to" in out and "failed" not in out
    return ok, adb.output(result)


def _use(serial):
    # A fresh `adb connect` can take a moment to report `device`.
    for _ in range(5):
        if adb.get_state(serial) == "device":
            break
        time.sleep(1)
    else:
        raise adb.AdbError(f"{serial} is attached but not ready (state: {adb.get_state(serial) or 'unknown'}).")
    adb.use(serial)
    ui.debug(f"using {serial}")
    return serial


def _dedupe(serials):
    """adb can list one TV twice: as ip:port and under its mDNS service name.
    Keep one serial per hardware serial number, preferring ip:port.

    ro.serialno, not `adb get-serialno`: on this TV get-serialno echoes back the
    transport name it was asked with, so two names never compared equal."""
    if len(serials) < 2:
        return serials
    by_hw = {}
    for s in sorted(serials, key=lambda s: "._tcp" in s):
        hw = adb.run(["-s", s, "shell", "getprop ro.serialno"], check=False, timeout=10).stdout.strip() or s
        by_hw.setdefault(hw, s)
    return list(by_hw.values())


def _pick_tv(tvs, want_host=None):
    if want_host:
        match = [tv for tv in tvs if tv["host"] == want_host]
        return match[0] if match else None
    if not tvs:
        return None
    if len(tvs) == 1:
        return tvs[0]
    return ui.select(
        "Several TVs found. Which one?",
        [(f"{tv['host']}  ({tv['name']})", tv) for tv in tvs],
        flag="--device <ip>", what="Choosing a TV",
    )


def ensure(device=None, guide=True):
    """Connect if needed and return the serial in use. Raises on failure.
    guide: in a terminal, show the setup steps and wait if no TV is found."""
    if adb._serial:
        if adb.get_state(adb._serial) == "device":
            return adb._serial
        adb.use(None)
    device = device or os.environ.get("Q6CTL_DEVICE")
    attached = adb.attached_serials()

    if device:
        if device in attached:
            return _use(device)
        host, _, port = device.partition(":")
        same_host = [s for s in attached if not port and s.split(":")[0] == host]
        if same_host:
            return _use(same_host[0])
        if port:
            ok, msg = _adb_connect(host, port)
            if ok:
                return _use(device)
            ui.debug(msg)
        return _connect_over_network(want_host=host, guide=guide)

    attached = _dedupe(attached)
    if attached:
        return _use_attached(attached)
    return _connect_over_network(guide=guide)


def _use_attached(attached):
    if len(attached) == 1:
        return _use(attached[0])
    chosen = ui.select("Several devices are connected. Which one?",
                       [(s, s) for s in attached],
                       flag="--device SERIAL", what="Choosing a device")
    return _use(chosen)


# adb's mDNS discovery runs in its server and can take a few seconds to list
# the TV, notably just after the server starts. Meanwhile adb may also connect
# to the TV on its own, under its mDNS service name.
DISCOVERY_WAIT = 10


def _connect_over_network(want_host=None, guide=True):
    ui.info("Looking for the TV on the network...")
    deadline = time.monotonic() + DISCOVERY_WAIT
    guiding = False
    while True:
        tv = _pick_tv(mdns_tvs(), want_host)
        if tv is not None:
            break
        attached = [] if want_host else _dedupe(adb.attached_serials())
        if attached:
            return _use_attached(attached)
        if time.monotonic() >= deadline:
            if guide and not guiding and ui.interactive():
                guiding = True
                ui.info(SETUP_STEPS)
                ui.info(f"Waiting for the TV (up to {SETUP_WAIT // 60} minutes)...")
                deadline = time.monotonic() + SETUP_WAIT
                continue
            raise ui.Failure(NOT_FOUND)
        ui.pause(2)

    if "connect_port" in tv:
        ok, msg = _adb_connect(tv["host"], tv["connect_port"])
        if ok:
            ui.info(f"Connected to {tv['host']}:{tv['connect_port']}.")
            return _use(f"{tv['host']}:{tv['connect_port']}")
        ui.debug(msg)
    return pair(tv["host"])


def _wait_for(host, key, timeout):
    deadline = time.monotonic() + timeout
    while True:
        for tv in mdns_tvs():
            if tv["host"] == host and key in tv:
                return tv[key]
        if time.monotonic() >= deadline:
            return None
        ui.pause(2)


def pair(host=None, code=None):
    """Pair with the TV, then connect. The code comes from `code`, then
    Q6CTL_PAIR_CODE, then a hidden prompt. Never a command-line flag."""
    code = code or os.environ.get("Q6CTL_PAIR_CODE")
    if not code and not ui.interactive():
        raise ui.UsageError(
            PAIR_STEPS + "\nThen pass the 6-digit code it shows: "
            "`Q6CTL_PAIR_CODE=<code> q6ctl connect --pair`, or pipe it to `q6ctl connect --pair`."
        )
    if host is None:
        tv = _pick_tv(mdns_tvs())
        if tv is None:
            raise ui.Failure(NOT_FOUND)
        host = tv["host"]

    ui.info(PAIR_STEPS)
    ui.info(f"Waiting for the pairing screen on {host}...")
    pairing_port = _wait_for(host, "pairing_port", timeout=180 if ui.interactive() else 60)
    if not pairing_port:
        raise ui.Failure("The TV's pairing screen didn't appear on the network. Open it and try again.")

    if not code:
        code = ui.secret("Pairing code shown on the TV:", flag="Q6CTL_PAIR_CODE", what="The pairing code")
    result = adb.run(["pair", f"{host}:{pairing_port}", code], check=False, timeout=20)
    if result.returncode != 0 or "Successfully paired" not in result.stdout:
        raise ui.Failure(f"Pairing failed: {adb.output(result)}\n"
                         "The code may have expired. Open the pairing screen again for a new one.")
    ui.info("Paired.")

    connect_port = _wait_for(host, "connect_port", timeout=20)
    if not connect_port:
        raise ui.Failure("Paired, but the TV isn't advertising its connect port. Run `q6ctl connect` again.")
    ok, msg = _adb_connect(host, connect_port)
    if not ok:
        raise ui.Failure(f"Paired, but connecting failed: {msg}")
    ui.info(f"Connected to {host}:{connect_port}.")
    return _use(f"{host}:{connect_port}")


def address(serial):
    """The TV's IP, for display. adb may name the TV after its mDNS service
    (adb-<id>._adb-tls-connect._tcp) instead of ip:port, so ask the TV."""
    if "._tcp" not in serial:
        return serial.rpartition(":")[0] or serial
    route = adb.shell("ip route", check=False).stdout
    match = re.search(r"\bsrc (\S+)", route)
    return match.group(1) if match else serial


# These don't change while the TV is connected, and the menu reads them after
# every action. Kept in memory only, per serial.
_INFO = {}


def device_info():
    serial = adb.serial()
    if serial not in _INFO:
        _INFO[serial] = {
            "model": adb.get_prop("ro.product.model"),
            "codename": adb.get_prop("ro.product.device"),
            "android": adb.get_prop("ro.build.version.release"),
            "abi": adb.get_prop("ro.product.cpu.abi"),
            "address": address(serial),
        }
    return {"serial": serial, **_INFO[serial]}
