# q6ctl

Set up a TCL Q6C Google TV from a PC, over adb: make [Projectivy Launcher](https://github.com/spocky/miproja1) the real Home app, turn off TCL's pre-installed apps, keep a list of your apps and install them from GitHub releases or the Play Store, manage Projectivy's wallpapers, and block ads with Private DNS.

Run `q6ctl` for a menu. Every menu entry is also a command, so scripts and AI agents can do the same things without a terminal.

**Scope:** q6ctl was built and tested on one TV, a TCL Q6C (it reports model "Smart TV Pro", codename `G08`). The same TV is sold under other names in some countries, and other versions or models may behave differently. Use it on any other TV at your own risk. On a codename other than `G08`, `q6ctl launcher set` warns and asks you to confirm before going ahead.

> **Warning:** `q6ctl launcher set` makes Projectivy the Home app by disabling two Google TV packages: the Google TV launcher and its recovery screen. Disabling them in the wrong order boot-looped this TV during development. q6ctl always uses the safe order, and `q6ctl launcher restore` turns both back on. Before you start, read [troubleshooting.md](troubleshooting.md): it explains the method and has the steps to recover the TV by hand if it gets stuck.

## What it does

| Area | Commands | Reverse with |
|---|---|---|
| Status | `status` | |
| Connection | `connect`, `connect --pair` | |
| Home launcher | `launcher set`, `launcher restore` | `launcher restore` |
| Debloat | `debloat apply [PACKAGE...] [--category C]`, `debloat restore [PACKAGE...] [--all]` | `debloat restore` (APKs stay on `/system`) |
| Apps | `apps list`, `apps sync`, `apps install [NAME...]`, `apps update`, `apps add [PACKAGE...] [--all]`, `apps drop [NAME...]`, `apps sideload [FILE...]`, `apps uninstall [PACKAGE]` | `apps drop` undoes `apps add`; uninstall can't be reversed |
| Wallpapers | `wallpapers list`, `wallpapers sync`, `wallpapers push [FILE...]`, `wallpapers pull [NAME...]`, `wallpapers remove [NAME...]` | `wallpapers remove` |
| App backups | `backups list [--all]`, `backups pull [APP...] [--all]`, `backups push APP [BACKUP]` | |
| DNS ad blocking | `dns set [HOSTNAME]`, `dns off` | `dns off` |
| Energy mode | `energy set [low\|optimized\|increased]` | `energy set low` (the TV's default) |
| Tweaks | `tweaks apply [KEY...]`, `tweaks reset [KEY...]` | `tweaks reset` |

`launcher restore`, `debloat restore`, `dns off` and `wallpapers remove` read the TV's current state, so they work whether or not q6ctl made the change. `tweaks reset` puts back the TV's stock values. q6ctl keeps no record of its own: every command reads what it needs from the TV, and the TV is found on the network each time.

## Requirements

- [uv](https://docs.astral.sh/uv/), which installs a suitable Python on its own
- `adb`: if it isn't on your `PATH`, q6ctl offers to download Google's [Android platform-tools](https://developer.android.com/tools/releases/platform-tools) into its cache folder ([where](#configuration))
- The TV and the PC on the same network
- Linux, macOS or Windows

## Setup

From a clone of this repository:

```
uv tool install -e .
```

This puts `q6ctl` on your `PATH`, running the code in this clone: edits and `git pull` take effect without reinstalling. Rerun it when a `git pull` changes the dependencies in `pyproject.toml`; if you don't, q6ctl stops with a message naming the missing module and this command.

Run the tests (no TV needed):

```
uv run python -m unittest discover -s tests
```

## Use

```
q6ctl
```

This opens the menu, also on a new or reset TV: q6ctl checks what each action needs and walks you through it. If it can't find the TV, it shows how to turn on Wireless debugging and waits; if the TV doesn't trust this PC yet, it asks for the pairing code shown on the TV; `launcher set` offers to install Projectivy first. After pairing, q6ctl finds the TV on its own every time.

In the Low energy mode (the TV's default), the TV drops Wi-Fi in standby, and Android then turns Wireless debugging off. Nothing turns it back on by itself, so after the TV wakes, switch it on again in Developer options; it needs no new pairing. `energy set optimized` keeps the network up in standby instead, at some power cost.

The menu is one full-screen view. The top line shows the TV's status, the areas above are listed on the left, and the chosen area fills the right as a live table of what's on the TV. Results appear at the bottom.

- `1` to `9` or the arrows pick an area; Tab moves between the areas and the table.
- Single-letter keys act on the table, and the bottom line lists them. A key acts on the marked rows, or on the current row when none is marked; keys that apply or reset in bulk act on every row shown then. The line above the table says what each key will act on. `s` does the whole job in one key, whatever is marked or shown: Sync in Apps, Sync both ways in Wallpapers, Debloat all, Tweak all. Enter uses the current row where that makes sense, such as picking a DNS provider or energy mode, or opening a wallpaper on this PC.
- Space marks a row, Ctrl+A marks or unmarks every row, `/` filters the rows.
- Esc clears the filter, then the marks, cancels a question, or stops a wait for the TV.
- Ctrl+R reads the TV again, Ctrl+P finds any action by name, `L` makes the results taller, `q` quits, and Ctrl-C quits from anywhere.

Each action asks for what it needs in a dialog. Before a change that needs `--yes` as a command (see [Scripts and AI agents](#scripts-and-ai-agents)), it shows the change and asks. Afterwards it shows the same action as a command, for example:

```
Same thing as a command:  q6ctl tweaks apply --yes
```

## App backups

Some apps can back up their own settings, from their own menu on the TV. q6ctl works with each app's latest backup: it copies it to `data/backups/` on this PC (`backups pull`, or `b` in the menu's Backups area) and back to the TV for the app to import (`backups push`, or `r`). Older backups are listed with `--all`, or `o` in the menu, and copied with `backups pull --all` (`b` while they show). Making and importing a backup always happens in the app:

| App | What its backup holds | Make one on the TV | Import it on the TV |
|---|---|---|---|
| Projectivy | All its settings | Nothing to do: it backs up on its own after changes. To keep a specific state, Settings > Backup & Restore > Export settings, and save it in Download | Settings > Backup & Restore > Import settings, then pick the file in Download |
| SmartTube | All its settings, **including your YouTube sign-in**: keep the copy private | Settings > Backup/Restore > Local backup > Backup app data (allow All files access if asked) | Same place > Restore app data |
| TV Bro | Bookmarks only | Bookmarks > ⋮ > Export bookmarks | Bookmarks > ⋮ > Import bookmarks > Other files |

Projectivy keeps its backups in its own folder on the TV, which q6ctl reads directly; exports you save anywhere in the TV's shared storage are copied too. SmartTube saves each backup as a zip in `Documents/SmartTubeBackup` on the TV, under the same name every time, so q6ctl names each copy by the time it was made. Its Restore reads a zip from `Android/media/org.smarttube.stable`, so `backups push smarttube` copies it there. Jellyfin, Wholphin and LocalSend have no backup of their own (Jellyfin keeps some settings on your Jellyfin server, and Wholphin can save its home layout there), and the streaming apps keep everything in your account. Android's own app backup is off on this TV, and `adb backup` copies no data from apps made for Android 12 or later, which all of these are.

## Adding wallpapers

Put videos (`.mp4`, `.mkv`, `.webm`, `.m4v`, `.mov`) or images (`.jpg`, `.jpeg`, `.png`, `.webp`) in `data/wallpapers` in your clone and run `q6ctl wallpapers push`. The first push also says which Projectivy setting shows them. `q6ctl wallpapers pull` copies the TV's wallpapers back into the folder, and `q6ctl wallpapers sync` copies each side's missing files to the other without replacing any.

Sites with free video wallpaper downloads:

| Site | Content |
|---|---|
| [MotionBGs](https://motionbgs.com/) | Games, films, anime, nature; most in 4K and 1080p MP4 |
| [MoeWalls](https://moewalls.com/) | Anime, games, films; filter by resolution. Lookalike domains such as moewalls.org are different sites |
| [DesktopHut](https://www.desktophut.com/) | A large mixed collection, including reposts of Wallpaper Engine videos |

Most wallpapers on these sites are fan-made or taken from games and films, so keep them for personal use. 4K video decodes the whole time it's on screen; if the launcher feels slow, use the 1080p version.

## Scripts and AI agents

Every menu action is also a command. Without a terminal, q6ctl never prompts: missing input exits with code 2 and names the flag to pass. Changes to the TV's setup need `--yes`: the `launcher`, `debloat`, `dns`, `energy` and `tweaks` commands, `apps uninstall` and `wallpapers remove`. Installing apps and copying files don't. `--dry-run` previews a change, and `--json` prints results as JSON. `q6ctl --help` has examples, and `q6ctl <command> --help` the details, including exit codes.

Pairing without a terminal: open the pairing screen on the TV, then pass the code in `Q6CTL_PAIR_CODE` or on stdin. The code is never a command-line argument, so it stays out of shell history.

```
Q6CTL_PAIR_CODE=123456 q6ctl connect --pair
```

## Configuration

| Setting | Flag | Environment variable | Default |
|---|---|---|---|
| TV to use | `--device` | `Q6CTL_DEVICE` | Found over mDNS |
| Wallpapers folder | `--dir` | `Q6CTL_WALLPAPERS_DIR` | `<data folder>/wallpapers` |
| APK folder | `--dir` | `Q6CTL_APK_DIR` | `<data folder>/apk` |

A flag wins over the environment variable. `GITHUB_TOKEN`, if set, is sent to the GitHub API to raise its rate limit for `apps install` and `apps update`. `NO_COLOR` or `--no-color` turns off colors.

Folders:

- **Data folder:** `data/` in your clone, on every OS. It holds your files: `wallpapers/`, `apk/` (APKs for `apps sideload`) and `backups/` (copies of app backups). The folders come with the clone; git ignores what you put in them, so it's never committed, but deleting the clone deletes it, and so does `git clean -x`. A clone inside a synced folder (iCloud Desktop & Documents, OneDrive) uploads it too. `Q6CTL_DATA_DIR` moves the whole folder.
- **Cache folder:** the OS's own. adb, when q6ctl downloads it, goes there: `~/.cache/q6ctl` on Linux, `~/Library/Caches/q6ctl` on macOS, `%LOCALAPPDATA%\q6ctl\Cache` on Windows.

### Your lists

`configs/` in the clone holds the lists q6ctl works from. Edit them freely and commit your changes like any other file in the repo:

| File | What it controls |
|---|---|
| [`configs/apps.json`](configs/apps.json) | The apps to have on the TV (see below) |
| [`configs/packages.json`](configs/packages.json) | What `debloat apply` does to each pre-installed app: `action` is `disable`, `uninstall`, `suspend` (for apps TCL's updater brings back) or `skip` (keep it). `risk` and `category` are shown in the Debloat table |
| [`configs/dns_providers.json`](configs/dns_providers.json) | The Private DNS hostnames that `dns set` and the DNS area offer; `default` is the one used when you give no hostname |

### Your app list

[`configs/apps.json`](configs/apps.json) lists the apps to have on the TV. `apps list` and the menu's Apps area compare it with the TV:

| State | Meaning | What to do |
|---|---|---|
| ok | In the list and on the TV | |
| ↑ update (menu only) | A newer GitHub release is out | `apps update` |
| not installed | In the list, not on the TV | `apps sync` or `apps install NAME`; `apps drop NAME` if you no longer want it |
| not in list | On the TV, not in the list | `apps add PACKAGE` to keep it on a new or reset TV, or `apps uninstall PACKAGE` |

`apps sync` makes the TV match the list, so a new or reset TV gets the same set. Uninstalling and dropping from the list are separate steps: `apps uninstall` leaves the app in the list, and `apps drop` leaves it on the TV.

- An entry with `repo` is installed from that GitHub repo's latest release. The APK is downloaded each time and deleted after installing, and `apps update` (or `apps sync`) updates it.
- An entry without `repo` is a Play Store app. q6ctl opens its Play Store page on the TV and waits while you select Install. The Play Store keeps it updated.

Installed something new on the TV? `apps add` adds it to the file: a Play Store app on its own, an APK from GitHub with `--repo OWNER/NAME`. `apps drop` takes one out. You can also edit the file by hand:

```json
{
  "apps": [
    {"name": "From GitHub", "repo": "owner/project", "package": "com.example.app"},
    {"name": "From the Play Store", "package": "com.example.other"}
  ]
}
```

q6ctl picks the release file that matches the TV's CPU (32-bit ARM). Add `"asset_prefer": "part-of-the-file-name"` only when a release has several builds for the same CPU.

## License

[MIT](LICENSE)
