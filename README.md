# q6ctl

Set up a TCL Q6C Google TV from a PC, over adb: make [Projectivy Launcher](https://github.com/spocky/miproja1) the real Home app, turn off TCL's pre-installed apps, keep a list of your apps and install them from GitHub releases or the Play Store, manage Projectivy's wallpapers, copy apps' own backups, and block ads with Private DNS.

Run `q6ctl` for a menu. Every menu action is also a command, so scripts and AI agents can do the same without a terminal.

**Scope:** built and tested on one TV, a TCL Q6C (model "Smart TV Pro", codename `G08`). The same TV is sold under other names in some countries; other versions or models may behave differently, so use it on them at your own risk. On a codename other than `G08`, `q6ctl launcher set` warns and asks before going ahead.

> **Warning:** `q6ctl launcher set` makes Projectivy the Home app by disabling two Google TV packages: the launcher and its recovery screen. Disabling them in the wrong order boot-looped this TV during development. q6ctl always uses the safe order, and `q6ctl launcher restore` turns both back on. Before you start, read [troubleshooting.md](troubleshooting.md): it explains the method and how to recover the TV by hand.

## What it does

| Area | Commands | Undo with |
|---|---|---|
| Status | `status` | |
| Connection | `connect`, `connect --pair` | |
| Home launcher | `launcher set`, `launcher restore` | `launcher restore` |
| Debloat | `debloat apply [PACKAGE...] [--category C]`, `debloat restore [PACKAGE...] [--all]` | `debloat restore` (APKs stay on `/system`) |
| Apps | `apps list`, `apps sync`, `apps install [NAME...]`, `apps update`, `apps add [PACKAGE...] [--all]`, `apps drop [NAME...]`, `apps sideload [FILE...]`, `apps uninstall [PACKAGE]` | `apps drop` undoes `apps add`; `apps uninstall` can't be undone |
| Wallpapers | `wallpapers list`, `wallpapers sync`, `wallpapers push [FILE...]`, `wallpapers pull [NAME...]`, `wallpapers remove [NAME...]` | `wallpapers remove` |
| App backups | `backups list [--all]`, `backups pull [APP...] [--all]`, `backups push APP [BACKUP]` | |
| DNS ad blocking | `dns set [HOSTNAME]`, `dns off` | `dns off` |
| Energy mode | `energy set [low\|optimized\|increased]` | `energy set low` (the TV's default) |
| Tweaks | `tweaks apply [KEY...]`, `tweaks reset [KEY...]` | `tweaks reset` (the TV's stock values) |

q6ctl keeps no record of its own: every command reads what it needs from the TV, and finds the TV on the network each time. So the undo commands work whether or not q6ctl made the change.

## Requirements

- [uv](https://docs.astral.sh/uv/), which installs a suitable Python on its own
- `adb`: if it isn't on your `PATH`, q6ctl offers to download Google's [platform-tools](https://developer.android.com/tools/releases/platform-tools) into its [cache folder](#folders)
- The TV and the PC on the same network
- Linux, macOS or Windows

## Setup

From a clone of this repository:

```
uv tool install -e .
```

This puts `q6ctl` on your `PATH`, running the code in this clone, so edits and `git pull` take effect without reinstalling. Rerun it when a pull changes the dependencies in `pyproject.toml`; until then, q6ctl stops with a message naming the missing module.

Run the tests (no TV needed):

```
uv run python -m unittest discover -s tests
```

## Use

```
q6ctl
```

This works on a new or reset TV too: q6ctl checks what each action needs and walks you through it. If it can't find the TV, it shows how to turn on Wireless debugging and waits; if the TV doesn't trust this PC yet, it asks for the pairing code shown on the TV; `launcher set` offers to install Projectivy first. After pairing, it finds the TV on its own.

In the Low energy mode (the TV's default), the TV drops Wi-Fi in standby, and Android turns Wireless debugging off. Nothing turns it back on, so after the TV wakes, switch it on again in Developer options (no new pairing needed). `energy set optimized` keeps the network up in standby, at some power cost.

The menu is one screen: the TV's status at the top, the areas on the left, the chosen area's live table on the right, and results at the bottom.

- `1` to `9` or the arrows pick an area; Tab moves between the areas and the table.
- Single-letter keys act on the table; the bottom line lists them. A key acts on the marked rows, or with none marked, on the current row (or every row shown, for bulk keys). The line above the table says which.
- `s` does the area's whole job in one key, whatever is marked or shown: Sync in Apps, Sync both ways in Wallpapers, Debloat all, Tweak all.
- Enter uses the current row where that makes sense: picking a DNS provider or energy mode, or opening a wallpaper on this PC.
- Space marks a row, Ctrl+A marks or unmarks every row, `/` filters the rows, and Esc clears the filter, then the marks, cancels a question, or stops a wait for the TV.
- Ctrl+R reads the TV again, Ctrl+P finds any action by name, `L` makes the results taller, `q` or Ctrl+C quits.

Before a change that needs `--yes` as a command, the menu shows the change and asks. Afterwards it shows the same action as a command:

```
Same thing as a command:  q6ctl tweaks apply --yes
```

## App backups

Some apps back up their own settings from their own menu on the TV. q6ctl copies each app's latest backup to `data/backups/` on this PC (`backups pull`, or `b` in the Backups area) and back to the TV for the app to import (`backups push`, or `r`). `--all`, or `o` in the menu, includes the older backups. Making and importing a backup always happens in the app:

| App | Its backup holds | Make one on the TV | Import it on the TV |
|---|---|---|---|
| Projectivy | All its settings | Nothing to do: it backs up on its own after changes. To keep a specific state: Settings > Backup & Restore > Export settings, saved anywhere | Settings > Backup & Restore > Import settings, then pick the file in Download |
| SmartTube | All its settings, **including your YouTube sign-in**: keep the copy private | Settings > Backup/Restore > Local backup > Backup app data (allow All files access if asked) | Same place > Restore app data |
| TV Bro | Bookmarks only | Bookmarks > ⋮ > Export bookmarks | Bookmarks > ⋮ > Import bookmarks > Other files |

SmartTube saves every backup under the same file name, so q6ctl names each copy by the time it was made. Jellyfin, Wholphin and LocalSend have no backup of their own (Jellyfin keeps some settings on your Jellyfin server), and the streaming apps keep everything in your account. Android's own app backup is off on this TV, and `adb backup` copies no data from apps made for Android 12 or later, which all of these are.

## Wallpapers

Put videos (`.mp4`, `.mkv`, `.webm`, `.m4v`, `.mov`) or images (`.jpg`, `.jpeg`, `.png`, `.webp`) in `data/wallpapers` and run `q6ctl wallpapers push`; the first push says which Projectivy setting shows them. `wallpapers pull` copies the TV's wallpapers back, and `wallpapers sync` copies each side's missing files to the other without replacing any.

Free video wallpapers:

| Site | Content |
|---|---|
| [MotionBGs](https://motionbgs.com/) | Games, films, anime, nature; most in 4K and 1080p MP4 |
| [MoeWalls](https://moewalls.com/) | Anime, games, films; filter by resolution. Lookalike domains such as moewalls.org are different sites |
| [DesktopHut](https://www.desktophut.com/) | A large mixed collection, including reposts of Wallpaper Engine videos |

Most are fan-made or taken from games and films, so keep them for personal use. 4K video decodes the whole time it's on screen; if the launcher feels slow, use the 1080p version.

## Scripts and AI agents

Without a terminal, q6ctl never prompts: missing input exits with code 2 and names the flag to pass. Changes to the TV's setup need `--yes`: the `launcher`, `debloat`, `dns`, `energy` and `tweaks` commands, `apps uninstall` and `wallpapers remove`. Installing apps and copying files don't. `--dry-run` previews a change and `--json` prints JSON. `q6ctl --help` has examples, and `q6ctl <command> --help` the details, including exit codes.

To pair without a terminal, open the pairing screen on the TV and pass the code in `Q6CTL_PAIR_CODE` or on stdin. It's never a command-line argument, so it stays out of shell history.

```
Q6CTL_PAIR_CODE=123456 q6ctl connect --pair
```

## Configuration

| Setting | Flag | Environment variable | Default |
|---|---|---|---|
| TV to use | `--device` | `Q6CTL_DEVICE` | Found over mDNS |
| Wallpapers folder | `--dir` | `Q6CTL_WALLPAPERS_DIR` | `<data folder>/wallpapers` |
| APK folder (`apps sideload`) | `--dir` | `Q6CTL_APK_DIR` | `<data folder>/apk` |
| Data folder | | `Q6CTL_DATA_DIR` | `data/` in the clone |
| Cache folder | | `Q6CTL_CACHE_DIR` | The OS's cache folder |

A flag wins over its environment variable. `GITHUB_TOKEN`, if set, raises the GitHub API rate limit for `apps install` and `apps update`. `NO_COLOR` or `--no-color` turns off colors.

### Folders

- **Data folder:** your files: `wallpapers/`, `apk/` and `backups/`. The folders come with the clone, and git ignores what you put in them, so it's never committed. Deleting the clone or running `git clean -x` deletes it, and a clone inside a synced folder (iCloud Desktop & Documents, OneDrive) uploads it.
- **Cache folder:** where a downloaded adb goes: `~/.cache/q6ctl` on Linux, `~/Library/Caches/q6ctl` on macOS, `%LOCALAPPDATA%\q6ctl\Cache` on Windows.

### Lists

`configs/` holds the lists q6ctl works from. Edit them and commit your changes like any other file:

| File | What it controls |
|---|---|
| [`configs/apps.json`](configs/apps.json) | The apps to have on the TV (below) |
| [`configs/packages.json`](configs/packages.json) | What `debloat apply` does to each pre-installed app: `action` is `disable`, `uninstall`, `suspend` (for apps TCL's updater brings back) or `skip`. `risk` and `category` show in the Debloat table |
| [`configs/dns_providers.json`](configs/dns_providers.json) | The Private DNS hostnames `dns set` and the DNS area offer; `default` is used when you give no hostname |

### The app list

`apps list` and the menu's Apps area compare `configs/apps.json` with the TV:

| State | Meaning | What to do |
|---|---|---|
| ok | In the list and on the TV | |
| ↑ update (menu only) | A newer GitHub release is out | `apps update` |
| not installed | In the list, not on the TV | `apps sync` or `apps install NAME`; `apps drop NAME` if you no longer want it |
| not in list | On the TV, not in the list | `apps add PACKAGE` to keep it on a new or reset TV, or `apps uninstall PACKAGE` |

`apps sync` makes the TV match the list, so a new or reset TV gets the same set. Uninstalling and dropping are separate: `apps uninstall` leaves the app in the list, and `apps drop` leaves it on the TV.

- An entry with `repo` installs from that GitHub repo's latest release. The APK is downloaded each time and deleted after installing; `apps update` and `apps sync` update it. q6ctl picks the release file for the TV's CPU (32-bit ARM); add `"asset_prefer": "part-of-the-file-name"` only when a release has several builds for it.
- An entry without `repo` is a Play Store app: q6ctl opens its Play Store page on the TV and waits while you select Install. The Play Store keeps it updated.

`apps add` adds an installed app to the file (an APK from GitHub with `--repo OWNER/NAME`), or edit it by hand:

```json
{
  "apps": [
    {"name": "From GitHub", "repo": "owner/project", "package": "com.example.app"},
    {"name": "From the Play Store", "package": "com.example.other"}
  ]
}
```

## License

[MIT](LICENSE)
