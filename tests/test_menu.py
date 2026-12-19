"""The Textual menu, driven headless with Textual's Pilot. No TV needed: each
area reads fixture rows, and commands are replaced by fakes."""

import unittest
from unittest import mock

from textual.widgets import DataTable

from q6ctl import cli, menu, ui
from q6ctl.menu import CheckboxDialog, MainScreen, SelectDialog, TextDialog


def row(key, *cells, **extra):
    return {"key": key, "cells": list(cells), **extra}


FIXTURES = {
    menu.AppsArea: [
        row("gh.app", "Gh App", "1.0", "↑ update 1.1", "GitHub: o/gh", name="Gh App", package="gh.app", repo="o/gh",
            listed=True, installed="1.0", source="github", state="ok"),
        row("play.app", "Play App", "-", "↓ not installed", "Play Store", name="Play App", package="play.app",
            repo=None, listed=True, installed=None, source="play", state="missing"),
        row("new.app", "new.app", "2.0", "+ not in list", "Play Store", name="new.app", package="new.app",
            repo=None, listed=False, installed="2.0", source="play", state="unlisted"),
    ],
    menu.DebloatArea: [
        row("a.done", "✓ a.done", "tcl-bloat", "disable", "low", "disabled", id="a.done", category="tcl-bloat",
            done=True, note="A note"),
        row("b.pending", "  b.pending", "tcl-bloat", "disable", "low", "pending", id="b.pending",
            category="tcl-bloat", done=False, note=""),
        row("c.pending", "  c.pending", "google-unused", "disable", "low", "pending", id="c.pending",
            category="google-unused", done=False, note=""),
    ],
    menu.DnsArea: [
        row("adguard", "● AdGuard", "dns.adguard-dns.com", hostname="dns.adguard-dns.com", custom=False),
        row("custom", "○ Custom", "(asks for it)", hostname=None, custom=True),
        row("off", "○ Off", "", hostname=None, custom=False),
    ],
    menu.WallpapersArea: [
        row("here.mp4", "here.mp4", "30 MB", "30 MB", "✓ on both", name="here.mp4", path="/w/here.mp4",
            local_size=30, device_size=30, state="on TV"),
        row("tv.mp4", "tv.mp4", "-", "40 MB", "← TV only", name="tv.mp4", path="/w/tv.mp4",
            local_size=None, device_size=40, state="TV only"),
    ],
    menu.BackupsArea: [
        row("smarttube/st-2", "SmartTube", "st-2", "2026-12-19 21:00", "✓", "✓", app=menu.backups.APPS["smarttube"],
            name="st-2", local="/b/st-2", latest=True, on_tv=True),
        row("smarttube/st-1", "SmartTube", "st-1", "2026-12-01 10:00", "✓", "-", app=menu.backups.APPS["smarttube"],
            name="st-1", local="/b/st-1", latest=False, on_tv=False),
        row("tvbro/tv-1.html", "TV Bro", "tv-1.html", "2026-12-19 20:00", "-", "✓", app=menu.backups.APPS["tvbro"],
            name="tv-1.html", local=None, latest=True, on_tv=True),
    ],
    menu.EnergyArea: [row(k, k, "", "") for k in ("low", "optimized", "increased")],
    menu.TweaksArea: [row(k, k, "", "", "") for k in ("window_animation_scale", "screensaver_enabled")],
    menu.TvArea: [row("TV", "TV", "Q6C test")],
}


def area_index(cls):
    return menu.AREAS.index(cls)


class MenuTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ran = []
        patches = [
            mock.patch.object(menu, "_tv", menu.threading.Lock()),  # a stuck thread can't block the next test
            mock.patch.object(menu, "_header", return_value=("Q6C test · Home Projectivy", True)),
            mock.patch.object(menu.connect, "ensure", lambda *a, **k: None),
            mock.patch.object(menu.AppsArea, "after_fetch", lambda self: None),
            mock.patch.object(ui.opts, "no_input", False),
            mock.patch.object(ui.opts, "yes", False),
        ]
        for cls in menu.AREAS:
            rows = FIXTURES.get(cls, [])
            patches.append(mock.patch.object(cls, "fetch", lambda self, rows=rows: ([dict(r) for r in rows], "hint")))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, ui, "sink", None)
        self.addCleanup(setattr, ui, "frontend", None)

    def make_app(self, **fakes):
        """fakes: cli function name -> replacement; the parser is built after
        patching, so it calls them."""
        for name, fake in fakes.items():
            p = mock.patch.object(cli, name, fake)
            p.start()
            self.addCleanup(p.stop)
        self.app = menu.Q6App(cli.build_parser(), None)
        ui.sink, ui.frontend = self.app.sink, menu.Frontend(self.app)
        return self.app

    def record(self, name):
        def fake(args):
            self.ran.append((name, args))
            ui.emit({}, f"{name} ran")
        return fake

    async def until(self, pilot, check, timeout=3.0):
        for _ in range(int(timeout / 0.05)):
            await pilot.pause(0.05)
            if check():
                return
        self.fail("timed out waiting for the menu")

    async def ready(self, pilot, cls=menu.AppsArea):
        await self.until(pilot, lambda: isinstance(self.app.screen, MainScreen))
        if cls is not menu.AppsArea:
            await pilot.press(str(area_index(cls) + 1))
        area = self.area(cls)
        await self.until(pilot, lambda: area.loaded and area.query_one(DataTable).row_count > 0)
        return area

    def area(self, cls):
        return next(a for a in self.app.areas if isinstance(a, cls))

    def log_text(self):
        return "\n".join(line.text for line in self.app.main().query_one("#log").lines)

    def state(self):
        return str(self.app.main().query_one("#state").render())

    async def finished(self, pilot):
        await self.until(pilot, lambda: not self.app.busy and isinstance(self.app.screen, MainScreen))

    # --- layout ----------------------------------------------------------------

    async def test_one_screen_with_status_areas_and_table(self):
        async with self.make_app().run_test(size=(120, 36)) as pilot:
            area = await self.ready(pilot)
            self.assertEqual(self.app.theme, "catppuccin-mocha")
            self.assertIn("Home Projectivy", str(self.app.screen.query_one("#statusline").render()))
            self.assertEqual(area.query_one(DataTable).row_count, 3)
            self.assertEqual(self.app.screen.sub_title, "Apps")

    async def test_number_key_switches_area_without_a_new_screen(self):
        async with self.make_app().run_test(size=(120, 36)) as pilot:
            await self.ready(pilot)
            screen = self.app.screen
            area = await self.ready(pilot, menu.DebloatArea)
            self.assertIs(self.app.screen, screen)
            self.assertEqual(screen.sub_title, "Debloat")
            self.assertTrue(area.display)

    async def test_filter_narrows_rows_and_esc_clears_it(self):
        async with self.make_app().run_test(size=(120, 36)) as pilot:
            area = await self.ready(pilot)
            await pilot.press("slash", *"gh")
            self.assertEqual(area.query_one(DataTable).row_count, 1)
            await pilot.press("escape")
            self.assertEqual(area.query_one(DataTable).row_count, 3)

    # --- keys run commands on the rows -----------------------------------------

    async def test_marked_rows_go_to_the_command_and_its_equivalent_is_shown(self):
        async with self.make_app(cmd_apps_install=self.record("install")).run_test(size=(120, 36)) as pilot:
            await self.ready(pilot)
            await pilot.press("space", "space", "i")  # marks Gh App and Play App
            await self.finished(pilot)
            self.assertEqual(self.ran[0][1].names, ["Gh App", "Play App"])
            self.assertIn("install ran", self.log_text())
            self.assertIn("Same thing as a command:  q6ctl apps install 'Gh App' 'Play App'", self.log_text())
            self.assertIn("Apps: Done.", self.state())

    async def test_without_marks_a_key_acts_on_the_current_row(self):
        async with self.make_app(cmd_apps_add=self.record("add")).run_test(size=(120, 36)) as pilot:
            await self.ready(pilot)
            await pilot.press("down", "down", "a")  # new.app, not in the list
            await self.finished(pilot)
            self.assertEqual(self.ran[0][1].packages, ["new.app"])

    async def test_a_key_that_doesnt_fit_the_row_explains_and_runs_nothing(self):
        async with self.make_app(cmd_apps_add=self.record("add")).run_test(size=(120, 36)) as pilot:
            await self.ready(pilot)
            await pilot.press("a")  # Gh App is already listed
            await pilot.pause(0.2)
            self.assertEqual(self.ran, [])

    async def test_apps_keys_sync_drop_and_refuse_a_missing_app(self):
        async with self.make_app(cmd_apps_sync=self.record("sync"), cmd_apps_drop=self.record("drop"),
                                 cmd_apps_uninstall=self.record("uninstall")).run_test(size=(120, 36)) as pilot:
            await self.ready(pilot)
            await pilot.press("s")
            await self.finished(pilot)
            await pilot.press("down", "r")  # Play App: listed, not installed
            await self.finished(pilot)
            await pilot.press("d")  # Play App isn't installed: nothing to uninstall
            await pilot.pause(0.2)
            self.assertEqual([r[0] for r in self.ran], ["sync", "drop"])
            self.assertEqual(self.ran[1][1].names, ["Play App"])

    async def test_backups_copy_both_ways(self):
        async with self.make_app(cmd_backups_pull=self.record("pull"),
                                 cmd_backups_push=self.record("push")).run_test(size=(120, 36)) as pilot:
            await self.ready(pilot, menu.BackupsArea)
            await pilot.press("b")
            await self.finished(pilot)
            await pilot.press("r")  # SmartTube's latest, st-2, is on this PC
            await self.finished(pilot)
            await pilot.press("down", "r")  # TV Bro's isn't: nothing runs
            await pilot.pause(0.2)
            self.assertEqual([r[0] for r in self.ran], ["pull", "push"])
            self.assertEqual((self.ran[0][1].apps, self.ran[0][1].all), ([], False))
            self.assertEqual((self.ran[1][1].app, self.ran[1][1].backup), ("smarttube", "st-2"))

    async def test_backups_show_the_latest_and_o_shows_older_ones(self):
        async with self.make_app(cmd_backups_pull=self.record("pull"),
                                 cmd_backups_push=self.record("push")).run_test(size=(120, 36)) as pilot:
            area = await self.ready(pilot, menu.BackupsArea)
            self.assertEqual([r["key"] for r in area.visible()], ["smarttube/st-2", "tvbro/tv-1.html"])
            await pilot.press("o")
            self.assertEqual(len(area.visible()), 3)
            await pilot.press("down", "r")  # the older SmartTube backup
            await self.finished(pilot)
            await pilot.press("b")  # copies every backup on the TV while older ones show
            await self.finished(pilot)
            self.assertEqual(self.ran[0][1].backup, "st-1")
            self.assertTrue(self.ran[1][1].all)
            await pilot.press("o")
            self.assertEqual(len(area.visible()), 2)

    async def test_debloat_apply_without_marks_takes_every_pending_row(self):
        async with self.make_app(cmd_debloat_apply=self.record("apply")).run_test(size=(120, 36)) as pilot:
            await self.ready(pilot, menu.DebloatArea)
            await pilot.press("a")
            await self.finished(pilot)
            self.assertEqual(self.ran[0][1].packages, ["b.pending", "c.pending"])

    async def test_debloat_says_what_apply_does(self):
        async with self.make_app().run_test(size=(120, 36)) as pilot:
            area = await self.ready(pilot, menu.DebloatArea)
            self.assertIn("No rows marked: a applies all 2 pending rows;", area.scope_text())
            await pilot.press("c")  # google-unused
            self.assertIn("all 1 pending row in this category;", area.scope_text())
            await pilot.press("c", "c")  # back to all
            await pilot.press("down", "space")  # b.pending
            self.assertIn("a applies the 1 marked pending row only", area.scope_text())
            await pilot.press("escape", "up", "up", "space")  # a.done only (marking moved the cursor down)
            self.assertIn("None of the marked rows is pending", area.scope_text())
            self.assertIn("r restores the 1 marked applied row", area.scope_text())

    async def filter(self, pilot, text):
        await pilot.press("slash", *text, "enter")
        await pilot.pause(0.1)

    async def test_tweaks_apply_takes_only_the_rows_the_filter_shows(self):
        async with self.make_app(cmd_tweaks_apply=self.record("apply")).run_test(size=(120, 36)) as pilot:
            area = await self.ready(pilot, menu.TweaksArea)
            self.assertIn("a applies and r resets all 2 settings.", area.scope_text())
            await self.filter(pilot, "screen")
            self.assertIn("all 1 setting matching the filter", area.scope_text())
            await pilot.press("a")
            await self.finished(pilot)
            self.assertEqual(self.ran[0][1].keys, ["screensaver_enabled"])

    async def test_wallpapers_say_what_push_and_pull_copy(self):
        async with self.make_app(cmd_wallpapers_pull=self.record("pull")).run_test(size=(120, 36)) as pilot:
            area = await self.ready(pilot, menu.WallpapersArea)
            self.assertIn("p copies the 0 files only on this PC", area.scope_text())
            self.assertIn("l copies the 1 file only on the TV", area.scope_text())
            await pilot.press("l")  # no filter, no marks: every file on the TV
            await self.finished(pilot)
            await self.filter(pilot, "here")
            await pilot.press("l")  # the filter shows here.mp4 only
            await self.finished(pilot)
            self.assertEqual([r[1].names for r in self.ran], [[], ["here.mp4"]])

    async def test_apps_update_with_a_filter_takes_the_apps_shown(self):
        async with self.make_app(cmd_apps_update=self.record("update"),
                                 cmd_apps_install=self.record("install")).run_test(size=(120, 36)) as pilot:
            area = await self.ready(pilot, menu.AppsArea)
            self.assertIn("u updates all 1 installed GitHub app;", area.scope_text())
            await pilot.press("u")
            await self.finished(pilot)
            await self.filter(pilot, "Gh")
            await pilot.press("u")
            await self.finished(pilot)
            self.assertEqual([r[0] for r in self.ran], ["update", "install"])
            self.assertEqual(self.ran[1][1].names, ["Gh App"])
            await pilot.press("escape", "space")  # clear the filter, mark Gh App
            self.assertIn("Of the 1 marked app: i installs 1, u updates 1", area.scope_text())

    async def test_backups_say_whose_backups_b_copies(self):
        async with self.make_app(cmd_backups_pull=self.record("pull")).run_test(size=(120, 36)) as pilot:
            area = await self.ready(pilot, menu.BackupsArea)
            self.assertIn("b copies each app's newest backup on the TV to this PC unless it's here already "
                          "(1 file to copy)", area.scope_text())
            await self.filter(pilot, "TV Bro")
            self.assertIn("the shown apps' (TV Bro)", area.scope_text())
            await pilot.press("b")
            await self.finished(pilot)
            self.assertEqual(self.ran[0][1].apps, ["tvbro"])

    async def test_s_is_the_one_key_action_whatever_is_marked(self):
        async with self.make_app(cmd_debloat_apply=self.record("debloat"), cmd_tweaks_apply=self.record("tweaks"),
                                 cmd_wallpapers_sync=self.record("wallpapers")).run_test(size=(120, 36)) as pilot:
            area = await self.ready(pilot, menu.DebloatArea)
            self.assertIn("s debloats all 2 pending packages", area.quick_text())
            await pilot.press("down", "space", "s")  # a mark doesn't narrow s
            await self.finished(pilot)
            area = await self.ready(pilot, menu.TweaksArea)
            await self.filter(pilot, "screen")
            await pilot.press("s")  # nor does a filter
            await self.finished(pilot)
            area = await self.ready(pilot, menu.WallpapersArea)
            self.assertIn("s syncs both ways: 0 files to the TV, 1 file to this PC.", area.quick_text())
            await pilot.press("s")
            await self.finished(pilot)
            self.assertEqual([r[0] for r in self.ran], ["debloat", "tweaks", "wallpapers"])
            self.assertEqual(self.ran[0][1].packages, [])
            self.assertEqual(self.ran[1][1].keys, ["window_animation_scale", "screensaver_enabled"])

    async def test_debloat_category_filter(self):
        async with self.make_app(cmd_debloat_apply=self.record("apply")).run_test(size=(120, 36)) as pilot:
            area = await self.ready(pilot, menu.DebloatArea)
            await pilot.press("c")  # google-unused, alphabetically first
            self.assertEqual(area.query_one(DataTable).row_count, 1)
            await pilot.press("a")
            await self.finished(pilot)
            self.assertEqual(self.ran[0][1].packages, ["c.pending"])

    async def test_enter_uses_the_row(self):
        async with self.make_app(cmd_energy_set=self.record("energy")).run_test(size=(120, 36)) as pilot:
            await self.ready(pilot, menu.EnergyArea)
            await pilot.press("down", "enter")
            await self.finished(pilot)
            self.assertEqual(self.ran[0][1].mode, "optimized")

    async def test_enter_opens_a_wallpaper_on_this_pc(self):
        with mock.patch.object(menu, "open_file") as open_file:
            async with self.make_app().run_test(size=(120, 36)) as pilot:
                await self.ready(pilot, menu.WallpapersArea)
                await pilot.press("enter")
                await pilot.pause()
                open_file.assert_called_once_with("/w/here.mp4")
                await pilot.press("down", "enter")
                await pilot.pause()
                self.assertEqual(open_file.call_count, 1)  # only on the TV: nothing to open
                self.assertIn("l copies it to this PC first", list(self.app._notifications)[-1].message)

    async def test_custom_dns_asks_for_the_hostname(self):
        async with self.make_app(cmd_dns_set=self.record("dns")).run_test(size=(120, 36)) as pilot:
            await self.ready(pilot, menu.DnsArea)
            await pilot.press("down", "enter")
            await self.until(pilot, lambda: isinstance(self.app.screen, TextDialog))
            await pilot.press(*"x.dns.example", "enter")
            await self.finished(pilot)
            self.assertEqual(self.ran[0][1].hostname, "x.dns.example")

    async def test_tweaks_reset_without_marks_takes_all(self):
        async with self.make_app(cmd_tweaks_reset=self.record("reset")).run_test(size=(120, 36)) as pilot:
            await self.ready(pilot, menu.TweaksArea)
            await pilot.press("r")
            await self.finished(pilot)
            self.assertEqual(self.ran[0][1].keys, ["window_animation_scale", "screensaver_enabled"])

    async def test_ctrl_p_lists_every_action(self):
        async with self.make_app().run_test(size=(120, 36)) as pilot:
            await self.ready(pilot)
            commands = [c.title for c in self.app.get_system_commands(self.app.screen)]
            self.assertIn("Tweaks: Apply", commands)
            self.assertIn("Apps: Uninstall", commands)

    # --- confirmations, waits and dialogs ------------------------------------

    async def test_esc_in_a_confirmation_cancels_the_command(self):
        changed = []

        def fake_reset(args):
            ui.confirm("Reset tweaks?")
            changed.append(True)

        async with self.make_app(cmd_tweaks_reset=fake_reset).run_test(size=(120, 36)) as pilot:
            await self.ready(pilot, menu.TweaksArea)
            await pilot.press("r")
            await self.until(pilot, lambda: isinstance(self.app.screen, SelectDialog))
            await pilot.press("escape")
            await self.finished(pilot)
            self.assertEqual(changed, [])
            self.assertIn("Cancelled, nothing changed.", self.log_text())
            self.assertNotIn("Same thing as a command", self.log_text())
            self.assertIn("Tweaks: Cancelled.", self.state())

    async def test_yes_in_a_confirmation_runs_and_adds_yes(self):
        def fake_reset(args):
            ui.confirm("Reset tweaks?")
            ui.emit({}, "reset")

        async with self.make_app(cmd_tweaks_reset=fake_reset).run_test(size=(120, 36)) as pilot:
            await self.ready(pilot, menu.TweaksArea)
            await pilot.press("r")
            await self.until(pilot, lambda: isinstance(self.app.screen, SelectDialog))
            await pilot.press("down", "enter")  # Yes, go ahead
            await self.finished(pilot)
            self.assertIn("--yes", self.log_text())

    async def test_esc_stops_a_wait_for_the_tv(self):
        def waiting(args):
            ui.info("Waiting for the TV...")
            while True:
                ui.pause(0.05)

        async with self.make_app(cmd_connect=waiting).run_test(size=(120, 36)) as pilot:
            await self.ready(pilot, menu.TvArea)
            await pilot.press("c")
            await self.until(pilot, lambda: "Waiting for the TV..." in self.log_text())
            await pilot.press("p")  # another key while it runs does nothing
            self.assertTrue(self.app.busy)
            await pilot.press("escape")
            await self.finished(pilot)
            self.assertIn("Stopped waiting, nothing changed.", self.log_text())
            self.assertIn("TV: Cancelled.", self.state())

    async def test_checkbox_space_toggles_and_enter_accepts(self):
        picked = []

        def fake_sideload(args):
            picked.append(ui.checkbox("Which?", [("a", "A"), ("b", "B"), ("c", "C")], flag="FILE",
                                      checked=["A"]))

        async with self.make_app(cmd_apps_sideload=fake_sideload).run_test(size=(120, 36)) as pilot:
            await self.ready(pilot)
            await pilot.press("l")
            await self.until(pilot, lambda: isinstance(self.app.screen, CheckboxDialog))
            await pilot.press("down", "space", "enter")
            await self.finished(pilot)
        self.assertEqual(picked, [["A", "B"]])

    async def test_secret_is_masked_and_returned(self):
        got = []

        def fake_pair(args):
            got.append(ui.secret("Pairing code:", flag="Q6CTL_PAIR_CODE"))

        async with self.make_app(cmd_connect=fake_pair).run_test(size=(120, 36)) as pilot:
            await self.ready(pilot, menu.TvArea)
            await pilot.press("p")
            await self.until(pilot, lambda: isinstance(self.app.screen, TextDialog))
            self.assertTrue(self.app.screen.query_one("Input").password)
            await pilot.press(*"123456", "enter")
            await self.finished(pilot)
        self.assertEqual(got, ["123456"])

    async def test_pairing_during_the_first_read_shows_its_steps(self):
        codes = []

        def pairing_header(device):
            ui.info("Open Pair device with pairing code on the TV.")
            ui.info("Waiting for the pairing screen...")
            codes.append(ui.secret("Pairing code shown on the TV:", flag="Q6CTL_PAIR_CODE"))
            return "Q6C test", True

        with mock.patch.object(menu, "_header", pairing_header):
            async with self.make_app().run_test(size=(120, 36)) as pilot:
                await self.until(pilot, lambda: isinstance(self.app.screen, TextDialog))
                self.assertIn("Waiting for the pairing screen...", self.app.screen.message)
                await pilot.press(*"123456", "enter")
                await self.until(pilot, lambda: self.app.header == "Q6C test")
        self.assertEqual(codes, ["123456"])

    async def test_not_connected_shows_in_the_status_line_and_the_area(self):
        def offline(*a, **k):
            raise ui.Failure("No TV found on the network. Check that it's on.")

        with mock.patch.object(menu, "_header", return_value=("Not connected: No TV found.", False)), \
                mock.patch.object(menu.connect, "ensure", offline):
            async with self.make_app().run_test(size=(120, 36)) as pilot:
                await self.until(pilot, lambda: self.area(menu.AppsArea).loaded)
                hint = str(self.area(menu.AppsArea).query_one(".hint").render())
                self.assertIn("Not connected: No TV found on the network", hint)
                self.assertIn("press c", hint)

    # --- leaving -----------------------------------------------------------------

    async def test_q_quits(self):
        async with self.make_app().run_test(size=(120, 36)) as pilot:
            await self.ready(pilot)
            await pilot.press("q")
            await pilot.pause()
            self.assertFalse(self.app.is_running)

    async def test_ctrl_c_quits(self):
        async with self.make_app().run_test(size=(120, 36)) as pilot:
            await pilot.press("ctrl+c")
            await pilot.pause()
            self.assertFalse(self.app.is_running)


if __name__ == "__main__":
    unittest.main()


class OpenFile(unittest.TestCase):
    def test_each_os_uses_its_own_opener(self):
        for platform, opener in (("darwin", "open"), ("linux", "xdg-open")):
            with mock.patch.object(menu.sys, "platform", platform), \
                    mock.patch.object(menu.subprocess, "Popen") as popen:
                menu.open_file("/w/a.mp4")
            self.assertEqual(popen.call_args.args[0], [opener, "/w/a.mp4"])
        with mock.patch.object(menu.sys, "platform", "win32"), \
                mock.patch.object(menu.os, "startfile", create=True) as startfile:
            menu.open_file("C:\\w\\a.mp4")
        startfile.assert_called_once_with("C:\\w\\a.mp4")
