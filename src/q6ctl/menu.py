"""The interactive menu: `q6ctl` with no arguments, in a terminal.

One full-screen Textual app. The areas are listed on the left; the right shows
the chosen area as a live table, and single-letter keys act on its rows. Space
marks rows; a key acts on the marked rows, or on the current row when none is
marked (keys that apply or reset in bulk act on every row instead). Each key
runs the same command a script would run, with the rows as its arguments, and
the results line at the bottom shows that command once it succeeds.

Keys: arrows move, Enter opens an area or uses a row, Tab switches between the
list of areas and the table, `/` filters, Esc clears the filter or the marks or
stops a wait for the TV, Ctrl+R reads the TV again, Ctrl+P finds any action by
name, `q` quits and Ctrl-C quits from anywhere. Results are plain text lines,
never color alone, so screen readers can follow them.
"""

import os
import queue
import subprocess
import sys
import threading
import traceback

from rich.text import Text
from textual.app import App, ComposeResult, SystemCommand
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.coordinate import Coordinate
from textual.screen import ModalScreen, Screen
from textual.widgets import (ContentSwitcher, DataTable, Footer, Header, Input, OptionList, RichLog,
                             SelectionList, Static)
from textual.widgets.option_list import Option
from textual.widgets.selection_list import Selection

from . import (adb, apps, backups, cli, connect, debloat, dns, energy, launcher, paths, status, tweaks,
               ui, wallpapers)

# One thing at a time talks to the TV: the status line's read, the areas' reads
# and the commands share connect's state.
_tv = threading.Lock()


def _start(target):
    """Run TV work off the UI thread. A daemon thread, not a Textual worker, so
    quitting never waits for an adb call to finish."""
    threading.Thread(target=target, daemon=True).start()


def _status_line(s):
    d, mode = s["device"], s["energy_mode"]
    deb = s["debloat"]
    return " · ".join([
        f"{d['model']} {d['address']}",
        f"Home {s['home']['home']}",
        f"DNS {s['dns']['hostname'] or s['dns']['mode']}",
        f"Energy {energy.MODES[mode]['label'] if mode in energy.MODES else energy.describe(mode)}",
        f"Debloat {deb['done']} done, {deb['pending']} pending",
    ])


def _header(device):
    """(status line, connected)."""
    try:
        connect.ensure(device, guide=False)  # the TV area's `c` guides
        return _status_line(status.gather()), True
    except ui.Q6Error as e:
        return f"Not connected: {_first_line(e)}. Open TV and press c to connect.", False


def _first_line(error):
    return str(error).splitlines()[0].split(". ")[0].rstrip(".:")


# --- areas -------------------------------------------------------------------

class Area(Vertical):
    """One area: a hint line, a filter, a table of rows and a detail line.

    fetch() reads the rows on a background thread and returns (rows, hint).
    A row is a dict with "key" and "cells" (one per COLUMNS entry) plus
    whatever the area's actions need."""

    NAME = ""
    COLUMNS = ()
    SHOW_HEADER = True
    MULTI = True            # rows can be marked with Space
    AFFECTS_STATUS = True   # its commands can change the status line
    COMMANDS = ()           # action names that run a command

    BINDINGS = [Binding("space", "mark", "Mark", show=False),
                Binding("ctrl+a", "mark_all", "Mark all", show=False),
                Binding("slash", "filter", "Filter")]

    def __init__(self):
        super().__init__(id=f"area-{type(self).__name__.lower()}")
        self.rows, self.marks = [], set()
        self.filter_text = ""
        self.base_hint = ""
        self.in_use = None
        self.loaded = self.loading = self.stale = False

    def compose(self) -> ComposeResult:
        yield Static("Reading the TV...", classes="hint", markup=False)
        yield Input(placeholder="Filter rows (Enter keeps it, Esc clears it)", classes="filter")
        table = DataTable(cursor_type="row", zebra_stripes=False, show_header=self.SHOW_HEADER)
        if self.MULTI:
            table.add_column(" ", key="mark", width=1)
        for i, name in enumerate(self.COLUMNS):
            table.add_column(name, key=f"c{i}")
        yield table
        yield Static(classes="detail", markup=False)

    # Reading, on a background thread.
    def fetch(self):
        return [], ""

    def after_fetch(self):
        """Slow extras (network), filled in after the table is shown."""

    # Showing, on the UI thread.
    def show(self, rows, hint):
        self.rows = rows
        keys = {r["key"] for r in rows}
        self.marks &= keys
        self.loaded, self.loading, self.stale = True, False, False
        self.base_hint = hint
        self.render_rows()

    # The hint: what the area is, then what its keys do right now.
    def hint_text(self):
        return self.base_hint

    def scope_text(self):
        """What the keys that take several rows act on, given the marks and
        the filter, so "all" is never a surprise."""
        return ""

    def quick_text(self):
        """What the area's one-key action (s) does, whatever is marked or filtered."""
        return ""

    def update_hint(self):
        if not self.loaded:
            return
        lines = (self.hint_text(), self.quick_text(), self.scope_text()) if self.rows else (self.hint_text(),)
        self.query_one(".hint", Static).update(Text("\n".join(t for t in lines if t)))

    def pool(self):
        """The rows a key acts on: the marked ones, or else every row shown."""
        return self.marked() if self.marks else self.visible()

    def narrowing(self):
        return " matching the filter" if self.filter_text else ""

    def visible(self):
        needle = self.filter_text.lower()
        return [r for r in self.rows if not needle or needle in " ".join(map(str, r["cells"])).lower()]

    def render_rows(self):
        table = self.query_one(DataTable)
        current = self.current()
        table.clear()
        for row in self.visible():
            mark = ["●" if row["key"] in self.marks else " "] if self.MULTI else []
            table.add_row(*mark, *(c if isinstance(c, Text) else Text(str(c)) for c in row["cells"]), key=row["key"])
        keys = [r["key"] for r in self.visible()]
        if current and current["key"] in keys:
            table.move_cursor(row=keys.index(current["key"]), animate=False)
        self.show_detail(self.current())
        self.update_hint()

    def current(self):
        table = self.query_one(DataTable)
        if not table.row_count:
            return None
        key = table.coordinate_to_cell_key(Coordinate(table.cursor_row, 0)).row_key.value
        return next((r for r in self.rows if r["key"] == key), None)

    def marked(self):
        return [r for r in self.rows if r["key"] in self.marks]

    def targets(self, keep=lambda r: True):
        """The marked rows, or else the current row, that `keep` accepts."""
        if self.marks:
            return [r for r in self.marked() if keep(r)]
        row = self.current()
        return [row] if row and keep(row) else []

    def describe(self, row):
        return ""

    def show_detail(self, row):
        self.query_one(".detail", Static).update(Text(self.describe(row) if row else ""))

    def on_data_table_row_highlighted(self, event):
        self.show_detail(next((r for r in self.rows if r["key"] == event.row_key.value), None))

    def on_data_table_row_selected(self, event):
        event.stop()
        self.use()

    def use(self):
        """Enter on a row; areas that pick one thing override it."""

    def say(self, message):
        self.app.notify(message, severity="warning")

    # Keys.
    def check_action(self, action, parameters):
        if action in self.COMMANDS:
            return not self.app.busy
        return True

    def action_mark(self):
        row = self.current()
        if not self.MULTI or row is None:
            return
        self.marks ^= {row["key"]}
        table = self.query_one(DataTable)
        table.update_cell(row["key"], "mark", "●" if row["key"] in self.marks else " ")
        table.action_cursor_down()
        self.update_hint()

    def action_mark_all(self):
        if not self.MULTI:
            return
        keys = {r["key"] for r in self.visible()}
        self.marks = set() if keys <= self.marks else self.marks | keys
        self.render_rows()

    def action_filter(self):
        field = self.query_one(".filter", Input)
        field.add_class("shown")
        field.focus()

    def on_input_changed(self, event):
        self.filter_text = event.value
        self.render_rows()

    def on_input_submitted(self, event):
        self.query_one(DataTable).focus()

    def clear(self):
        """Esc: the filter first, then the marks. False if there was neither."""
        field = self.query_one(".filter", Input)
        if field.has_class("shown"):
            field.value = ""
            field.remove_class("shown")
            self.filter_text = ""
            self.render_rows()
            self.query_one(DataTable).focus()
            return True
        if self.marks:
            self.marks = set()
            self.render_rows()
            return True
        return False

    def run(self, label, argv):
        self.app.run_command(self, label, argv)


def _n(count, word, plural=None):
    """3 files, 1 file."""
    return f"{count} {word if count == 1 else plural or word + 's'}"


def _tick(done):
    return "✓ " if done else "  "


class AppsArea(Area):
    NAME = "Apps"
    COLUMNS = ("APP", "INSTALLED", "STATE", "SOURCE")
    COMMANDS = ("sync", "install", "update", "add", "drop", "uninstall", "sideload")
    BINDINGS = [Binding("s", "sync", "Sync"), Binding("i", "install", "Install"), Binding("u", "update", "Update"),
                Binding("a", "add", "List it"), Binding("r", "drop", "Unlist"),
                Binding("d", "uninstall", "Uninstall"), Binding("l", "sideload", "Load APKs")]
    MARKS = {"ok": "✓ ok", "missing": "↓ not installed", "unlisted": "+ not in list"}

    def fetch(self):
        rows = apps.overview()
        for r in rows:
            r["key"] = r["package"] or r["name"]
            r["cells"] = self.cells(r)
        count = {s: sum(r["state"] == s for r in rows) for s in apps.STATES}
        hint = (f"{count['ok'] + count['missing']} apps in your list ({apps.catalog_path()}): "
                f"{count['missing']} not installed. {count['unlisted']} installed but not in it. "
                "s makes the TV match the list.")
        return rows, hint

    def update_tag(self, r):
        """The newer GitHub release for an installed app, or None."""
        tag = self.app.latest.get(r["repo"]) if r["repo"] else None
        if tag and tag != "?" and r["installed"] and not apps.is_up_to_date(r["installed"], tag):
            return tag
        return None

    def cells(self, r):
        name = self.app.titles.get(r["package"]) if not r["listed"] else None
        state = f"↑ update {self.update_tag(r)}" if self.update_tag(r) else self.MARKS[r["state"]]
        return [name or r["name"], r["installed"] or "-", state, apps.source_text(r)]

    def after_fetch(self):
        """Newest GitHub releases, and readable names for apps not in the list
        (from their Play Store page), once per session."""
        for repo in {r["repo"] for r in self.rows if r["repo"]} - set(self.app.latest):
            try:
                self.app.latest[repo] = apps.latest_release(repo).get("tag_name") or "?"
            except Exception:  # offline or rate-limited: no update shown
                self.app.latest[repo] = "?"
        for package in {r["package"] for r in self.rows if not r["listed"]} - set(self.app.titles):
            try:
                self.app.titles[package] = apps.play_title(package)
            except Exception:
                self.app.titles[package] = None
        self.app.call_from_thread(self.refresh_cells)

    def refresh_cells(self):
        for r in self.rows:
            r["cells"] = self.cells(r)
        self.render_rows()

    def describe(self, r):
        text = {"ok": "In your list and on the TV.",
                "missing": "In your list, not on the TV: i installs it, r drops it from the list.",
                "unlisted": "On the TV, not in your list: a adds it, d uninstalls it."}[r["state"]]
        if self.update_tag(r):
            text = "A newer release is out: u updates it."
        if r["source"] == "play":
            text += " The Play Store keeps it updated."
        return f"{r['package']} · {text}"

    def action_sync(self):
        self.run("sync", ["apps", "sync"])

    def action_install(self):
        rows = self.targets(lambda r: r["listed"])
        if not rows:
            return self.say("Install works on apps in your list.")
        self.run("install", ["apps", "install", *[r["name"] for r in rows]])

    @staticmethod
    def updatable(r):
        return bool(r["listed"] and r["repo"] and r["installed"])

    def scope_text(self):
        if self.marks:
            m = self.marked()
            parts = [f"i installs {sum(r['listed'] for r in m)}",
                     f"u updates {sum(map(self.updatable, m))} (installed GitHub apps)",
                     f"a adds {sum(r['state'] == 'unlisted' for r in m)} to the list",
                     f"r drops {sum(r['listed'] for r in m)} from it"]
            return (f"Of the {_n(len(m), 'marked app')}: {', '.join(parts)}. Others are skipped; "
                    "d uninstalls only the current app. Esc clears the marks.")
        n = sum(map(self.updatable, self.visible()))
        return (f"No rows marked: i, a, r and d work on the current app; "
                f"u updates all {_n(n, 'installed GitHub app')}{self.narrowing()}; s works on your whole list. "
                "Mark rows (Space) to pick several.")

    def action_update(self):
        if not self.marks and not self.filter_text:
            return self.run("update", ["apps", "update"])
        rows = [r for r in self.pool() if self.updatable(r)]
        if not rows:
            return self.say("Update works on installed apps from GitHub. The Play Store updates the rest.")
        self.run("update", ["apps", "install", *[r["name"] for r in rows]])

    def action_add(self):
        rows = self.targets(lambda r: r["state"] == "unlisted")
        if not rows:
            return self.say("Add works on apps you installed that aren't in your list (+ not in list).")
        self.run("add to list", ["apps", "add", *[r["package"] for r in rows]])

    def action_drop(self):
        rows = self.targets(lambda r: r["listed"])
        if not rows:
            return self.say("Drop works on apps in your list.")
        self.run("drop from list", ["apps", "drop", *[r["name"] for r in rows]])

    def action_uninstall(self):
        row = self.current()
        if row is None or not row["installed"]:
            return self.say("Uninstall works on one installed app: move to it first.")
        self.run("uninstall", ["apps", "uninstall", row["package"]])

    def action_sideload(self):
        self.run("sideload", ["apps", "sideload"])


class DebloatArea(Area):
    NAME = "Debloat"
    COLUMNS = ("PACKAGE", "CATEGORY", "ACTION", "RISK", "STATE")
    COMMANDS = ("sync", "apply", "restore")
    BINDINGS = [Binding("s", "sync", "Debloat all"), Binding("a", "apply", "Apply"), Binding("r", "restore", "Restore"),
                Binding("c", "category", "Category")]

    def __init__(self):
        super().__init__()
        self.category = None
        self.absent = 0

    def fetch(self):
        inv = debloat.live_inventory()
        plan = debloat.plan(inv)
        undone = {r["id"]: r["state"] for r in debloat.restorable(inv)}
        rows = []
        for p in plan:
            if p["state"] == "absent":
                continue
            done = p["state"] == "done"
            state = undone.get(p["id"], "done") if done else "pending"
            rows.append({**p, "key": p["id"], "done": done,
                         "cells": [_tick(done) + p["id"], p["category"], p["action"], p["risk"], state]})
        self.absent = len(plan) - len(rows)
        return rows, ""

    def hint_text(self):
        shown = self.visible()
        done = sum(r["done"] for r in shown)
        return (f"Category: {self.category or 'all'} (c changes it) · {done} done · {len(shown) - done} pending"
                + (f" · {self.absent} catalogued packages aren't on this TV" if self.absent else ""))

    def scope_text(self):
        if self.marks:
            n = sum(not r["done"] for r in self.marked())
            k = sum(r["done"] for r in self.marked())
            apply = (f"a applies the {_n(n, 'marked pending row')} only" if n
                     else "None of the marked rows is pending: a does nothing")
            restore = f"r restores the {_n(k, 'marked applied row')}" if k else "r does nothing (no marked row is applied)"
            return f"{apply}; {restore}. Esc clears the marks."
        n = sum(not r["done"] for r in self.visible())
        narrowed = [w for w, on in (("in this category", self.category), ("matching the filter", self.filter_text)) if on]
        where = f" {' and '.join(narrowed)}" if narrowed else ""
        apply = f"No rows marked: a applies all {_n(n, 'pending row')}{where}" if n else "Nothing pending here: a does nothing"
        return f"{apply}; r restores only the current row. Mark rows (Space) to pick several."

    def visible(self):
        return [r for r in super().visible() if not self.category or r["category"] == self.category]

    def describe(self, r):
        return r["note"]

    def action_category(self):
        names = [None] + sorted({r["category"] for r in self.rows})
        self.category = names[(names.index(self.category) + 1) % len(names)] if self.category in names else None
        self.render_rows()

    def quick_text(self):
        n = sum(not r["done"] for r in self.rows)
        return (f"s debloats all {_n(n, 'pending package')}, whatever is marked or shown." if n
                else "s: nothing to debloat, every package in the list is done.")

    def action_sync(self):
        if all(r["done"] for r in self.rows):
            return self.say("Nothing pending: everything in the debloat list is done.")
        self.run("debloat all", ["debloat", "apply"])

    def action_apply(self):
        rows = [r for r in self.pool() if not r["done"]]
        if not rows:
            return self.say("Nothing pending" + (" among the marked rows." if self.marks else "."))
        self.run("apply", ["debloat", "apply", *[r["id"] for r in rows]])

    def action_restore(self):
        rows = self.targets(lambda r: r["done"])
        if not rows:
            return self.say("Restore works on applied rows (✓): move to one or mark them.")
        self.run("restore", ["debloat", "restore", *[r["id"] for r in rows]])


class WallpapersArea(Area):
    NAME = "Wallpapers"
    COLUMNS = ("FILE", "ON THIS PC", "ON TV", "STATE")
    AFFECTS_STATUS = False
    COMMANDS = ("sync", "push", "pull", "delete")
    BINDINGS = [Binding("s", "sync", "Sync both ways"), Binding("p", "push", "Copy to TV"), Binding("l", "pull", "Copy to this PC"),
                Binding("d", "delete", "Delete from TV")]
    STATES = {"on TV": "✓ on both", "not pushed": "→ this PC only", "TV only": "← TV only", "differs": "≠ differs"}

    def fetch(self):
        folder = paths.wallpapers_dir(None)
        rows = [{**w, "key": w["name"], "path": folder / w["name"], "cells": [w["name"], cli._mb(w["local_size"]), cli._mb(w["device_size"]),
                                                  self.STATES.get(w["state"], w["state"])]}
                for w in wallpapers.status(folder)]
        return rows, f"This PC: {folder}\nTV:      {wallpapers.DEVICE_DIR}"

    def describe(self, r):
        state = {"not pushed": "p copies it to the TV.", "TV only": "l copies it to this PC.",
                 "differs": "The copies differ in size."}.get(r["state"], "")
        return " ".join(t for t in (state, "Enter opens it on this PC." if r["local_size"] is not None else "") if t)

    def use(self):
        r = self.current()
        if not r:
            return
        if r["local_size"] is None:
            return self.say(f"{r['name']} is only on the TV: l copies it to this PC first.")
        try:
            open_file(r["path"])
        except OSError as e:
            self.say(f"Couldn't open {r['path']}: {e}")

    def scope_text(self):
        pool = self.pool()
        new = sum(r["local_size"] is not None and r["device_size"] is None for r in pool)
        missing = sum(r["device_size"] is not None and r["local_size"] is None for r in pool)
        on_tv = sum(r["device_size"] is not None for r in pool)
        if self.marks:
            return (f"Of the {_n(len(pool), 'marked file')}: p copies {new} to the TV, l copies {missing} to this PC, "
                    f"d deletes {on_tv} from the TV. Files already on both are skipped. Esc clears the marks.")
        return (f"No rows marked: p copies the {_n(new, 'file')}{self.narrowing()} only on this PC to the TV; "
                f"l copies the {_n(missing, 'file')}{self.narrowing()} only on the TV to this PC; "
                "d deletes only the current file. Mark rows (Space) to pick several.")

    def quick_text(self):
        to_tv = sum(r["local_size"] is not None and r["device_size"] is None for r in self.rows)
        to_pc = sum(r["device_size"] is not None and r["local_size"] is None for r in self.rows)
        differs = sum(r["state"] == "differs" for r in self.rows)
        return (f"s syncs both ways: {_n(to_tv, 'file')} to the TV, {_n(to_pc, 'file')} to this PC"
                + ("; 1 file that differs stays as it is." if differs == 1 else
                   f"; {differs} files that differ stay as they are." if differs else "."))

    def action_sync(self):
        self.run("sync both ways", ["wallpapers", "sync"])

    def action_push(self):
        if not self.marks and not self.filter_text:
            return self.run("push new", ["wallpapers", "push"])
        rows = [r for r in self.pool() if r["local_size"] is not None]
        if not rows:
            return self.say("None of these files is on this PC.")
        self.run("push", ["wallpapers", "push", *[r["name"] for r in rows]])

    def action_pull(self):
        if not self.marks and not self.filter_text:
            return self.run("pull all", ["wallpapers", "pull"])
        rows = [r for r in self.pool() if r["device_size"] is not None]
        if not rows:
            return self.say("None of these files is on the TV.")
        self.run("pull", ["wallpapers", "pull", *[r["name"] for r in rows]])

    def action_delete(self):
        rows = self.targets(lambda r: r["device_size"] is not None)
        if not rows:
            return self.say("Delete works on files that are on the TV.")
        self.run("delete from TV", ["wallpapers", "remove", *[r["name"] for r in rows]])


def open_file(path):
    """Open a file in this PC's default app for it, without waiting and
    without letting the app write over the menu."""
    if sys.platform == "win32":
        os.startfile(path)
        return
    opener = "open" if sys.platform == "darwin" else "xdg-open"
    subprocess.Popen([opener, str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


class BackupsArea(Area):
    NAME = "Backups"
    COLUMNS = ("APP", "BACKUP", "DATE", "ON THIS PC", "ON TV")
    AFFECTS_STATUS = False
    COMMANDS = ("pull", "push")
    BINDINGS = [Binding("b", "pull", "Copy to this PC"), Binding("r", "push", "Copy to TV"),
                Binding("o", "older", "Older backups")]

    def __init__(self):
        super().__init__()
        self.show_all = False

    def fetch(self):
        rows, steps = [], []
        for app in backups.APPS.values():
            found = backups.merged(app)
            for b in found:
                rows.append({"key": f"{app.key}/{b['name']}", "app": app, "name": b["name"], "local": b["local"],
                             "latest": b["latest"], "on_tv": b["tv"] is not None,
                             "cells": [app.name, b["name"], backups.when(b["time"]),
                                       "✓" if b["local"] else "-", "✓" if b["tv"] else "-"]})
            if not any(b["tv"] for b in found) and backups.installed(app):
                steps.append(f"  {app.export}")
        hint = ("Each app makes and imports its own backup on the TV; q6ctl copies them between the TV and "
                f"{paths.data_dir() / 'backups'}.")
        if steps:
            hint += "\nNo backup on the TV yet for these. Make one with the remote, then press Ctrl+R:\n" + "\n".join(steps)
        return rows, hint

    def hint_text(self):
        older = sum(not r["latest"] for r in self.rows)
        if self.show_all:
            line = "Showing every backup, newest first. o shows only the latest of each app."
        else:
            line = f"Showing the latest backup of each app. o shows the {older} older ones too." if older else ""
        return self.base_hint + (f"\n{line}" if line else "")

    def pull_apps(self):
        """The apps b copies backups of: the marked rows' apps, or else every
        app shown (None: every app)."""
        if self.marks:
            return sorted({r["app"].key for r in self.marked()})
        return sorted({r["app"].key for r in self.visible()}) if self.filter_text else None

    def scope_text(self):
        keys = self.pull_apps()
        copies = 0
        for k in keys if keys is not None else backups.APPS:
            on_tv = [r for r in self.rows if r["app"].key == k and r["on_tv"]]  # newest first
            copies += sum(r["local"] is None for r in (on_tv if self.show_all else on_tv[:1]))
        names = ", ".join(backups.APPS[k].name for k in keys or [])
        whose = (f"the marked apps' ({names})" if self.marks else
                 f"the shown apps' ({names})" if keys is not None else "each app's")
        what = "backups on the TV, older ones too," if self.show_all else "newest backup on the TV"
        return (f"{'Marked rows' if self.marks else 'No rows marked'}: b copies {whose} {what} to this PC "
                f"unless it's here already ({_n(copies, 'file')} to copy); r copies only the current backup to the TV."
                + (" Esc clears the marks." if self.marks else ""))

    def visible(self):
        return [r for r in super().visible() if self.show_all or r["latest"]]

    def describe(self, r):
        app = r["app"]
        return f"{app.name}: {app.what}." + (f" {app.note}" if app.note else "")

    def action_older(self):
        self.show_all = not self.show_all
        self.render_rows()

    def action_pull(self):
        keys = self.pull_apps()
        if keys == []:
            return self.say("No backups shown: clear the filter first.")
        self.run("copy to this PC", ["backups", "pull", *(keys or []), *(["--all"] if self.show_all else [])])

    def action_push(self):
        row = self.current()
        if row is None or row["local"] is None:
            return self.say("Copying to the TV needs a backup on this PC: press b first.")
        self.run("copy to TV", ["backups", "push", row["app"].key, row["name"]])


class DnsArea(Area):
    NAME = "DNS"
    COLUMNS = ("PROVIDER", "HOSTNAME")
    MULTI = False
    COMMANDS = ("use",)
    BINDINGS = [Binding("enter", "use", "Use")]

    def fetch(self):
        data = dns.providers()
        mode, spec = dns.current()
        in_use = spec if mode == "hostname" else None
        known = {p["hostname"] for p in data["providers"].values() if p["hostname"]}
        rows = []
        for pid, p in data["providers"].items():
            host = p["hostname"] or (in_use if in_use and in_use not in known else None)
            using = bool(in_use) and host == in_use
            rows.append({"key": pid, "hostname": p["hostname"], "custom": not p["hostname"],
                         "cells": [("● " if using else "○ ") + p["label"], host or "(asks for it)"]})
        rows.append({"key": "off", "hostname": None, "custom": False,
                     "cells": [("● " if not in_use else "○ ") + "Off (Android's default)", ""]})
        self.in_use = in_use
        return rows, "● is the one in use. Enter switches to the current row. The TV's DNS is checked before and after."

    def use(self):
        if self.app.busy:
            return
        row = self.current()
        if row is None:
            return
        if row["key"] == "off":
            return self.run("off", ["dns", "off"])
        if not row["custom"]:
            return self.run(f"use {row['hostname']}", ["dns", "set", row["hostname"]])
        default = self.in_use or ""
        self.run("use a custom hostname",
                 lambda: ["dns", "set", ui.text("DNS-over-TLS hostname:", flag="HOSTNAME", default=default)])

    def action_use(self):
        self.use()


class EnergyArea(Area):
    NAME = "Energy"
    COLUMNS = ("MODE", "IN STANDBY", "WIRELESS DEBUGGING AFTER STANDBY")
    MULTI = False
    COMMANDS = ("use",)
    BINDINGS = [Binding("enter", "use", "Switch")]

    def fetch(self):
        now = energy.current()
        rows = [{"key": k, "cells": [("● " if k == now else "○ ") + m["label"], m["standby"], m["debugging"]]}
                for k, m in energy.MODES.items()]
        hint = "What stays on the network while the TV is in standby. ● is the one in use. Enter switches to the current row."
        if now not in energy.MODES:
            hint += f"\nNow: {energy.describe(now)}."
        return rows, hint

    def use(self):
        row = self.current()
        if row and not self.app.busy:
            self.run(f"switch to {row['key']}", ["energy", "set", row["key"]])

    def action_use(self):
        self.use()


class TweaksArea(Area):
    NAME = "Tweaks"
    COLUMNS = ("SETTING", "NOW", "TWEAK", "STOCK")
    AFFECTS_STATUS = False
    COMMANDS = ("sync", "apply", "reset")
    BINDINGS = [Binding("s", "sync", "Tweak all"), Binding("a", "apply", "Apply"), Binding("r", "reset", "Reset")]

    def fetch(self):
        now = tweaks.status()
        rows = []
        for key, spec in tweaks.TWEAKS.items():
            value = now.get(key)
            rows.append({"key": key, "cells": [_tick(value == spec["value"]) + spec["label"], value or "default",
                                               spec["value"], spec["stock"]]})
        return rows, ""

    def scope_text(self):
        if self.marks:
            return f"a applies and r resets the {_n(len(self.marks), 'marked setting')} only. Esc clears the marks."
        return (f"No rows marked: a applies and r resets all {_n(len(self.visible()), 'setting')}{self.narrowing()}. "
                "Mark rows (Space) to pick some.")

    def keys(self):
        return [r["key"] for r in self.pool()]

    def quick_text(self):
        return f"s applies all {_n(len(self.rows), 'setting')}, whatever is marked or shown."

    def action_sync(self):
        self.run("tweak all", ["tweaks", "apply", *[r["key"] for r in self.rows]])

    def action_apply(self):
        self.run("apply", ["tweaks", "apply", *self.keys()])

    def action_reset(self):
        self.run("reset", ["tweaks", "reset", *self.keys()])


class HomeArea(Area):
    NAME = "Home"
    COLUMNS = ("PART", "STATE")
    MULTI = False
    COMMANDS = ("set", "restore")
    BINDINGS = [Binding("a", "set", "Make Projectivy Home"), Binding("r", "restore", "Restore Google TV")]

    def fetch(self):
        st = launcher.state()
        projectivy_state = ("not installed" if not st["projectivy_installed"] else
                            "installed, preferred Home app" if st["projectivy_preferred"] else
                            "installed, not the preferred Home app")
        rows = [
            {"key": "projectivy", "cells": [_tick(st["projectivy_preferred"]) + "Projectivy", projectivy_state]},
            {"key": "launcherx", "cells": ["  Google TV launcher", st[launcher.STOCK_LAUNCHER]]},
            {"key": "setupwraith", "cells": ["  Its recovery screen", st[launcher.SETUP_WRAITH]]},
        ]
        return rows, f"Home: {st['home']}"

    def describe(self, row):
        return cli.LAUNCHER_COSTS

    def action_set(self):
        self.run("make Projectivy the Home app", ["launcher", "set"])

    def action_restore(self):
        self.run("restore the Google TV home screen", ["launcher", "restore"])


class TvArea(Area):
    NAME = "TV"
    COLUMNS = ("", "")
    SHOW_HEADER = False
    MULTI = False
    COMMANDS = ("connect", "pair")
    BINDINGS = [Binding("c", "connect", "Connect"), Binding("p", "pair", "Pair again")]

    def fetch(self):
        info = connect.device_info()
        wifi = adb.get_setting("global", "adb_wifi_enabled")
        items = [("TV", f"{info['model']} ({info['codename']})"), ("Android", info["android"]),
                 ("Address", info["address"]), ("Wireless debugging", "on" if wifi == "1" else "off"),
                 ("Energy mode", energy.describe(energy.current()))]
        return ([{"key": k, "cells": [k, v]} for k, v in items],
                "c connects again (and walks you through it if the TV isn't found); "
                "p pairs again when the TV no longer trusts this PC.")

    def action_connect(self):
        self.run("connect", ["connect"])

    def action_pair(self):
        self.run("pair again", ["connect", "--pair"])


AREAS = (AppsArea, DebloatArea, WallpapersArea, BackupsArea, DnsArea, EnergyArea, TweaksArea, HomeArea, TvArea)


# --- main screen -------------------------------------------------------------

class Sidebar(OptionList):
    BINDINGS = [Binding("enter", "select", "Open")]


class MainScreen(Screen):
    BINDINGS = [
        Binding("escape", "escape", "Back", show=False),
        Binding("ctrl+r", "reload", "Refresh"),
        Binding("L", "toggle_log", "Results"),
        Binding("q", "app.quit", "Quit"),
        *(Binding(str(i + 1), f"goto({i})", show=False) for i in range(len(AREAS))),
    ]

    def compose(self) -> ComposeResult:
        self.sub_title = AREAS[0].NAME
        yield Header(icon="")
        yield Static(self.app.header, id="statusline", markup=False)
        with Horizontal(id="main"):
            yield Sidebar(*(Option(Text(f"{i + 1} {a.NAME}"), id=str(i)) for i, a in enumerate(AREAS)),
                          id="sidebar", markup=False)
            with ContentSwitcher(initial=self.app.areas[0].id, id="areas"):
                yield from self.app.areas
        yield Static("", id="state", markup=False)
        yield RichLog(wrap=True, min_width=20, id="log")
        yield Footer(compact=True)

    def on_mount(self):
        self.query_one(RichLog).can_focus = False
        self.app.areas[0].query_one(DataTable).focus()

    def area(self):
        return self.app.areas[int(self.query_one(Sidebar).highlighted or 0)]

    def on_option_list_option_highlighted(self, event):
        area = self.app.areas[int(event.option_id)]
        self.query_one(ContentSwitcher).current = area.id
        self.sub_title = area.NAME
        if not area.loaded or area.stale:
            self.app.load_area(area)

    def on_option_list_option_selected(self, event):
        event.stop()
        self.app.areas[int(event.option_id)].query_one(DataTable).focus()

    def action_goto(self, index):
        self.query_one(Sidebar).highlighted = index
        self.app.areas[index].query_one(DataTable).focus()

    def action_escape(self):
        if self.app.busy:
            ui.stop.set()
            self.app.set_state("Stopping when the command next waits for the TV...")
            return
        area = self.area()
        if not area.clear():
            self.query_one(Sidebar).focus()

    def action_reload(self):
        self.app.latest.clear()
        self.app.refresh_header()
        self.app.load_area(self.area())

    def action_toggle_log(self):
        self.query_one(RichLog).toggle_class("expanded")


# --- dialogs -----------------------------------------------------------------

class Checklist(SelectionList):
    BINDINGS = [Binding("space", "select", "Toggle")]


class Field(Input):
    BINDINGS = [Binding("enter", "submit", "OK")]


class Menu(OptionList):
    """An OptionList whose prompts are literal text; option ids are indexes."""

    BINDINGS = [Binding("enter", "select", "Select")]

    def __init__(self, items, **kw):
        super().__init__(*(Option(Text(label), id=str(i)) for i, label in enumerate(items)),
                         markup=False, **kw)


class Dialog(ModalScreen):
    """A question from a running command. Esc cancels it, and so the command."""

    BINDINGS = [Binding("escape", "dismiss(None)", "Cancel")]

    def __init__(self, message):
        super().__init__()
        self.message = message

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            with VerticalScroll(id="message"):
                yield Static(Text(self.message))
            yield from self.body()
        yield Footer()

    def body(self):
        return []


class SelectDialog(Dialog):
    def __init__(self, message, choices, default=None):
        super().__init__(message)
        self.choices = choices
        self.default = default

    def body(self):
        menu = Menu([t for t, _ in self.choices])
        values = [v for _, v in self.choices]
        if self.default in values:
            menu.highlighted = values.index(self.default)
        yield menu

    def on_mount(self):
        self.query_one(Menu).focus()

    def on_option_list_option_selected(self, event):
        event.stop()
        self.dismiss(self.choices[int(event.option_id)][1])


class CheckboxDialog(Dialog):
    # In a SelectionList Enter toggles like Space; here Enter accepts instead.
    BINDINGS = [Binding("enter", "accept", "OK", priority=True)]

    def __init__(self, message, choices, checked):
        super().__init__(message)
        self.choices = choices
        self.checked = checked

    def body(self):
        yield Checklist(*(Selection(Text(t), i, v in self.checked)
                          for i, (t, v) in enumerate(self.choices)))
        # A SelectionList row is one line and cuts long text short, so the
        # highlighted row is shown here in full.
        yield Static(id="full", markup=False)

    def on_mount(self):
        self.query_one(Checklist).focus()

    def on_selection_list_selection_highlighted(self, event):
        self.query_one("#full", Static).update(Text(self.choices[event.selection.value][0]))

    def action_accept(self):
        picked = sorted(self.query_one(Checklist).selected)
        self.dismiss([self.choices[i][1] for i in picked])


class TextDialog(Dialog):
    def __init__(self, message, default="", password=False):
        super().__init__(message)
        self.default = default
        self.password = password

    def body(self):
        yield Field(self.default, password=self.password)

    def on_mount(self):
        self.query_one(Field).focus()

    def on_input_submitted(self, event):
        event.stop()
        self.dismiss(event.value)


class Frontend:
    """ui's prompts, asked in dialogs. Called on a background thread; each call
    blocks until the dialog closes, and returns None if it was cancelled."""

    def __init__(self, app):
        self.app = app

    def _ask(self, dialog):
        if self.app.loose:  # e.g. pairing steps, printed while no command runs
            dialog.message = "\n".join(self.app.loose) + "\n\n" + dialog.message
        answer = queue.Queue(maxsize=1)
        self.app.call_from_thread(self.app.push_screen, dialog, answer.put)
        return answer.get()

    def select(self, message, choices, default=None):
        return self._ask(SelectDialog(message, choices, default))

    def checkbox(self, message, choices, checked):
        return self._ask(CheckboxDialog(message, choices, checked))

    def text(self, message, default=""):
        return self._ask(TextDialog(message, default))

    def secret(self, message):
        return self._ask(TextDialog(message, password=True))

    def confirm(self, question):
        return self._ask(SelectDialog(question, [("No, cancel", False), ("Yes, go ahead", True)]))


# --- app ---------------------------------------------------------------------

class Q6App(App):
    TITLE = "q6ctl"
    # Ctrl-C quits, as in any terminal program, instead of Textual's
    # "press Ctrl-Q to quit" notice.
    BINDINGS = [Binding("ctrl+c", "quit", "Quit", show=False, priority=True)]
    CSS = """
    #statusline { height: auto; padding: 0 1; background: $panel; }
    #statusline.warning { color: $warning; }
    #main { height: 1fr; }
    #sidebar { width: 16; height: 1fr; border: none; border-right: solid $panel; padding: 0; }
    #areas { width: 1fr; height: 1fr; }
    Area { padding: 0 1; height: 1fr; }
    Area > .hint { height: auto; color: $text-muted; margin-bottom: 1; }
    Area > .filter { display: none; }
    Area > .filter.shown { display: block; border: none; height: 1; padding: 0 1; background: $panel; }
    Area > DataTable { height: 1fr; }
    Area > .detail { height: auto; max-height: 3; color: $text-muted; margin-top: 1; }
    #state { height: 1; padding: 0 1; text-style: bold; border-top: solid $panel; }
    #log { height: 7; padding: 0 1; }
    #log.expanded { height: 1fr; }
    Dialog { align: center middle; }
    #dialog { width: 90%; max-width: 100; height: auto; max-height: 90%;
              border: round $accent; padding: 0 1; background: $surface; }
    #message { height: auto; max-height: 12; margin-bottom: 1; }
    #dialog OptionList, #dialog SelectionList { height: auto; max-height: 16; border: none; }
    #full { margin-top: 1; color: $text-muted; }
    /* A filled line like the lists, not Textual's tall bracket border. */
    #dialog Input, #dialog Input:focus { border: none; height: 1; padding: 0 1; background: $panel; }
    """

    def __init__(self, parser, device):
        super().__init__()
        self.theme = "catppuccin-mocha"  # the same palette as the Neovim setup
        self.parser = parser
        self.device = device
        self.header = "Connecting to the TV..."
        self.connected = True  # until the first read says otherwise
        self.busy = False
        self.latest = {}       # GitHub repo -> latest release tag, for this session
        self.titles = {}       # package -> its Play Store name (None: not there), for this session
        self.areas = [cls() for cls in AREAS]
        # Output while no command runs (connecting can mean pairing): it goes
        # to the results log, and into the next dialog's message.
        self.loose = []

    def format_title(self, title, sub_title):
        """The title bar reads like a breadcrumb: q6ctl > Area."""
        return Content(" > ".join(p for p in (title, sub_title) if p))

    async def on_mount(self):
        await self.push_screen(MainScreen())
        self.refresh_header(then=lambda: self.load_area(self.areas[0]))

    def get_system_commands(self, screen):
        """Ctrl+P: every area's actions by name."""
        for index, area in enumerate(self.areas):
            for binding in area.BINDINGS:
                if binding.show and binding.action in area.COMMANDS:
                    yield SystemCommand(f"{area.NAME}: {binding.description}", f"key {binding.key}",
                                        lambda i=index, a=area, b=binding.action: self._palette(i, a, b))
        yield SystemCommand("Quit", "Leave q6ctl", self.exit)

    def main(self):
        return next((s for s in self.screen_stack if isinstance(s, MainScreen)), None)

    def _main_query(self, selector):
        main = self.main()
        return main.query(selector) if main is not None and main.is_mounted else []

    def _palette(self, index, area, action):
        self.main().action_goto(index)
        getattr(area, f"action_{action}")()

    # The status line.
    def refresh_header(self, then=None):
        self._show_header("Reading the TV's state...", self.connected)

        def read():
            with _tv:
                self.loose = []
                text, connected = _header(self.device)
                self.loose = []
            try:
                self.call_from_thread(self._header_read, text, connected, then)
            except RuntimeError:  # the app has quit
                pass

        _start(read)

    def _header_read(self, text, connected, then):
        was = self.connected
        self._show_header(text, connected)
        if then:
            then()
        elif connected and not was:  # just connected: what the areas showed is out of date
            for area in self.areas:
                area.stale = True
            self.load_area(self.main().area())

    def _show_header(self, text, connected):
        self.header, self.connected = text, connected
        for line in self._main_query("#statusline"):
            line.update(Text(text))
            line.set_class(not connected, "warning")

    # Areas.
    def load_area(self, area):
        if area.loading:
            return
        area.loading = True

        def read():
            rows, hint, ok = [], "", False
            with _tv:
                self.loose = []
                try:
                    connect.ensure(self.device, guide=False)
                    rows, hint = area.fetch()
                    ok = True
                except ui.Q6Error as e:
                    hint = f"Not connected: {_first_line(e)}. Open TV and press c to connect."
                except Exception:  # a bug: show it rather than lose it with the thread
                    ui.write(traceback.format_exc().rstrip(), "error")
                    hint = "Reading the TV failed (see the results below). Ctrl+R tries again."
                self.loose = []
            try:
                self.call_from_thread(area.show, rows, hint)
                if ok:
                    area.after_fetch()
            except RuntimeError:  # the app has quit
                pass

        _start(read)

    # Commands.
    def run_command(self, area, label, argv):
        """Run a command for `area`; argv is a list, or a function returning one
        (called on the command's thread, so it can ask in a dialog)."""
        if self.busy:
            self.notify("A command is running. Esc stops it while it waits for the TV.", severity="warning")
            return
        self.busy = True
        self.loose = []
        self.main().refresh_bindings()
        self.set_state(f"{area.NAME}: {label}... Esc stops a wait for the TV.")
        self.write_log(f"{area.NAME}: {label}", "title")

        def work():
            command, cancelled = None, False
            with _tv:
                ui.confirmed = False
                ui.stop.clear()
                try:
                    args = self.parser.parse_args(argv() if callable(argv) else argv)
                    args.device = self.device
                    code = cli.run(args)
                    command, cancelled = cli.equivalent(args), ui.cancelled
                except ui.Cancelled as e:  # a question asked before the command started
                    ui.write(str(e), "info")
                    code, cancelled = 1, True
                except Exception:  # a bug: show it rather than lose it with the thread
                    ui.write(traceback.format_exc().rstrip(), "error")
                    code = 1
            try:
                self.call_from_thread(self._command_done, area, code, command, cancelled)
            except RuntimeError:  # the app has quit
                pass

        _start(work)

    def _command_done(self, area, code, command, cancelled):
        self.busy = False
        if code == 0 and command:
            self.write_log(f"Same thing as a command:  {command}", "debug")
        outcome = "Done." if code == 0 else "Cancelled." if cancelled else f"Failed (exit code {code})."
        self.set_state(f"{area.NAME}: {outcome}")
        self.main().refresh_bindings()
        for other in self.areas:
            other.stale = True
        self.load_area(area)
        if area.AFFECTS_STATUS or not self.connected:
            self.refresh_header()

    def set_state(self, text):
        for line in self._main_query("#state"):
            line.update(Text(text))

    def write_log(self, text, kind):
        theme = self.current_theme  # the theme's own colors, not the terminal's
        style = {"error": f"bold {theme.error}", "warn": theme.warning, "debug": "dim", "title": "bold"}.get(kind, "")
        for log in self._main_query("#log"):
            log.write(Text(text, style=style))

    def sink(self, text, kind):
        """ui's output, from a background thread, into the results log."""
        if not self.busy:
            self.loose.append(text)
        try:
            self.call_from_thread(self.write_log, text, kind)
        except RuntimeError:  # on the UI thread, or the app has quit
            if threading.get_ident() == self._thread_id:
                self.write_log(text, kind)


def run(parser, device=None):
    if not ui.opts.color:
        os.environ["NO_COLOR"] = "1"  # Textual reads it at start
    app = Q6App(parser, device)
    ui.sink, ui.frontend = app.sink, Frontend(app)
    try:
        app.run()
    finally:
        ui.sink = ui.frontend = None
    return 0
