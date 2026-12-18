# 2. Connect automatically over mDNS, without a fixed adb port

Status: accepted

## Context

Wireless debugging gives a new connect port on every restart, and the port also changes on its own (seen after 8 hours of uptime with no restart: the saved port was `40527`, the TV advertised `40889`). Typing the IP and port each time is the main friction in using the tool.

## Decision

q6ctl reads both ports from mDNS (`adb mdns services`):

- `_adb-tls-connect`: the connect port, used on every run
- `_adb-tls-pairing`: the pairing port, advertised only while the TV's "Pair device with pairing code" screen is open

Pairing trust survives restarts, so the usual run needs no input. When the TV has dropped trust, q6ctl waits for the pairing screen to appear on the network and asks only for the 6-digit code (or reads `Q6CTL_PAIR_CODE`).

## Alternative rejected: ADB Auto-Enable

[`mouldybread/adb-auto-enable`](https://github.com/mouldybread/adb-auto-enable) is a companion app that re-enables wireless debugging at boot on a fixed port (5555), so reconnecting never needs pairing. It was installed, tested and uninstalled:

- It only reliably re-enabled itself after a genuine restart, not after `adb reboot`.
- After a real reboot its own retry window (about 2 minutes, 3 attempts) was sometimes too short; wireless debugging could take longer to become discoverable.
- A permanently trusted fixed adb port is a larger standing attack surface than the default code-gated pairing.

mDNS discovery removes the same friction without any of these costs.
