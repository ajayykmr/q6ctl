"""Defect fixes and bookkeeping that don't need a TV."""

import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from q6ctl import adb, apps, backups, connect, debloat, dns, launcher, paths, tweaks, ui, wallpapers


def result(stdout="", returncode=0, stderr=""):
    return types.SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)


class TempState(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()


class WallpaperNames(unittest.TestCase):
    def test_rejects_paths(self):
        for bad in ["../x.mp4", "../../Download/x", "a/b.mp4", "a\\b.mp4", "..", ".", ""]:
            with self.subTest(bad), self.assertRaises(ui.UsageError):
                wallpapers.check_name(bad)

    def test_remove_never_reaches_adb_with_a_path(self):
        with mock.patch.object(wallpapers.adb, "shell") as shell:
            with self.assertRaises(ui.UsageError):
                wallpapers.remove(["ok.mp4", "../../Download/secret"])
            shell.assert_not_called()

    def test_plain_names_with_spaces_are_quoted(self):
        self.assertEqual(wallpapers.check_name("rain (4K).mp4"), "rain (4K).mp4")
        self.assertIn("'", wallpapers._remote("rain (4K).mp4"))


class WallpaperPull(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def _local(self, name, size):
        with open(os.path.join(self.dir, name), "wb") as f:
            f.write(b"x" * size)

    def test_plan(self):
        self._local("same.mp4", 3)
        self._local("other.mp4", 2)
        on_tv = {"new.mp4": 5, "same.mp4": 3, "other.mp4": 4, "c:d.mp4": 1, "a\\b.mp4": 1}
        plan = {n: a for n, a, _ in wallpapers.plan_pull(
            ["new.mp4", "same.mp4", "other.mp4", "gone.mp4", "c:d.mp4", "a\\b.mp4"], self.dir, on_device=on_tv)}
        self.assertEqual(plan, {"new.mp4": "pull", "same.mp4": "already-here", "other.mp4": "differs",
                                "gone.mp4": "not-on-tv", "c:d.mp4": "unsafe-name", "a\\b.mp4": "unsafe-name"})
        forced = wallpapers.plan_pull(["same.mp4", "other.mp4"], self.dir, force=True, on_device=on_tv)
        self.assertEqual([a for _, a, _ in forced], ["pull", "pull"])

    def test_pull_lands_under_its_name(self):
        def fake_pull(remote, local, **k):
            self.assertTrue(os.path.basename(str(local)).endswith(".part"))
            with open(local, "wb") as f:
                f.write(b"data")
            return result()

        with mock.patch.object(wallpapers.adb, "pull", fake_pull):
            r = wallpapers.pull([("a.mp4", "pull", 4)], self.dir)
        self.assertEqual(r[0]["status"], "pulled")
        self.assertEqual(sorted(os.listdir(self.dir)), ["a.mp4"])

    def test_failed_pull_leaves_nothing(self):
        def fake_pull(remote, local, **k):
            with open(local, "wb") as f:
                f.write(b"da")
            return result(returncode=1, stderr="connection lost")

        with mock.patch.object(wallpapers.adb, "pull", fake_pull):
            r = wallpapers.pull([("a.mp4", "pull", 4)], self.dir)
        self.assertEqual((r[0]["status"], r[0]["detail"]), ("failed", "connection lost"))
        self.assertEqual(os.listdir(self.dir), [])

    def test_skipped_files_never_reach_adb(self):
        with mock.patch.object(wallpapers.adb, "pull") as pull:
            r = wallpapers.pull([("b.mp4", "differs", 4)], self.dir)
        pull.assert_not_called()
        self.assertEqual(r[0]["status"], "differs")


class DnsChecks(unittest.TestCase):
    def test_hostname_validation(self):
        self.assertEqual(dns.check_hostname("dns.adguard.com"), "dns.adguard.com")
        for bad in ["dns.adguard.com; reboot", "a b", "-x", "a..b", ""]:
            with self.subTest(bad), self.assertRaises(ui.UsageError):
                dns.check_hostname(bad)

    def test_one_default(self):
        self.assertEqual(dns.default_hostname(), "dns.adguard-dns.com")

    def test_tv_resolves(self):
        cases = [
            (result("1 packets transmitted, 1 received", 0), True),
            (result("1 packets transmitted, 0 received", 1), True),   # no reply, but resolved
            (result("", 2, "ping: unknown host x"), False),
        ]
        for res, expected in cases:
            with self.subTest(res), mock.patch.object(dns.adb, "shell", lambda *a, _r=res, **k: _r), \
                    mock.patch.object(dns.time, "sleep", lambda s: None):
                self.assertEqual(dns.tv_resolves(attempts=2), expected)


class DnsSafety(TempState):
    def test_failed_probe_changes_nothing(self):
        with mock.patch.object(dns, "probe_dot", lambda h: (False, "blocked")), \
                mock.patch.object(dns.adb, "shell") as shell:
            with self.assertRaises(ui.Failure):
                dns.enable("dns.adguard.com")
            shell.assert_not_called()

    def test_tv_check_failure_reverts(self):
        writes = []
        with mock.patch.object(dns, "probe_dot", lambda h: (True, "ok")), \
                mock.patch.object(dns, "current", lambda: (None, None)), \
                mock.patch.object(dns, "tv_resolves", lambda: False), \
                mock.patch.object(dns.adb, "shell", lambda cmd, **k: writes.append(cmd) or result()):
            with self.assertRaises(ui.Failure):
                dns.enable("dns.adguard.com")
        self.assertIn("settings delete global private_dns_mode", writes)

    def test_half_written_change_is_put_back(self):
        writes = []

        def shell(cmd, **k):
            writes.append(cmd)
            if "private_dns_specifier dns.example.org" in cmd:
                raise dns.adb.AdbError("connection lost")
            return result()

        with mock.patch.object(dns, "probe_dot", lambda h: (True, "ok")), \
                mock.patch.object(dns, "current", lambda: ("opportunistic", None)), \
                mock.patch.object(dns.adb, "shell", shell):
            with self.assertRaises(dns.adb.AdbError):
                dns.enable("dns.example.org")
        self.assertEqual(writes[-2:], ["settings put global private_dns_mode opportunistic",
                                       "settings delete global private_dns_specifier"])


class DebloatState(unittest.TestCase):
    inv = {
        "installed": {"a.disabled", "b.pending", "d.pending_uninstall"},
        "disabled": {"a.disabled"},
        "known": {"a.disabled", "b.pending", "c.uninstalled", "d.pending_uninstall"},
        "user": set(),
    }

    def test_states(self):
        cases = [
            ({"id": "a.disabled", "action": "disable"}, "done"),
            ({"id": "b.pending", "action": "disable"}, "pending"),
            ({"id": "c.uninstalled", "action": "uninstall"}, "done"),
            ({"id": "d.pending_uninstall", "action": "uninstall"}, "pending"),
            ({"id": "e.absent", "action": "disable"}, "absent"),
        ]
        for entry, expected in cases:
            with self.subTest(entry["id"]):
                self.assertEqual(debloat.entry_state(entry, self.inv), expected)

    def test_plan_never_includes_blocked(self):
        inv = {"installed": set(debloat.HARD_BLOCKED), "disabled": set(),
               "known": set(debloat.HARD_BLOCKED), "user": set()}
        self.assertFalse({r["id"] for r in debloat.plan(inv)} & debloat.HARD_BLOCKED)


class OwnerOnly(unittest.TestCase):
    """q6ctl reads the owner's (user 0) packages, whether or not the TV has
    profile users too."""

    def test_package_lists_ask_for_user_0(self):
        cmds = []
        with mock.patch.object(adb, "shell_lines", lambda c, **k: cmds.append(c) or ["package:a"]):
            self.assertEqual(adb.pm_list_packages("-d"), ["a"])
        self.assertEqual(cmds, ["pm list packages -d --user 0"])

    def test_version_only_when_installed_for_user_0(self):
        dumpsys = ("    versionName=2.0\n    User 0: ceDataInode=0 installed={0} hidden=false\n"
                   "    User 10: ceDataInode=5 installed=true hidden=false\n")
        with mock.patch.object(adb, "shell", lambda c, **k: result(dumpsys.format("true"))):
            self.assertEqual(adb.package_version_name("x"), "2.0")
        with mock.patch.object(adb, "shell", lambda c, **k: result(dumpsys.format("false"))):
            self.assertIsNone(adb.package_version_name("x"))

    def test_other_users(self):
        users = ["Users:", "\tUserInfo{0:Owner:4c13} running", "\tUserInfo{10:new_user:1010}"]
        with mock.patch.object(adb, "shell_lines", lambda c, **k: users):
            self.assertEqual(adb.other_users(), [{"id": 10, "name": "new_user"}])


class MissingAdb(unittest.TestCase):
    def setUp(self):
        adb._adb_path = None
        self.addCleanup(setattr, adb, "_adb_path", None)

    def test_without_terminal_names_yes(self):
        with mock.patch.object(adb.shutil, "which", lambda n: None), \
                mock.patch.object(adb, "_own_adb", lambda: Path("/nonexistent/adb")), \
                mock.patch.object(ui, "interactive", lambda: False), \
                mock.patch.object(ui.opts, "yes", False):
            with self.assertRaises(ui.UsageError) as cm:
                adb._adb_binary()
        self.assertIn("--yes", str(cm.exception))

    def test_uses_its_own_copy(self):
        with tempfile.TemporaryDirectory() as d:
            own = Path(d) / "adb"
            own.write_text("")
            with mock.patch.object(adb.shutil, "which", lambda n: None), \
                    mock.patch.object(adb, "_own_adb", lambda: own):
                self.assertEqual(adb._adb_binary(), str(own))


class DebloatSuspend(unittest.TestCase):
    DUMPSYS = ("== a.on\n    User 0: ceDataInode=1 installed=true hidden=false suspended=true enabled=0\n"
               "== b.off\n    User 0: ceDataInode=2 installed=true hidden=false suspended=false enabled=0\n")

    def test_reads_the_user_line_of_each_package(self):
        cmds = []
        with mock.patch.object(debloat.adb, "shell", lambda c, **k: cmds.append(c) or result(self.DUMPSYS)):
            self.assertEqual(debloat.suspended({"b.off", "a.on", "bad;name"}), {"a.on"})
        self.assertEqual(len(cmds), 1)
        self.assertNotIn("bad;name", cmds[0])

    def test_states(self):
        inv = {"installed": {"a.on", "b.off"}, "disabled": set(), "suspended": {"a.on"},
               "known": {"a.on", "b.off", "c.removed"}, "user": set()}
        for pkg, expected in (("a.on", "done"), ("b.off", "pending"), ("c.removed", "done"), ("d.absent", "absent")):
            with self.subTest(pkg):
                self.assertEqual(debloat.entry_state({"id": pkg, "action": "suspend"}, inv), expected)

    def test_apply_suspends_and_checks(self):
        cmds = []
        with mock.patch.object(debloat.adb, "shell", lambda c, **k: cmds.append(c) or result(
                "Package b.off new suspended state: true")), \
                mock.patch.object(debloat, "suspended", lambda pkgs: set()):
            r = debloat.apply([{"id": "b.off", "action": "suspend", "state": "pending"}])
        self.assertEqual(cmds, ["pm suspend --user 0 b.off"])
        self.assertEqual(r[0]["status"], "failed")  # pm said yes, but it isn't suspended

    def test_restore_unsuspends(self):
        inv = {"installed": {"a.on"}, "disabled": set(), "suspended": {"a.on"}, "known": {"a.on"}, "user": set()}
        with mock.patch.object(debloat, "load_catalog", lambda: [{"id": "a.on", "action": "suspend"}]):
            rows = debloat.restorable(inv)
        self.assertEqual([(r["id"], r["state"]) for r in rows], [("a.on", "suspended")])
        cmds = []
        with mock.patch.object(debloat.adb, "shell", lambda c, **k: cmds.append(c) or result("")), \
                mock.patch.object(debloat.adb, "pm_list_packages", lambda f="": [] if f == "-d" else ["a.on"]), \
                mock.patch.object(debloat, "suspended", lambda pkgs: set()):
            r = debloat.restore(rows[0])
        self.assertEqual(cmds, ["pm unsuspend --user 0 a.on", "pm enable --user 0 a.on"])
        self.assertEqual(r["status"], "restored")


class DebloatRestore(TempState):
    CATALOG = [{"id": "a.disabled", "action": "disable"}, {"id": "b.active", "action": "disable"},
               {"id": "c.removed", "action": "uninstall"}, {"id": "d.skipped", "action": "skip"},
               {"id": "e.absent", "action": "uninstall"},
               {"id": "com.google.android.apps.tv.launcherx", "action": "skip"}]
    INV = {"installed": {"a.disabled", "b.active", "d.skipped", "com.google.android.apps.tv.launcherx"},
           "disabled": {"a.disabled", "d.skipped", "com.google.android.apps.tv.launcherx"},
           "known": {"a.disabled", "b.active", "c.removed", "d.skipped", "com.google.android.apps.tv.launcherx"},
           "user": set()}

    def test_restorable_reads_live_state(self):
        with mock.patch.object(debloat, "load_catalog", lambda: self.CATALOG):
            rows = debloat.restorable(self.INV)
        # Skip entries count; absent packages and the Home packages don't.
        self.assertEqual([(r["id"], r["state"]) for r in rows],
                         [("a.disabled", "disabled"), ("c.removed", "removed"), ("d.skipped", "disabled")])

    def test_removed_is_reinstalled_then_enabled(self):
        cmds = []
        with mock.patch.object(debloat.adb, "shell", lambda c, **k: cmds.append(c) or result("Success")), \
                mock.patch.object(debloat.adb, "pm_list_packages", lambda f="": [] if f == "-d" else ["c.removed"]):
            r = debloat.restore({"id": "c.removed", "state": "removed"})
        self.assertEqual(r["status"], "restored")
        self.assertEqual(cmds, ["cmd package install-existing --user 0 c.removed", "pm enable --user 0 c.removed"])

    def test_success_without_the_package_is_a_failure(self):
        with mock.patch.object(debloat.adb, "shell", lambda c, **k: result("Package installed for user")), \
                mock.patch.object(debloat.adb, "pm_list_packages", lambda f="": []):
            r = debloat.restore({"id": "c.removed", "state": "removed"})
        self.assertEqual(r["status"], "failed")


class ReviewFixes(TempState):
    def test_remove_reports_a_missing_wallpaper(self):
        with mock.patch.object(wallpapers, "device_files", lambda: {"a.mp4": 1}), \
                mock.patch.object(wallpapers.adb, "shell") as shell:
            r = wallpapers.remove(["nothere.mp4"])
        self.assertEqual(r[0]["status"], "not-on-tv")
        shell.assert_not_called()

    def test_release_without_apk_fails(self):
        release = {"tag_name": "v1", "assets": [{"name": "notes.txt", "browser_download_url": "x"}]}
        with mock.patch.object(apps, "latest_release", lambda repo: release), \
                mock.patch.object(apps.adb, "package_version_name", lambda p: None):
            r = apps.install_app({"name": "X", "repo": "o/x", "package": "x"})
        self.assertEqual(r["status"], "failed")

    def test_downloaded_apk_is_deleted_after_install(self):
        release = {"tag_name": "v2", "assets": [{"name": "x-universal.apk", "browser_download_url": "u"}]}
        seen = []
        def install(path, check=False):
            seen.append(path)
            self.assertTrue(path.exists())
            return result("Success")
        with mock.patch.object(apps, "latest_release", lambda repo: release), \
                mock.patch.object(apps.adb, "package_version_name", lambda p: None), \
                mock.patch.object(apps.adb, "get_prop", lambda k: "armeabi-v7a"), \
                mock.patch.object(apps, "_download", lambda url, dest: dest.write_bytes(b"apk")), \
                mock.patch.object(apps.adb, "install", install), mock.patch.object(ui, "info"):
            r = apps.install_app({"name": "X", "repo": "o/x", "package": "x"})
        self.assertEqual(r["status"], "installed")
        self.assertFalse(seen[0].exists())
        self.assertFalse(seen[0].parent.exists())

    def test_backup_names_from_the_tv_stay_in_the_folder(self):
        app = backups.APPS["projectivy"]
        with mock.patch.dict(os.environ, {"Q6CTL_DATA_DIR": self.tmp.name}), \
                mock.patch.object(backups, "on_tv", lambda a: [{"name": "..\\..\\x.plbackup", "path": "p"}]), \
                mock.patch.object(backups.adb, "pull") as pull:
            r = backups.pull(app)
        self.assertEqual(r[0]["status"], "skipped-unsafe-name")
        pull.assert_not_called()



class TweaksReset(unittest.TestCase):
    def test_reset_writes_stock_values_with_no_record(self):
        cmds = []
        with mock.patch.object(tweaks.adb, "get_setting", lambda ns, k: "0.5"), \
                mock.patch.object(tweaks.adb, "shell", lambda c, **k: cmds.append(c) or result()):
            r = tweaks.reset("window_animation_scale")
        self.assertEqual(cmds, ["settings put global window_animation_scale 1.0"])
        self.assertEqual((r["from"], r["to"]), ("0.5", "1.0"))

    def test_unset_counts_as_stock(self):
        self.assertTrue(tweaks.is_stock("animator_duration_scale", None))
        self.assertTrue(tweaks.is_stock("screensaver_enabled", "1"))
        self.assertFalse(tweaks.is_stock("screensaver_enabled", "0"))


class ModelCheck(unittest.TestCase):
    def test_other_model_warns_instead_of_refusing(self):
        with mock.patch.object(launcher.adb, "get_prop", lambda k: "G08"):
            self.assertIsNone(launcher.model_warning())
        with mock.patch.object(launcher.adb, "get_prop", lambda k: "X99"):
            self.assertIn("own risk", launcher.model_warning())


class Mdns(unittest.TestCase):
    OUT = ("List of discovered mdns services\n"
           "adb-TESTSERIAL-abc123\t_adb-tls-pairing._tcp\t10.0.0.9:38153\n"
           "adb-TESTSERIAL-abc123\t_adb-tls-connect._tcp\t10.0.0.9:39271\n"
           "adb-TESTSERIAL\t_adb._tcp\t10.0.0.9:5555\n")

    def test_parses_both_ports(self):
        with mock.patch.object(connect.adb, "run", lambda *a, **k: result(self.OUT)):
            tvs = connect.mdns_tvs()
        self.assertEqual(tvs, [{"host": "10.0.0.9", "name": "adb-TESTSERIAL-abc123",
                                "connect_port": "39271", "pairing_port": "38153"}])

    def test_empty(self):
        with mock.patch.object(connect.adb, "run", lambda *a, **k: result("List of discovered mdns services\n")):
            self.assertEqual(connect.mdns_tvs(), [])


class Dedupe(unittest.TestCase):
    def test_one_tv_under_two_names(self):
        # As seen on the TV: get-serialno echoes the transport name back, while
        # ro.serialno is the same under both names.
        def run(args, check=False, timeout=10):
            if "get-serialno" in args:
                return result(args[1])
            return result("180TEST\n")
        names = ["adb-TEST-abc._adb-tls-connect._tcp", "10.0.0.9:41000"]
        with mock.patch.object(connect.adb, "run", run):
            self.assertEqual(connect._dedupe(names), ["10.0.0.9:41000"])

    def test_two_tvs_stay_two(self):
        serials = {"10.0.0.9:1": "AAA", "10.0.0.10:1": "BBB"}
        with mock.patch.object(connect.adb, "run", lambda args, **k: result(serials[args[1]])):
            self.assertEqual(sorted(connect._dedupe(list(serials))), sorted(serials))


class Discovery(unittest.TestCase):
    MDNS_NAME = "adb-TEST-abc._adb-tls-connect._tcp"

    def test_uses_a_tv_adb_connects_while_discovery_lags(self):
        # As seen: `adb mdns services` listed nothing at first, then adb
        # attached the TV on its own under its mDNS service name.
        seen = iter([[], [self.MDNS_NAME]])
        with mock.patch.object(connect, "mdns_tvs", lambda: []), \
                mock.patch.object(connect.adb, "attached_serials", lambda: next(seen)), \
                mock.patch.object(connect, "_use", lambda s: s), \
                mock.patch.object(ui, "pause", lambda s: None), \
                mock.patch.object(ui, "info"):
            self.assertEqual(connect._connect_over_network(), self.MDNS_NAME)

    def test_gives_up_after_the_wait(self):
        clock = iter(range(0, 100, 3))
        with mock.patch.object(ui, "interactive", lambda: False), \
                mock.patch.object(connect, "mdns_tvs", lambda: []), \
                mock.patch.object(connect.adb, "attached_serials", lambda: []), \
                mock.patch.object(connect.time, "monotonic", lambda: next(clock)), \
                mock.patch.object(ui, "pause", lambda s: None), \
                mock.patch.object(ui, "info"):
            with self.assertRaises(ui.Failure):
                connect._connect_over_network()

    def test_in_a_terminal_shows_the_setup_steps_and_waits(self):
        clock = iter(range(0, 10000, 3))
        said = []
        tv = {"host": "192.0.2.5", "name": "tv", "connect_port": "40000"}
        with mock.patch.object(ui, "interactive", lambda: True), \
                mock.patch.object(connect, "mdns_tvs", lambda: [tv] if connect.SETUP_STEPS in said else []), \
                mock.patch.object(connect.adb, "attached_serials", lambda: []), \
                mock.patch.object(connect, "_adb_connect", lambda h, p: (True, "")), \
                mock.patch.object(connect, "_use", lambda s: s), \
                mock.patch.object(connect.time, "monotonic", lambda: next(clock)), \
                mock.patch.object(ui, "pause", lambda s: None), \
                mock.patch.object(ui, "info", said.append):
            self.assertEqual(connect._connect_over_network(), "192.0.2.5:40000")
            said.clear()
            with self.assertRaises(ui.Failure):  # the menu's own read doesn't wait
                connect._connect_over_network(guide=False)
            self.assertNotIn(connect.SETUP_STEPS, said)

    def test_address_for_display(self):
        self.assertEqual(connect.address("192.168.88.5:42083"), "192.168.88.5")
        route = "192.168.88.0/24 dev wlan0 proto kernel scope link src 192.168.88.5 \n"
        with mock.patch.object(connect.adb, "shell", lambda c, **k: result(route)):
            self.assertEqual(connect.address(self.MDNS_NAME), "192.168.88.5")


class MenuHeader(unittest.TestCase):
    def test_not_connected_reads_as_one_sentence(self):
        from q6ctl import menu

        with mock.patch.object(menu.connect, "ensure", side_effect=ui.Failure(connect.NOT_FOUND)):
            text, connected = menu._header(None)
        self.assertFalse(connected)
        self.assertIn("Not connected: No TV found on the network.", text)
        self.assertNotIn("Check that", text)


class Confirm(unittest.TestCase):
    def setUp(self):
        ui.opts.yes = False
        ui.opts.no_input = True

    def tearDown(self):
        ui.opts.no_input = False

    def test_needs_yes_without_terminal(self):
        with self.assertRaises(ui.UsageError) as cm:
            ui.confirm("x")
        self.assertEqual(cm.exception.exit_code, 2)

    def test_mild_and_yes_pass(self):
        ui.confirm("x", level="mild")
        ui.opts.yes = True
        try:
            ui.confirm("x", level="severe", word="disable")
        finally:
            ui.opts.yes = False

    def test_missing_input_names_the_flag(self):
        with self.assertRaises(ui.UsageError) as cm:
            ui.select("Pick", [("a", 1)], flag="--thing")
        self.assertIn("--thing", str(cm.exception))


if __name__ == "__main__":
    unittest.main()


class Folders(unittest.TestCase):
    def setUp(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("Q6CTL_")}
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_your_files_live_in_the_clone(self):
        clone = Path(__file__).resolve().parents[1]
        self.assertEqual(paths.clone_dir(), clone)
        self.assertEqual(paths.data_dir(), clone / "data")
        self.assertEqual(paths.wallpapers_dir(), clone / "data" / "wallpapers")
        self.assertEqual(paths.apk_dir(), clone / "data" / "apk")
        self.assertEqual(backups.local_dir(backups.APPS["smarttube"]), clone / "data" / "backups" / "smarttube")

    def test_the_lists_live_in_configs(self):
        clone = Path(__file__).resolve().parents[1]
        self.assertEqual(paths.configs_dir(), clone / "configs")
        self.assertEqual(apps.catalog_path(), clone / "configs" / "apps.json")
        self.assertTrue(debloat.load_catalog())
        self.assertIn("providers", dns.providers())

    def test_outside_a_clone_the_lists_are_missing(self):
        with mock.patch.object(paths, "clone_dir", lambda: None), self.assertRaises(ui.Failure) as cm:
            paths.configs_dir()
        self.assertIn("uv tool install -e .", str(cm.exception))

    def test_outside_a_clone_the_os_data_folder(self):
        with mock.patch.object(paths, "clone_dir", lambda: None):
            self.assertEqual(paths.data_dir(), paths._dirs.user_data_path)

    def test_environment_wins(self):
        with mock.patch.dict(os.environ, {"Q6CTL_DATA_DIR": "/x"}):
            self.assertEqual(paths.data_dir(), Path("/x"))

    def test_downloaded_adb_goes_to_the_cache(self):
        self.assertEqual(adb._own_adb().parent.parent, paths._dirs.user_cache_path)
