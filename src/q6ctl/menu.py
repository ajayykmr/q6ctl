"""The interactive menu: `q6ctl` with no arguments, in a terminal.

Every entry runs the same command a script would run (and the command fills in
anything missing by asking). Afterwards the menu prints that command, so the
commands can be learned, or handed to an agent, without memorising them.

Keys: arrows and Enter; Esc or Left goes back; q quits; Ctrl-C exits.
"""

import sys

from . import cli, connect, status, ui

SECTIONS = [
    ("Status", "Everything q6ctl knows about the TV", [
        ("Show full status", ["status"]),
    ]),
    ("Connection", "Find the TV, or pair again", [
        ("Connect or reconnect", ["connect"]),
        ("Pair again (the TV no longer trusts this PC)", ["connect", "--pair"]),
    ]),
    ("Home launcher", "Projectivy as the Home app", [
        ("Make Projectivy the Home app", ["launcher", "set"]),
        ("Restore the Google TV home screen", ["launcher", "restore"]),
    ]),
    ("Debloat", "Disable or remove TCL's pre-installed apps", [
        ("Review and apply", ["debloat", "apply"]),
        ("Restore disabled or removed apps", ["debloat", "restore"]),
    ]),
    ("Apps", "Install, update, sideload, uninstall", [
        ("List apps", ["apps", "list"]),
        ("Install apps", ["apps", "install"]),
        ("Update all installed apps", ["apps", "update"]),
        ("Install APK files from the APK folder", ["apps", "sideload"]),
        ("Uninstall an app", ["apps", "uninstall"]),
    ]),
    ("Wallpapers", "Projectivy's video and image wallpapers", [
        ("Compare folder and TV", ["wallpapers", "list"]),
        ("Push new wallpapers to the TV", ["wallpapers", "push"]),
        ("Remove wallpapers from the TV", ["wallpapers", "remove"]),
    ]),
    ("Projectivy settings", "Back up and restore the launcher's settings", [
        ("Pull settings backups from the TV", ["projectivy", "backup"]),
        ("Copy a backup to the TV for import", ["projectivy", "restore"]),
    ]),
    ("DNS ad blocking", "Private DNS (DNS-over-TLS)", [
        ("Turn on or change provider", ["dns", "set"]),
        ("Turn off", ["dns", "off"]),
    ]),
    ("Tweaks", "Faster animations, screensaver off", [
        ("Apply tweaks", ["tweaks", "apply"]),
        ("Reset tweaks to original values", ["tweaks", "reset"]),
    ]),
]


def _header(device):
    try:
        connect.ensure(device)
        return status.render(status.gather(), short=True)
    except ui.Q6Error as e:
        first = str(e).splitlines()[0]
        return ui.yellow(f"Not connected: {first}", sys.stderr) + "\nChoose Connection to try again."


def _run_action(parser, argv, device):
    ui.confirmed = False
    args = parser.parse_args(argv)
    args.device = device
    code = cli.run(args)
    if code == 0:
        print(ui.dim(f"\nSame thing as a command:  {cli.equivalent(args)}", sys.stderr), file=sys.stderr)
    ui.pause()


def run(parser, device=None):
    print(ui.bold("q6ctl", sys.stderr) + ui.dim("  TCL Q6C setup", sys.stderr), file=sys.stderr)
    header = _header(device)
    section_choices = [(f"{name:20} {desc}", i) for i, (name, desc, _) in enumerate(SECTIONS)]
    section_choices.append(("Quit", ui.QUIT))
    last_section = None
    while True:
        print("\n" + header + "\n", file=sys.stderr)
        picked = ui.select("Menu", section_choices, flag="COMMAND", navigation=True, default=last_section)
        if picked in (ui.QUIT, ui.BACK):
            return 0
        last_section = picked
        name, _, actions = SECTIONS[picked]
        if len(actions) == 1:
            _run_action(parser, actions[0][1], device)
            header = _header(device)
            continue
        choices = [(label, argv) for label, argv in actions] + [("Back", ui.BACK)]
        while True:
            action = ui.select(name, choices, flag="COMMAND", navigation=True)
            if action is ui.BACK:
                break
            if action is ui.QUIT:
                return 0
            _run_action(parser, action, device)
            header = _header(device)
            print("\n" + header + "\n", file=sys.stderr)
