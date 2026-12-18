# q6ctl

Set up a TCL Q6C Google TV from a PC, over adb: make [Projectivy Launcher](https://github.com/spocky/miproja1) the real Home app, remove TCL's pre-installed apps, install and update apps from GitHub releases, manage Projectivy's wallpapers, and block ads with Private DNS.

Run `q6ctl` for a menu. Every menu entry is also a command, so scripts and AI agents can do the same things without a terminal.

**Scope:** q6ctl was built and tested on one TV, a TCL Q6C (it reports model "Smart TV Pro", codename `G08`). The same TV is sold under other names in some countries, and other versions or models may behave differently. Use it on any other TV at your own risk. On a codename other than `G08`, `q6ctl launcher set` warns and asks you to confirm before going ahead.

> **Warning:** making Projectivy the Home app disables two Google TV packages. Done in the wrong order, this boot-looped the TV during development. q6ctl enforces the safe order and `q6ctl launcher restore` reverses it, and [docs/recovery.md](docs/recovery.md) has the manual steps. Read it before you start.

## What it does

| Area | Commands | Reverse with |
|---|---|---|
| Status | `status` | |
| Connection | `connect`, `connect --pair` | |
| Home launcher | `launcher set`, `launcher restore` | `launcher restore` |
| Debloat | `debloat apply [PACKAGE...] [--category C]`, `debloat restore [PACKAGE...] [--all]` | `debloat restore` (APKs stay on `/system`) |
| Apps | `apps list`, `apps install [NAME...]`, `apps update`, `apps sideload [FILE...]`, `apps uninstall [PACKAGE]` | Uninstall can't be reversed |
| Wallpapers | `wallpapers list`, `wallpapers push [FILE...]`, `wallpapers remove [NAME...]` | `wallpapers remove` |
| Projectivy settings | `projectivy backup`, `projectivy restore [FILE]` | |
| DNS ad blocking | `dns set [HOSTNAME]`, `dns off` | `dns off` |
| Tweaks | `tweaks apply [KEY...]`, `tweaks reset [KEY...]` | `tweaks reset` |

`launcher restore`, `debloat restore`, `dns off` and `wallpapers remove` read the TV's current state, so they work whether or not q6ctl made the change. `tweaks reset` puts back the values q6ctl recorded before changing them. Every change q6ctl makes, except copying a Projectivy backup to the TV, goes into a changelog; apart from `tweaks reset`, nothing reads it, so it serves as history.

Not covered: backing up other apps' data. Without root, Android only lets adb copy an app's external storage, so a general backup can't be complete.

## Requirements

- Python 3.10 or newer
- [Android platform-tools](https://developer.android.com/tools/releases/platform-tools), with `adb` on your `PATH`
- The TV and the PC on the same network
- Linux, macOS or Windows

## Install

From a clone of this repository:

```
pipx install .
```

`uv tool install .` works too.

## First run

1. On the TV, turn on Developer options: Settings > System > About > Android TV OS build, press OK seven times.
2. Turn on Settings > System > Developer options > Wireless debugging.
3. On the TV, open Wireless debugging > Pair device with pairing code.
4. Run `q6ctl`. It finds the TV on the network, waits for the pairing screen, and asks for the 6-digit code.

After that, q6ctl connects on its own: it reads the TV's address and port from the network (mDNS) every time, so there's nothing to type. Pairing survives restarts. If the TV ever stops trusting the PC, q6ctl asks for a new pairing code.

Restart the TV with the remote or the power button, not `adb reboot`: after `adb reboot` this TV stops announcing itself on the network.

## The menu

```
q6ctl
```

The menu opens with the TV's status, then the sections above. Arrows and Enter choose, Esc or Left goes back, `q` quits. Each action asks for what it needs. Before it disables, removes or changes a setting, it shows the change and asks. Afterwards it prints the same action as a command, for example:

```
Same thing as a command:  q6ctl tweaks apply --yes
```

## Adding wallpapers

Put videos (`.mp4`, `.mkv`, `.webm`, `.m4v`, `.mov`) or images (`.jpg`, `.jpeg`, `.png`, `.webp`) in the wallpapers folder ([where it is](#configuration)) and run `q6ctl wallpapers push`. Once, on the TV, point Projectivy at them: Settings > Wallpaper > Provider > Custom folder, then `/sdcard/Movies/ProjectivyWallpapers`.

Sites with free video wallpaper downloads:

| Site | Content |
|---|---|
| [MotionBGs](https://motionbgs.com/) | Games, films, anime, nature; most in 4K and 1080p MP4 |
| [MoeWalls](https://moewalls.com/) | Anime, games, films; filter by resolution. Lookalike domains such as moewalls.org are different sites |
| [DesktopHut](https://www.desktophut.com/) | A large mixed collection, including reposts of Wallpaper Engine videos |
| [Pexels Videos](https://www.pexels.com/videos/) | Stock footage of nature and cities, free to use without credit under the [Pexels license](https://www.pexels.com/license/) |

Most wallpapers on the first three are fan-made or taken from games and films, so keep them for personal use. 4K video decodes the whole time it's on screen; if the launcher feels slow, use the 1080p version.

## Scripts and AI agents

Every menu action is also a command. Without a terminal, q6ctl never prompts: missing input exits with code 2 and names the flag to pass. Changes that disable, remove or change settings need `--yes`, `--dry-run` previews them, and `--json` prints results as JSON. `q6ctl --help` and `q6ctl <command> --help` have the details, including exit codes.

Pairing without a terminal: open the pairing screen on the TV, then pass the code in `Q6CTL_PAIR_CODE` or on stdin. The code is never a command-line argument, so it stays out of shell history.

```
Q6CTL_PAIR_CODE=123456 q6ctl connect --pair
```

Examples:

```
q6ctl status --json
q6ctl launcher set --dry-run
q6ctl launcher set --yes
q6ctl debloat apply --yes
q6ctl debloat restore --all --yes
q6ctl apps install SmartTube "TV Bro"
q6ctl apps update
q6ctl wallpapers push
q6ctl dns set dns.adguard.com --yes
```

## Configuration

| Setting | Flag | Environment variable | `config.json` key | Default |
|---|---|---|---|---|
| TV to use | `--device` | `Q6CTL_DEVICE` | | Found over mDNS |
| Wallpapers folder | `--dir` | `Q6CTL_WALLPAPERS_DIR` | `wallpapers_dir` | `<data folder>/wallpapers` |
| APK folder | `--dir` | `Q6CTL_APK_DIR` | `apk_dir` | `<data folder>/apk` |

A flag wins over the environment variable, which wins over `config.json`. `GITHUB_TOKEN`, if set, is sent to the GitHub API to raise its rate limit for `apps install` and `apps update`. `NO_COLOR` or `--no-color` turns off colors.

Folders:

| OS | Config, changelog, data |
|---|---|
| Linux | `~/.config/q6ctl`, `~/.local/state/q6ctl`, `~/.local/share/q6ctl` |
| macOS | `~/Library/Application Support/q6ctl` |
| Windows | `%LOCALAPPDATA%\q6ctl` |

### Adding apps

The app catalog is in [`src/q6ctl/data/apps.json`](src/q6ctl/data/apps.json). To add your own, create `apps.json` in the config folder with the same shape. An entry with the same `name` as a bundled one replaces it.

```json
{
  "apps": [
    {
      "name": "Example App",
      "repo": "owner/project",
      "package": "com.example.app",
      "asset_prefer": "optional-part-of-the-file-name"
    }
  ]
}
```

q6ctl picks the release file that matches the TV's CPU (32-bit ARM), so `asset_prefer` is only needed when a release has several builds for the same CPU.

## Documentation

- [docs/recovery.md](docs/recovery.md): getting the stock launcher back by hand
- [docs/decisions/](docs/decisions/): why the launcher is replaced this way, every alternative tried, and why q6ctl connects over mDNS
- [docs/device-notes.md](docs/device-notes.md): adb and package-manager quirks on this TV

## Development

```
python -m venv .venv
.venv/bin/pip install -e .
.venv/bin/python -m unittest discover -s tests
```

The tests need no TV. They cover the launcher's disable and enable ordering (including partial failures), the preferred-Home check, the release-file picker, debloat restore, the DNS auto-revert, and the command-line contract.

## License

[MIT](LICENSE)
