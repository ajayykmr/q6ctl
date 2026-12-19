"""q6ctl command line: subcommands for scripts and agents, a menu for people.

Exit codes: 0 success, 1 failure (or a declined confirmation), 2 usage error or
missing input without a terminal, 130 interrupted.
"""

import argparse
import http.client
import os
import shlex
import socket
import sys
from pathlib import Path
from urllib.error import URLError

from . import (__version__, apps, backups, connect, debloat, dns, energy, launcher, paths,
               status, tweaks, ui, wallpapers)

DESCRIPTION = """\
Set up a TCL Q6C Google TV over adb: make Projectivy the Home app, remove TCL
bloat, install and update apps, manage wallpapers, block ads with Private DNS.

Run with no arguments in a terminal for a menu. Every action is also a command
for scripts and agents: they never prompt without a terminal, need --yes for
changes to the TV's setup (launcher, debloat, dns, energy, tweaks, apps
uninstall, wallpapers remove), and give machine-readable output with --json.

The TV is found over the network automatically. If it no longer trusts this
PC, open Wireless debugging > Pair device with pairing code on the TV;
q6ctl then asks for the code (or reads Q6CTL_PAIR_CODE)."""

EPILOG = """\
examples:
  q6ctl                               open the menu
  q6ctl status --json
  q6ctl launcher set --dry-run
  q6ctl debloat apply --yes
  q6ctl debloat restore --all --yes
  q6ctl apps install SmartTube
  q6ctl apps update
  q6ctl apps add --all
  q6ctl wallpapers push
  q6ctl dns set dns.adguard-dns.com --yes
  q6ctl energy set low --yes
  Q6CTL_PAIR_CODE=123456 q6ctl connect --pair

environment: Q6CTL_DEVICE, Q6CTL_PAIR_CODE, Q6CTL_WALLPAPERS_DIR, Q6CTL_APK_DIR,
GITHUB_TOKEN (raises GitHub's rate limit), NO_COLOR.

exit codes: 0 success, 1 failure or declined confirmation, 2 usage error or
input missing without a terminal, 130 interrupted. With --json, an error prints
{"ok": false, "error": ..., "exit_code": ...} on stdout, unless results were
already printed (each item then has its own status).

Recovery steps if the TV boot-loops: troubleshooting.md in q6ctl's repository."""

GLOBAL_DESTS = {"json", "no_input", "yes", "dry_run", "device", "no_color", "verbose", "help"}
SUBPARSERS = {}


# --- helpers -----------------------------------------------------------------

def _device(args):
    return connect.ensure(getattr(args, "device", None))


def _mb(n):
    return "-" if n is None else f"{n / 1e6:.0f} MB"


_SUCCESS = {"pushed", "installed", "removed", "restored", "applied", "uninstalled", "already-there",
            "pulled", "already-here"}


def _results_text(results, key):
    """One line per item; details only where something didn't go to plan."""
    return "\n".join(f"{r[key]}: {r['status']}"
                     + (f" ({r['detail']})" if r.get("detail") and r["status"] not in _SUCCESS else "")
                     for r in results)


def _fail_if(results, bad=("failed", "corrupt", "ambiguous")):
    if any(r.get("status") in bad for r in results):
        raise ui.Failure("Some items failed (see above).")


def _emit_results(results, key, data=None):
    ui.emit(data if data is not None else results, _results_text(results, key))
    _fail_if(results)


def _dry_run(data, text):
    ui.emit({"dry_run": True, **data}, text + "\n(dry run: nothing changed)")


# --- status / connect --------------------------------------------------------

def cmd_status(args):
    _device(args)
    s = status.gather()
    ui.emit(s, status.render(s))


def cmd_connect(args):
    if args.pair:
        code = os.environ.get("Q6CTL_PAIR_CODE") or None
        if code is None and not sys.stdin.isatty():
            code = sys.stdin.readline().strip() or None
        host = args.device.partition(":")[0] if args.device else None
        connect.pair(host, code)
    else:
        _device(args)
    info = connect.device_info()
    ui.emit(info, f"Connected: {info['model']} ({info['codename']}), Android {info['android']}, {info['address']}")


# --- launcher ----------------------------------------------------------------

LAUNCHER_COSTS = ("While the stock launcher is off, the remote's cog button and Google TV's Quick "
                  "Settings panel don't work. Use the remote's ≡ button instead: it opens TCL's quick "
                  "settings (brightness, picture, sound). Notifications can't be opened either, so "
                  "check for TV updates in Settings.")


def _install_projectivy():
    """launcher set needs Projectivy installed: offer to install it first."""
    entry = next(a for a in apps.load_catalog() if a.get("package") == launcher.PACKAGE)
    if ui.opts.dry_run:
        ui.info(f"Projectivy isn't installed: {entry['name']} would be installed from GitHub first.")
        return
    ui.confirm(f"Projectivy isn't installed, and it has to be before it can be the Home app. "
               f"Install {entry['name']} from GitHub ({entry['repo']}) now?")
    try:
        r = apps.install_app(entry)
    except (URLError, socket.timeout, OSError) as e:
        raise ui.Failure(f"Installing Projectivy failed: network: {e}") from e
    if r["status"] not in ("installed", "up-to-date"):
        raise ui.Failure(f"Installing Projectivy failed: {r.get('detail') or r['status']}")
    ui.info(f"Installed {entry['name']} {r['latest']}.")


def cmd_launcher_set(args):
    _device(args)
    warning = launcher.model_warning()
    st = launcher.state()
    if not st["projectivy_installed"]:
        _install_projectivy()
        if not ui.opts.dry_run:
            st = launcher.state()
    if st["home"] == "Projectivy":
        ui.emit({"status": "already-set", **st}, "Projectivy is already the Home app.")
        return
    plan = ("Make Projectivy the Home app:\n"
            "  1. register Projectivy as the preferred Home app\n"
            f"  2. disable {launcher.SETUP_WRAITH}\n"
            f"  3. disable {launcher.STOCK_LAUNCHER}\n" + LAUNCHER_COSTS)
    if warning:
        plan = ui.yellow(warning, sys.stderr) + "\n\n" + plan
    if ui.opts.dry_run:
        return _dry_run({"steps": ["set-home-activity", launcher.SETUP_WRAITH, launcher.STOCK_LAUNCHER],
                         "warning": warning}, plan)
    ui.info(plan)
    ui.confirm("Disable the stock Google TV launcher on this untested TV, at your own risk?" if warning
               else "Disable the stock Google TV launcher?", level="severe", word="disable")
    if not launcher.ensure_home():
        raise ui.Failure("Couldn't register Projectivy as the preferred Home app, so nothing was disabled.")
    result = launcher.disable_stock_launcher()
    if result["status"] != "disabled":
        raise ui.Failure(f"Disabling failed: {result['detail']}. Rollback: {result['rolled_back']}. "
                         f"If Home misbehaves: {result['revert_command']}")
    after = launcher.state()
    ui.emit({"status": "set", **after}, f"Done. Home: {after['home']}. Undo with `q6ctl launcher restore`.")


def cmd_launcher_restore(args):
    _device(args)
    st = launcher.state()
    if st[launcher.STOCK_LAUNCHER] == "enabled" and st[launcher.SETUP_WRAITH] == "enabled":
        ui.emit({"status": "already-stock", **st}, "The stock launcher is already enabled.")
        return
    plan = (f"Re-enable {launcher.STOCK_LAUNCHER}, then {launcher.SETUP_WRAITH} (this order is required). "
            "Home goes back to Google TV.")
    if ui.opts.dry_run:
        return _dry_run({"steps": [launcher.STOCK_LAUNCHER, launcher.SETUP_WRAITH]}, plan)
    ui.preview(plan)
    ui.confirm("Restore the stock Google TV launcher?")
    result = launcher.enable_stock_launcher()
    if result["status"] != "enabled":
        raise ui.Failure(result["note"])
    after = launcher.state()
    ui.emit({"status": "restored", **after}, f"Done. Home: {after['home']}.")


# --- debloat -----------------------------------------------------------------

def cmd_debloat_apply(args):
    _device(args)
    rows = debloat.plan(debloat.live_inventory(), args.category)
    if args.packages:
        unknown = sorted(set(args.packages) - {r["id"] for r in rows})
        if unknown:
            raise ui.UsageError(f"Not in the debloat catalog{' category ' + args.category if args.category else ''}: "
                                f"{', '.join(unknown)}. Run `q6ctl debloat apply --dry-run` to see it.")
        rows = [r for r in rows if r["id"] in args.packages]
    pending = [r for r in rows if r["state"] == "pending"]
    shown = [r for r in rows if r["state"] != "absent"]
    absent = len(rows) - len(shown)
    table = ui.table([(r["id"], r["action"], r["risk"], r["state"]) for r in shown],
                     ("package", "action", "risk", "state")) if shown else ""
    if absent:
        table += f"\n({absent} catalogued package(s) aren't on this TV.)"
    table = table.strip()
    if not pending:
        ui.emit({"rows": rows, "results": []}, table + "\n\nNothing to do: every catalogued package present is already done.")
        return
    if ui.opts.dry_run:
        return _dry_run({"rows": rows}, table)
    ui.preview(table + "\n")
    if not args.packages and not ui.opts.yes and ui.interactive():
        chosen = set(ui.checkbox("Packages to change (Space toggles):",
                                 [(f"{r['action']:9} {r['id']}  {r['note']}", r["id"]) for r in pending],
                                 flag="--yes", checked=[r["id"] for r in pending]))
        if not chosen:
            raise ui.Cancelled("Nothing selected, nothing changed.")
        if len(chosen) < len(pending):
            args.packages = [r["id"] for r in pending if r["id"] in chosen]  # the equivalent command
        pending = [r for r in pending if r["id"] in chosen]
    ui.confirm(f"Apply {len(pending)} change(s)? (`q6ctl debloat restore` reverses them)")
    results = debloat.apply(pending)
    _emit_results(results, "id", {"rows": rows, "results": results})


def cmd_debloat_restore(args):
    _device(args)
    rows = debloat.restorable(debloat.live_inventory())
    by_id = {r["id"]: r for r in rows}
    if args.packages:
        unknown = [p for p in args.packages if p not in by_id]
        if unknown:
            raise ui.UsageError(f"Not disabled, removed or suspended catalog packages: {', '.join(unknown)}. "
                                "Run `q6ctl debloat restore --dry-run --all` to see the ones that are.")
        chosen = [by_id[p] for p in args.packages]
    elif not rows:
        ui.emit([], "Nothing to restore: no catalogued package is disabled, removed or suspended.")
        return
    elif args.all:
        chosen = rows
    else:
        ids = ui.checkbox("Packages to bring back (Space toggles):",
                          [(f"{r['state']:9} {r['id']}  {r['note']}", r["id"]) for r in rows],
                          flag="PACKAGE or --all", what="A package")
        chosen = [r for r in rows if r["id"] in ids]
        if not chosen:
            raise ui.Cancelled("Nothing selected, nothing changed.")
        if len(chosen) == len(rows):
            args.all = True
        else:
            args.packages = [r["id"] for r in chosen]
    plan = "\n".join(f"  {r['state']:9} {r['id']}" for r in chosen)
    if ui.opts.dry_run:
        return _dry_run({"packages": [{"id": r["id"], "state": r["state"]} for r in chosen]}, plan)
    ui.preview(plan)
    ui.confirm(f"Restore {len(chosen)} package(s)?")
    _emit_results([debloat.restore(r) for r in chosen], "id")


# --- apps --------------------------------------------------------------------

def cmd_apps_list(args):
    _device(args)
    rows = apps.overview()
    text = ui.table([(r["name"], r["installed"] or "-", apps.STATES[r["state"]], apps.source_text(r)) for r in rows],
                    ("app", "installed", "state", "source"))
    states = {r["state"] for r in rows}
    if "missing" in states:
        text += "\n\nNot installed: `q6ctl apps sync` installs every app in the list that's missing."
    if "unlisted" in states:
        text += ("\n\nNot in list: `q6ctl apps add PACKAGE` keeps it on a new or reset TV, "
                 "`q6ctl apps uninstall PACKAGE` removes it.")
    ui.emit({"apps": rows, "file": str(apps.catalog_path())}, text)


def _resolve_app(name):
    found = apps.find(name)
    if not found:
        raise ui.UsageError(f"No app in the list matches {name!r}. See `q6ctl apps list`.")
    if len(found) > 1:
        raise ui.UsageError(f"{name!r} matches several apps: {', '.join(a['name'] for a in found)}.")
    return found[0]


def _install(entries, force=False, asset=None, args=None):
    results = []
    for entry in entries:
        try:
            r = apps.install_app(entry, force=force, asset_name=asset, dry_run=ui.opts.dry_run)
            if r["status"] == "ambiguous" and ui.interactive():
                pick = ui.select(f"Which file for {entry['name']}?", [(c, c) for c in r["candidates"]],
                                 flag="--asset")
                r = apps.install_app(entry, force=True, asset_name=pick, dry_run=ui.opts.dry_run)
                if args is not None and len(entries) == 1:
                    args.asset = pick  # the equivalent command
            elif r["status"] == "ambiguous":
                r["detail"] = "pass --asset with one of: " + ", ".join(r["candidates"])
        except (URLError, socket.timeout, OSError) as e:
            r = {"name": entry["name"], "status": "failed", "detail": f"network: {e}"}
        results.append(r)
    lines = []
    for r in results:
        line = f"{r['name']}: {r['status']}"
        if r.get("latest"):
            line += f" ({r.get('installed') or 'not installed'} -> {r['latest']})" if r["status"] != "up-to-date" else f" ({r['latest']})"
        if r.get("detail") and r["status"] != "installed":
            line += f"  {r['detail']}"
        lines.append(line)
    ui.emit(results, "\n".join(lines) + ("\n(dry run: nothing changed)" if ui.opts.dry_run else ""))
    _fail_if(results)


def cmd_apps_install(args):
    _device(args)
    if not args.names:
        catalog = apps.catalog_status()
        args.names = ui.checkbox("Apps to install or update (Space toggles):",
                                 [(f"{a['name']}  ({a['installed'] or 'not installed'}, "
                                   f"{a['repo'] or 'Play Store'})", a["name"]) for a in catalog],
                                 flag="NAME", what="An app name")
        if not args.names:
            raise ui.Cancelled("Nothing selected.")
    if args.asset and len(args.names) > 1:
        raise ui.UsageError("--asset works with one app at a time.")
    _install([_resolve_app(n) for n in args.names], force=args.force, asset=args.asset, args=args)


def cmd_apps_update(args):
    _device(args)
    installed = [a for a in apps.catalog_status() if a["installed"] and a["source"] == "github"]
    if not installed:
        ui.emit([], "No apps from GitHub are installed. The Play Store updates the others.")
        return
    _install([_resolve_app(a["name"]) for a in installed])


def cmd_apps_sync(args):
    _device(args)
    entries = apps.load_catalog()
    if not entries:
        ui.emit([], f"The app list is empty: {apps.catalog_path()}")
        return
    unlisted = apps.unlisted_apps()
    if unlisted:
        ui.info(f"Installed but not in the list (left alone): {', '.join(unlisted)}")
    _install(entries)


def cmd_apps_drop(args):
    if not args.names:
        args.names = ui.checkbox("Apps to drop from the list (Space toggles):",
                                 [(a["name"], a["name"]) for a in apps.load_catalog()],
                                 flag="NAME", what="An app name")
        if not args.names:
            raise ui.Cancelled("Nothing selected.")
    entries = [_resolve_app(n) for n in args.names]
    if ui.opts.dry_run:
        return _dry_run({"drop": [e["name"] for e in entries]},
                        "Would drop from the list: " + ", ".join(e["name"] for e in entries))
    results = []
    for e in entries:
        apps.remove_from_catalog(e["package"])
        results.append({"name": e["name"], "package": e["package"], "status": "dropped"})
    ui.emit(results, "\n".join(f"{r['name']}: dropped from the list" for r in results)
            + "\nApps stay on the TV: `q6ctl apps uninstall PACKAGE` removes one.")


def cmd_apps_add(args):
    _device(args)
    if args.repo and len(args.packages) != 1:
        raise ui.UsageError("--repo and --name work with one PACKAGE at a time.")
    if args.name and len(args.packages) != 1:
        raise ui.UsageError("--name works with one PACKAGE at a time.")
    listed = {a.get("package") for a in apps.load_catalog()}
    if not args.packages:
        unlisted = apps.unlisted_apps()
        if not unlisted:
            ui.emit([], "Every app you installed is already in the app list.")
            return
        if args.all:
            args.packages = unlisted
        else:
            args.packages = ui.checkbox("Installed apps to add to the app list (Space toggles):",
                                        [(p, p) for p in unlisted], flag="PACKAGE or --all", what="A package")
            if not args.packages:
                raise ui.Cancelled("Nothing selected.")
    installers = apps.installers()
    results, entries = [], []
    for package in args.packages:
        if package in listed:
            results.append({"package": package, "status": "already-listed"})
            continue
        if package not in installers and not args.repo:
            results.append({"package": package, "status": "failed",
                            "detail": "not installed on the TV; pass --repo to add a GitHub app"})
            continue
        detail = "installed from an APK, not the Play Store: pass --repo OWNER/NAME for its GitHub releases"
        try:
            entry = apps.new_entry(package, installers.get(package), args.repo, args.name)
            if entry is None and ui.interactive():
                repo = ui.text(f"{package} wasn't installed from the Play Store. Its GitHub repo "
                               "(OWNER/NAME), or blank to skip:", flag="--repo")
                entry = apps.new_entry(package, repo=repo, name=args.name) if repo else None
        except (URLError, socket.timeout, OSError) as e:
            entry, detail = None, f"GitHub: {e}"
        if entry is None:
            results.append({"package": package, "status": "failed", "detail": detail})
            continue
        entries.append(entry)
        results.append({"package": package, "status": "would-add" if ui.opts.dry_run else "added",
                        "name": entry["name"], "source": apps.source_label(entry)})
    if entries and not ui.opts.dry_run:
        apps.add_to_catalog(entries)
    lines = [f"{r['package']}: {r['status']}"
             + (f" as {r['name']} ({r['source']})" if r.get("name") else "")
             + (f"  {r['detail']}" if r.get("detail") else "") for r in results]
    if entries:
        lines.append(f"App list: {apps.catalog_path()}")
    ui.emit(results, "\n".join(lines) + ("\n(dry run: nothing changed)" if ui.opts.dry_run else ""))
    _fail_if(results)


def cmd_apps_sideload(args):
    _device(args)
    directory = Path(args.dir) if args.dir else None
    from . import paths

    folder = paths.apk_dir(directory)
    if args.files:
        files = []
        for f in args.files:
            p = Path(f).expanduser()
            if not p.exists() and (folder / f).exists():
                p = folder / f
            if not p.is_file():
                raise ui.UsageError(f"{f}: no such APK (looked here and in {folder}).")
            files.append(p)
    else:
        available = apps.local_apks(folder)
        if not available:
            raise ui.UsageError(f"No APKs in {folder}. Pass FILE, --dir, or set Q6CTL_APK_DIR.")
        if args.all:
            files = available
        else:
            files = ui.checkbox(f"APKs in {folder} to install:", [(p.name, p) for p in available],
                                flag="FILE or --all", what="An APK")
            if not files:
                raise ui.Cancelled("Nothing selected.")
        args.files = [str(p) for p in files]
    if ui.opts.dry_run:
        return _dry_run({"files": [str(p) for p in files]}, "Would install:\n" + "\n".join(f"  {p}" for p in files))
    _emit_results(apps.sideload(files), "file")


def cmd_apps_uninstall(args):
    _device(args)
    if not args.package:
        choices = apps.removable_apps()
        if not choices:
            raise ui.Failure("No user-installed apps to remove.")
        args.package = ui.select("App to uninstall:", [(p, p) for p in choices], flag="PACKAGE", what="A package")
    apps.check_removable(args.package)
    if ui.opts.dry_run:
        return _dry_run({"package": args.package}, f"Would uninstall {args.package} and delete its data.")
    ui.confirm(f"Uninstall {args.package}? Its data is deleted and can't be brought back.")
    r = apps.uninstall(args.package)
    listed = [a["name"] for a in apps.load_catalog() if a.get("package") == args.package]
    if r["status"] == "uninstalled" and listed:
        ui.info(f"{listed[0]} stays in the app list, so `q6ctl apps sync` would install it again. "
                f"`q6ctl apps drop '{listed[0]}'` takes it out.")
    _emit_results([r], "package", r)


# --- wallpapers --------------------------------------------------------------

def _wall_dir(args):
    from . import paths

    return paths.wallpapers_dir(args.dir)


def cmd_wallpapers_list(args):
    _device(args)
    folder = _wall_dir(args)
    rows = wallpapers.status(folder)
    text = (f"This PC: {folder}\nTV:      {wallpapers.DEVICE_DIR}\n\n"
            + (ui.table([(r["name"], _mb(r["local_size"]), _mb(r["device_size"]), r["state"]) for r in rows],
                        ("name", "this PC", "on TV", "state")) if rows else "No wallpapers on this PC or on the TV."))
    ui.emit({"folder": str(folder), "device_dir": wallpapers.DEVICE_DIR, "files": rows}, text)


def cmd_wallpapers_push(args):
    _device(args)
    folder = _wall_dir(args)
    if args.files:
        files = []
        for f in args.files:
            p = Path(f).expanduser()
            if not p.exists():
                p = folder / f
            if not p.is_file():
                raise ui.UsageError(f"{f}: not found (looked here and in {folder}).")
            files.append(p)
    else:
        files = wallpapers.local_files(folder)
        if not files:
            raise ui.UsageError(f"No wallpapers in {folder}. Pass FILE, --dir, or set Q6CTL_WALLPAPERS_DIR.")
    first_time = not wallpapers.device_files()
    if ui.opts.dry_run:
        planned = wallpapers.plan_push(files, args.force)
        return _dry_run({"files": [{"name": p.name, "action": a} for p, a in planned]},
                        "\n".join(f"{a:14} {p.name}" for p, a in planned))
    results = wallpapers.push(files, force=args.force, verify=args.verify)
    if first_time:
        ui.info(wallpapers.SETUP)
    _emit_results(results, "name")


def cmd_wallpapers_pull(args):
    _device(args)
    folder = _wall_dir(args)
    on_tv = wallpapers.device_files()
    if args.names:
        for n in args.names:
            wallpapers.check_name(n)
            if n not in on_tv:
                raise ui.UsageError(f"{n}: not on the TV (looked in {wallpapers.DEVICE_DIR}).")
        names = args.names
    else:
        names = [n for n in sorted(on_tv) if Path(n).suffix.lower() in wallpapers.MEDIA_EXTENSIONS]
        if not names:
            raise ui.Failure(f"No wallpapers on the TV in {wallpapers.DEVICE_DIR}.")
    planned = wallpapers.plan_pull(names, folder, args.force, on_tv)
    if ui.opts.dry_run:
        return _dry_run({"folder": str(folder), "files": [{"name": n, "action": a} for n, a, _ in planned]},
                        f"folder: {folder}\n" + "\n".join(f"{a:14} {n}" for n, a, _ in planned))
    _emit_results(wallpapers.pull(planned, folder), "name")


def cmd_wallpapers_sync(args):
    """Both ways, without replacing anything: files only on this PC go to the
    TV, files only on the TV come here. A file on both that differs stays as it is."""
    _device(args)
    folder = _wall_dir(args)
    on_tv = wallpapers.device_files()
    here = {p.name: p for p in wallpapers.local_files(folder)}
    to_tv = [p for n, p in sorted(here.items()) if n not in on_tv]
    to_pc = [n for n in sorted(on_tv) if n not in here and Path(n).suffix.lower() in wallpapers.MEDIA_EXTENSIONS]
    differs = [n for n in sorted(here) if n in on_tv and on_tv[n] != here[n].stat().st_size]
    note = (f"Left as they are, different on each side: {', '.join(differs)}. "
            "`q6ctl wallpapers push --force NAME` or `q6ctl wallpapers pull --force NAME` picks a side.") if differs else ""
    if ui.opts.dry_run:
        lines = [f"{'to the TV':14} {p.name}" for p in to_tv] + [f"{'to this PC':14} {n}" for n in to_pc]
        return _dry_run({"folder": str(folder), "to_tv": [p.name for p in to_tv], "to_pc": to_pc, "differs": differs},
                        "\n".join(lines or ["Already in sync."]) + (f"\n{note}" if note else ""))
    results = wallpapers.push(to_tv) if to_tv else []
    if to_pc:
        results += wallpapers.pull(wallpapers.plan_pull(to_pc, folder, False, on_tv), folder)
    if note:
        ui.info(note)
    if not results:
        ui.emit([], "Already in sync.")
        return
    if to_tv and not on_tv:
        ui.info(wallpapers.SETUP)
    _emit_results(results, "name")


def cmd_wallpapers_remove(args):
    _device(args)
    if not args.names:
        on_tv = sorted(wallpapers.device_files())
        if not on_tv:
            raise ui.Failure("No wallpapers on the TV.")
        args.names = ui.checkbox("Wallpapers to remove from the TV:", [(n, n) for n in on_tv],
                                 flag="NAME", what="A wallpaper name")
        if not args.names:
            raise ui.Cancelled("Nothing selected.")
    for n in args.names:
        wallpapers.check_name(n)
    if ui.opts.dry_run:
        return _dry_run({"names": args.names}, "Would remove from the TV:\n" + "\n".join(f"  {n}" for n in args.names))
    ui.confirm(f"Remove {len(args.names)} wallpaper(s) from the TV? Local copies stay.")
    _emit_results(wallpapers.remove(args.names), "name")


# --- backups -----------------------------------------------------------------

def _backup_apps(keys):
    return [backups.check_app(k) for k in keys] if keys else list(backups.APPS.values())


def cmd_backups_list(args):
    _device(args)
    rows = []
    for app in _backup_apps(args.apps):
        found = backups.merged(app)
        for b in found if args.all else found[:1]:
            rows.append({"app": app.key, "name": b["name"], "time": b["time"], "latest": b["latest"],
                         "on_tv": b["tv"] is not None, "on_pc": b["local"] is not None,
                         "older": len(found) - 1 if b["latest"] else None})
        if not found:
            rows.append({"app": app.key, "name": None, "time": None, "latest": False,
                         "on_tv": False, "on_pc": False, "older": 0})
    text = ui.table([(backups.APPS[r["app"]].name, r["name"] or "(none yet)", backups.when(r["time"]),
                      "yes" if r["on_pc"] else "-", "yes" if r["on_tv"] else "-",
                      "" if r["older"] is None or r["name"] is None else str(r["older"]))
                     for r in rows], ("app", "backup", "date", "on this pc", "on tv", "older"))
    if not args.all and any(r["older"] for r in rows):
        text += "\nThe latest backup of each app. --all lists the older ones too."
    ui.emit({"backups": rows, "folder": str(paths.data_dir() / "backups")}, text)


def cmd_backups_pull(args):
    _device(args)
    results = []
    for app in _backup_apps(args.apps):
        found = backups.pull(app, dry_run=ui.opts.dry_run, everything=args.all)
        if not found:
            ui.info(f"No {app.name} backup on the TV. To make one, with the remote: {app.export}")
        results += found
    lines = [f"{backups.APPS[r['app']].name}: {r['status']}  {r.get('local') or r['remote']}" for r in results]
    ui.emit(results, "\n".join(lines) + ("\n(dry run: nothing changed)" if ui.opts.dry_run else ""))
    _fail_if(results)


def cmd_backups_push(args):
    _device(args)
    app = backups.check_app(args.app)
    if args.backup:
        local = backups.find_local(app, args.backup)
    else:
        local = next((b["local"] for b in backups.merged(app) if b["local"]), None)
        if local is None:
            raise ui.Failure(f"No {app.name} backups on this PC. Run `q6ctl backups pull {app.key}` first.")
    r = backups.push(app, local, dry_run=ui.opts.dry_run)
    if ui.opts.dry_run:
        return _dry_run(r, f"Would copy {r['local']} to {r['remote']} on the TV.")
    ui.emit(r, f"Copied to {r['remote']} on the TV. To finish, with the remote: {r['next']}")


# --- dns ---------------------------------------------------------------------

def cmd_dns_set(args):
    _device(args)
    if not args.hostname:
        if ui.interactive():
            data = dns.providers()
            mode, spec = dns.current()
            in_use = spec if mode == "hostname" else None
            # A custom entry has no hostname; "" (not None, which questionary
            # would replace with the label) makes the prompt below ask for one.
            choices = [(p["label"] + ("  (in use)" if p["hostname"] and p["hostname"] == in_use else ""),
                        p["hostname"] or "") for p in data["providers"].values()]
            if in_use and in_use not in {p["hostname"] for p in data["providers"].values()}:
                choices.insert(0, (f"{in_use}  (in use)", in_use))
            picked = ui.select("Private DNS provider:", choices, flag="HOSTNAME",
                               default=in_use or data["providers"][data["default"]]["hostname"])
            args.hostname = picked or ui.text("DNS-over-TLS hostname:", flag="HOSTNAME")
        else:
            args.hostname = dns.default_hostname()
    hostname = dns.check_hostname(args.hostname)
    mode, spec = dns.current()
    if mode == "hostname" and spec == hostname:
        ui.emit({"mode": mode, "hostname": spec, "status": "already-set"}, f"Private DNS is already {hostname}.")
        return
    plan = f"Set Private DNS from {spec or mode or 'default'} to {hostname}."
    if ui.opts.dry_run:
        return _dry_run({"from": spec or mode, "to": hostname}, plan)
    ui.confirm(plan + " Continue?")
    r = dns.enable(hostname)
    ui.emit(r, f"Private DNS is now {hostname}, and the TV resolves names through it.")


def cmd_dns_off(args):
    _device(args)
    mode, spec = dns.current()
    if mode is None and spec is None:
        ui.emit({"mode": "default", "status": "already-off"}, "Private DNS is already at Android's default.")
        return
    plan = f"Turn Private DNS ({spec or mode}) off, back to Android's default."
    if ui.opts.dry_run:
        return _dry_run({"from": spec or mode, "to": None}, plan)
    ui.confirm(plan + " Continue?")
    ui.emit(dns.disable(), "Private DNS is back to Android's default.")


# --- energy ------------------------------------------------------------------

def cmd_energy_set(args):
    _device(args)
    now = energy.current()
    if not args.mode:
        args.mode = ui.select("Energy mode (what stays on in standby):",
                              [(f"{s['label']}: {s['info']}" + ("  (in use)" if k == now else ""), k)
                               for k, s in energy.MODES.items()],
                              flag="MODE", what="An energy mode", default=now if now in energy.MODES else None)
    mode = energy.check_mode(args.mode)
    if mode == now:
        ui.emit({"mode": mode, "status": "already-set"}, f"The energy mode is already {energy.describe(mode)}.")
        return
    plan = f"Change the energy mode from {energy.describe(now)} to {energy.describe(mode)}."
    if ui.opts.dry_run:
        return _dry_run({"from": now, "to": mode}, plan)
    ui.confirm(plan + " Continue?")
    r = energy.set_mode(mode)
    ui.emit(r, f"The energy mode is now {energy.describe(mode)}.")


# --- tweaks ------------------------------------------------------------------

def _tweak_keys(args, verb, preselect):
    if args.keys:
        return tweaks.check_keys(args.keys)
    if ui.interactive() and not ui.opts.yes:
        args.keys = ui.checkbox(f"Tweaks to {verb}:", [(f"{s['label']} ({k})", k) for k, s in tweaks.TWEAKS.items()],
                                flag="KEY", checked=preselect)
        if not args.keys:
            raise ui.Cancelled("Nothing selected.")
        keys = args.keys
        if set(keys) == set(tweaks.TWEAKS):
            args.keys = []  # the equivalent command: no KEY means all
        return keys
    return list(tweaks.TWEAKS)


def cmd_tweaks_apply(args):
    _device(args)
    current = tweaks.status()
    todo = [k for k in _tweak_keys(args, "apply", list(tweaks.TWEAKS)) if current[k] != tweaks.TWEAKS[k]["value"]]
    if not todo:
        ui.emit([], "Already applied.")
        return
    plan = "\n".join(f"  {k}: {current[k] or 'default'} -> {tweaks.TWEAKS[k]['value']}" for k in todo)
    if ui.opts.dry_run:
        return _dry_run({"changes": todo}, plan)
    ui.preview("Will change:\n" + plan)
    ui.confirm(f"Apply {len(todo)} tweak(s)?")
    results = [tweaks.apply(k) for k in todo]
    ui.emit(results, "Changed:\n" + "\n".join(f"  {r['key']}: {r['from'] or 'default'} -> {r['to']}"
                                              for r in results))


def cmd_tweaks_reset(args):
    _device(args)
    keys = _tweak_keys(args, "reset", list(tweaks.TWEAKS))
    current = tweaks.status()
    todo = [k for k in keys if not tweaks.is_stock(k, current[k])]
    if not todo:
        ui.emit([], "Already at the TV's stock values.")
        return
    plan = "\n".join(f"  {k}: {current[k]} -> {tweaks.TWEAKS[k]['stock']}" for k in todo)
    if ui.opts.dry_run:
        return _dry_run({"changes": todo}, plan)
    ui.preview("Will change:\n" + plan)
    ui.confirm(f"Reset {len(todo)} tweak(s) to the TV's stock values?")
    results = [tweaks.reset(k) for k in todo]
    ui.emit(results, "Changed:\n" + "\n".join(f"  {r['key']}: {r['from'] or 'default'} -> {r['to']}"
                                              for r in results))


# --- parser ------------------------------------------------------------------

def _global_flags(top):
    """Global flags work before or after the subcommand. Subcommand copies use
    SUPPRESS so an absent flag doesn't overwrite one given earlier."""
    p = argparse.ArgumentParser(add_help=False)
    g = p.add_argument_group("global options")

    def d(value):
        return value if top else argparse.SUPPRESS

    g.add_argument("--json", action="store_true", default=d(False), help="print results as JSON on stdout")
    g.add_argument("--no-input", action="store_true", default=d(False),
                   help="never prompt; fail (exit 2) if input is missing")
    g.add_argument("-y", "--yes", action="store_true", default=d(False), help="confirm changes without asking")
    g.add_argument("-n", "--dry-run", action="store_true", default=d(False), help="show what would change, change nothing")
    g.add_argument("--device", metavar="SERIAL", default=d(None),
                   help="TV to use: an adb serial or IP:PORT (default: found automatically)")
    g.add_argument("--no-color", action="store_true", default=d(False), help="no colors (also NO_COLOR)")
    g.add_argument("-v", "--verbose", action="store_true", default=d(False), help="show adb commands on stderr")
    return p


def build_parser():
    parent = _global_flags(top=False)
    parser = argparse.ArgumentParser(
        prog="q6ctl", description=DESCRIPTION, epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter, parents=[_global_flags(top=True)],
    )
    parser.add_argument("--version", action="version", version=f"q6ctl {__version__}")
    parser.set_defaults(_path=())
    sub = parser.add_subparsers(title="commands", metavar="COMMAND")

    def add(subs, path, help_, func=None, **kw):
        p = subs.add_parser(path[-1], help=help_, description=help_, parents=[parent], **kw)
        p.set_defaults(_path=path, _func=func)
        SUBPARSERS[path] = p
        return p

    def group(path, help_):
        p = add(sub, path, help_)
        return p.add_subparsers(title="commands", metavar="COMMAND", required=True)

    add(sub, ("status",), "show the TV's state: connection, Home app, DNS, energy mode, debloat, tweaks", cmd_status)

    p = add(sub, ("connect",), "find the TV and connect (pairs if it no longer trusts this PC)", cmd_connect)
    p.add_argument("--pair", action="store_true",
                   help="pair now; the code comes from Q6CTL_PAIR_CODE, stdin, or a prompt")

    g = group(("launcher",), "make Projectivy the Home app, or restore Google TV's")
    add(g, ("launcher", "set"), "make Projectivy the Home app by disabling the stock launcher", cmd_launcher_set)
    add(g, ("launcher", "restore"), "re-enable the stock Google TV launcher", cmd_launcher_restore)

    g = group(("debloat",), "disable, remove or suspend pre-installed TCL apps, or bring them back")
    p = add(g, ("debloat", "apply"), "disable, remove or suspend catalogued TCL apps that are still active", cmd_debloat_apply)
    p.add_argument("packages", nargs="*", metavar="PACKAGE", help="only these catalog packages")
    p.add_argument("--category", choices=debloat.categories(), help="only this catalog category")
    p = add(g, ("debloat", "restore"), "bring back catalogued apps that are disabled, removed or suspended",
            cmd_debloat_restore)
    p.add_argument("packages", nargs="*", metavar="PACKAGE")
    p.add_argument("--all", action="store_true", help="every disabled or removed catalogued app")

    g = group(("apps",), "the app list (configs/apps.json) and the TV's apps: compare, sync, install, "
              "update, add, drop, sideload and uninstall")
    add(g, ("apps", "list"), "every app, and how the TV compares to the list: ok, not installed, "
        "or not in list", cmd_apps_list)
    add(g, ("apps", "sync"), "make the TV match the list: install what's missing, update GitHub apps "
        "(apps not in the list are left alone)", cmd_apps_sync)
    p = add(g, ("apps", "install"), "install apps from the list: GitHub apps directly, "
            "Play Store apps by opening their page on the TV", cmd_apps_install)
    p.add_argument("names", nargs="*", metavar="NAME", help="app name from the list, or part of it")
    p.add_argument("--force", action="store_true", help="reinstall even if up to date")
    p.add_argument("--asset", help="release file to use (part of its name) when the pick is ambiguous")
    add(g, ("apps", "update"), "update every installed GitHub app (the Play Store updates the rest)",
        cmd_apps_update)
    p = add(g, ("apps", "add"), "add installed apps to the app list, so a new or reset TV gets them too",
            cmd_apps_add)
    p.add_argument("packages", nargs="*", metavar="PACKAGE", help="package name (see `apps list`)")
    p.add_argument("--all", action="store_true", help="every installed app that isn't in the list")
    p.add_argument("--repo", metavar="OWNER/NAME", help="install it from this GitHub repo's releases")
    p.add_argument("--name", help="name in the list (default: its Play Store name, or the repo name)")
    p = add(g, ("apps", "drop"), "take apps out of the list (they stay on the TV)", cmd_apps_drop)
    p.add_argument("names", nargs="*", metavar="NAME", help="app name or package from the list")
    p = add(g, ("apps", "sideload"), "install local APK files", cmd_apps_sideload)
    p.add_argument("files", nargs="*", metavar="FILE", help="APK path, or a file name in the APK folder")
    p.add_argument("--all", action="store_true", help="every APK in the APK folder")
    p.add_argument("--dir", help="APK folder (default: Q6CTL_APK_DIR, or the data folder)")
    p = add(g, ("apps", "uninstall"), "uninstall an app you installed (not reversible); "
            "it stays in the list until `apps drop`", cmd_apps_uninstall)
    p.add_argument("package", nargs="?", metavar="PACKAGE")

    g = group(("wallpapers",), "video and image wallpapers for Projectivy")
    p = add(g, ("wallpapers", "list"), "compare the wallpapers folder with the TV", cmd_wallpapers_list)
    p.add_argument("--dir", help="wallpapers folder (default: Q6CTL_WALLPAPERS_DIR, or the data folder)")
    p = add(g, ("wallpapers", "push"), "copy wallpapers to the TV (all, if no FILE)", cmd_wallpapers_push)
    p.add_argument("files", nargs="*", metavar="FILE")
    p.add_argument("--dir", help="wallpapers folder")
    p.add_argument("--force", action="store_true", help="push even if the TV has a same-size copy")
    p.add_argument("--verify", action="store_true", help="md5-check each file after pushing")
    p = add(g, ("wallpapers", "pull"), "copy wallpapers from the TV to the wallpapers folder (all, if no NAME)",
            cmd_wallpapers_pull)
    p.add_argument("names", nargs="*", metavar="NAME")
    p.add_argument("--dir", help="wallpapers folder")
    p.add_argument("--force", action="store_true", help="replace a local file of the same name that differs")
    p = add(g, ("wallpapers", "sync"), "copy each side's missing wallpapers to the other (nothing is replaced)",
            cmd_wallpapers_sync)
    p.add_argument("--dir", help="wallpapers folder")
    p = add(g, ("wallpapers", "remove"), "delete wallpapers from the TV (local copies stay)", cmd_wallpapers_remove)
    p.add_argument("names", nargs="*", metavar="NAME")

    g = group(("backups",), "copy apps' own backups between the TV and this PC "
              "(Projectivy settings, SmartTube settings, TV Bro bookmarks)")
    p = add(g, ("backups", "list"), "each app's latest backup, on the TV or this PC", cmd_backups_list)
    p.add_argument("apps", nargs="*", metavar="APP", choices=list(backups.APPS), help=", ".join(backups.APPS))
    p.add_argument("--all", action="store_true", help="list older backups too")
    p = add(g, ("backups", "pull"), "copy each app's latest backup from the TV to this PC "
            "(make it in the app first)", cmd_backups_pull)
    p.add_argument("apps", nargs="*", metavar="APP", choices=list(backups.APPS), help=", ".join(backups.APPS))
    p.add_argument("--all", action="store_true", help="copy older backups on the TV too")
    p = add(g, ("backups", "push"), "copy a backup to the TV for its app to import", cmd_backups_push)
    p.add_argument("app", metavar="APP", choices=list(backups.APPS), help=", ".join(backups.APPS))
    p.add_argument("backup", nargs="?", metavar="BACKUP",
                   help="its name (or part of it) or path on this PC (default: the latest on this PC)")

    g = group(("dns",), "ad blocking with Private DNS (DNS-over-TLS)")
    p = add(g, ("dns", "set"), "use a DNS-over-TLS provider (default from the provider list)", cmd_dns_set)
    p.add_argument("hostname", nargs="?", metavar="HOSTNAME")
    add(g, ("dns", "off"), "back to Android's default DNS", cmd_dns_off)

    g = group(("energy",), "what stays on the network while the TV is in standby")
    p = add(g, ("energy", "set"), "set the energy mode (TV Settings > Power & Energy > Energy modes)",
            cmd_energy_set)
    p.add_argument("mode", nargs="?", metavar="MODE", choices=list(energy.MODES),
                   help="low: network off in standby (Wireless debugging turns off then); "
                        "optimized: networked standby, Wake-on-LAN; increased: always connected")

    g = group(("tweaks",), "faster animations, screensaver off")
    p = add(g, ("tweaks", "apply"), "apply tweaks (all, if no KEY)", cmd_tweaks_apply)
    p.add_argument("keys", nargs="*", metavar="KEY", help=", ".join(tweaks.TWEAKS))
    p = add(g, ("tweaks", "reset"), "put tweaked settings back to the TV's stock values", cmd_tweaks_reset)
    p.add_argument("keys", nargs="*", metavar="KEY")

    return parser


def equivalent(args):
    """The command a script would run to do what the menu just did."""
    sp = SUBPARSERS[args._path]
    parts = ["q6ctl", *args._path]
    positionals = []
    for a in sp._actions:
        if a.dest in GLOBAL_DESTS or a.dest.startswith("_"):
            continue
        v = getattr(args, a.dest, None)
        if not a.option_strings:
            if v:
                positionals += [str(x) for x in v] if isinstance(v, list) else [str(v)]
        elif isinstance(a, argparse._StoreTrueAction):
            if v:
                parts.append(a.option_strings[-1])
        elif v not in (None, a.default):
            parts += [a.option_strings[-1], str(v)]
    if ui.confirmed:
        parts.append("--yes")
    return shlex.join(parts + positionals)


def _command_separator(argv):
    """Drop a `--` that comes before a command name, as in `q6ctl -- status`.

    POSIX lets `--` end the options before any operand, the command name
    included, but argparse's subparsers then reject `--` as a command. A `--`
    after the full command (before its own operands) is left to argparse,
    except a last one with nothing after it, which argparse rejects for a
    command that takes no operands: it ends the options and changes nothing."""
    argv = list(argv)
    if argv and argv[-1] == "--":
        argv.pop()
    path, i = (), 0
    while i < len(argv):
        children = {p[len(path)] for p in SUBPARSERS if len(p) > len(path) and p[:len(path)] == path}
        if not children:
            break
        token = argv[i]
        if token == "--":
            if i + 1 < len(argv) and argv[i + 1] in children:
                del argv[i]
                continue
            break
        if token == "--device":
            i += 2
            continue
        if token.startswith("-"):
            i += 1
            continue
        if token not in children:
            break
        path += (token,)
        i += 1
    return argv


def _set_options(args):
    ui.opts.json = args.json
    ui.opts.no_input = args.no_input
    ui.opts.yes = args.yes
    ui.opts.dry_run = args.dry_run
    ui.opts.verbose = args.verbose
    ui.opts.color = not args.no_color


def run(args):
    """Run one parsed command. Returns the exit code."""
    ui.emitted = ui.cancelled = False
    try:
        args._func(args)
        return 0
    except ui.Q6Error as e:
        ui.cancelled = isinstance(e, ui.Cancelled)
        return _error(str(e), e.exit_code, plain=isinstance(e, ui.Cancelled))
    except BrokenPipeError:
        raise
    except (URLError, socket.timeout, http.client.HTTPException) as e:
        return _error(f"network: {e}", 1)
    except OSError as e:
        return _error(str(e), 1)


def _error(message, code, plain=False):
    ui.write(message if plain else ui.red(f"error: {message}", sys.stderr), "info" if plain else "error")
    # With --json, one document on stdout: the error, unless results were
    # already printed (their per-item statuses show what failed).
    if ui.opts.json and not ui.emitted:
        import json

        ui.write(json.dumps({"ok": False, "error": message, "exit_code": code}), "result")
    return code


def main(argv=None):
    parser = build_parser()
    try:
        args = parser.parse_args(_command_separator(sys.argv[1:] if argv is None else argv))
        _set_options(args)
        if not args._path:
            if ui.interactive():
                from . import menu

                return menu.run(parser, args.device)
            parser.print_usage(sys.stderr)
            print("error: no command given (the menu needs a terminal). "
                  "See `q6ctl --help` for the commands.", file=sys.stderr)
            return 2
        return run(args)
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    except ModuleNotFoundError as e:
        # The clone's pyproject.toml gained a dependency that the installed
        # tool doesn't have yet (editable installs don't re-sync on their own).
        if e.name and e.name.partition(".")[0] == "q6ctl":
            raise
        print(f"error: the module {e.name!r} is missing. Run `uv tool install -e .` in the q6ctl "
              "folder to install new dependencies, then try again.", file=sys.stderr)
        return 1
    except BrokenPipeError:
        # stdout closed early (e.g. `q6ctl status --json | head`): exit quietly.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 1


if __name__ == "__main__":
    sys.exit(main())
