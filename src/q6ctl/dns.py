"""Device-wide ad blocking through Android's Private DNS (DNS-over-TLS). No app
needed. The previous values are logged before anything changes, so the
changelog shows what to put back.

Two checks guard against a TV with no working DNS:
  - before: a TLS handshake with the hostname on port 853 from this PC
    (DNS-over-TLS's port; a network that blocks it would break Private DNS)
  - after: the TV resolves a well-known name. If it can't, the change is
    reverted at once.
"""

import socket
import ssl
import time

from . import adb, changelog, paths, ui

PROBE_NAME = "connectivitycheck.gstatic.com"


def providers():
    return paths.bundled_json("dns_providers.json")


def default_hostname():
    data = providers()
    return data["providers"][data["default"]]["hostname"]


def current():
    return adb.get_setting("global", "private_dns_mode"), adb.get_setting("global", "private_dns_specifier")


def check_hostname(hostname):
    """A DoT hostname is a plain DNS name. Anything else must not reach the TV's
    shell."""
    import re

    hostname = (hostname or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?", hostname) or ".." in hostname:
        raise ui.UsageError(f"{hostname!r} is not a valid hostname, expected something like 'dns.adguard.com'.")
    return hostname


def probe_dot(hostname, timeout=5):
    """TLS handshake with hostname:853 from this PC. Returns (ok, detail)."""
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((hostname, 853), timeout=timeout) as sock, \
                ctx.wrap_socket(sock, server_hostname=hostname) as tls:
            return True, f"{hostname}:853 answered ({tls.version()})"
    except (OSError, ssl.SSLError) as e:
        return False, f"{hostname}:853: {e}"


def tv_resolves(attempts=6, delay=2):
    """Whether the TV can resolve a name. ping exits 2 (iputils) or prints
    'unknown host' when resolution fails; exit 1 only means no reply, which
    still proves the name resolved."""
    for _ in range(attempts):
        result = adb.shell(f"ping -c 1 -W 2 {PROBE_NAME}", check=False, timeout=15)
        text = adb.output(result).lower()
        failed = result.returncode == 2 or "unknown host" in text or "not known" in text
        if not failed:
            return True
        time.sleep(delay)
    return False


def _write(mode, specifier):
    if mode is None:
        adb.shell("settings delete global private_dns_mode", check=False)
    else:
        adb.shell(f"settings put global private_dns_mode {mode}")
    if specifier is None:
        adb.shell("settings delete global private_dns_specifier", check=False)
    else:
        adb.shell(f"settings put global private_dns_specifier {check_hostname(specifier)}")


def enable(hostname):
    hostname = check_hostname(hostname)
    ok, detail = probe_dot(hostname)
    if not ok:
        raise ui.Failure(f"DNS-over-TLS check failed, nothing changed: {detail}")
    ui.debug(detail)

    prior_mode, prior_spec = current()
    # Log BEFORE changing anything: if the second write fails, the changelog
    # still has the values to restore.
    logged = changelog.append({
        "module": "dns_adblock",
        "prior_mode": prior_mode,
        "prior_specifier": prior_spec,
        "new_hostname": hostname,
    })
    adb.shell("settings put global private_dns_mode hostname")
    adb.shell(f"settings put global private_dns_specifier {hostname}")

    ui.info("Checking the TV can still resolve names...")
    if not tv_resolves():
        _write(prior_mode, prior_spec)
        changelog.append({"module": "dns_adblock", "action": "auto-revert", "reverts": logged["timestamp"],
                          "failed_hostname": hostname, "restored_mode": prior_mode,
                          "restored_specifier": prior_spec})
        raise ui.Failure(f"The TV couldn't resolve {PROBE_NAME} through {hostname}, "
                         "so the previous DNS setting was put back.")
    return {"mode": "hostname", "hostname": hostname, "prior_mode": prior_mode,
            "prior_hostname": prior_spec}


def disable():
    """Back to Android's default (automatic). Logs the values it replaced."""
    prior_mode, prior_spec = current()
    changelog.append({
        "module": "dns_adblock",
        "prior_mode": prior_mode,
        "prior_specifier": prior_spec,
        "new_hostname": None,
    })
    _write(None, None)
    return {"mode": "default", "prior_mode": prior_mode, "prior_hostname": prior_spec}

