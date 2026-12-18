"""Defect fixes and bookkeeping that don't need a TV."""

import os
import tempfile
import types
import unittest
from unittest import mock

from q6ctl import apps, changelog, connect, debloat, dns, launcher, projectivy, ui, wallpapers


def result(stdout="", returncode=0, stderr=""):
    return types.SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)


class TempState(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"Q6CTL_STATE_DIR": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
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


class DnsChecks(unittest.TestCase):
    def test_hostname_validation(self):
        self.assertEqual(dns.check_hostname("dns.adguard.com"), "dns.adguard.com")
        for bad in ["dns.adguard.com; reboot", "a b", "-x", "a..b", ""]:
            with self.subTest(bad), self.assertRaises(ui.UsageError):
                dns.check_hostname(bad)

    def test_one_default(self):
        self.assertEqual(dns.default_hostname(), "dns.adguard.com")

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

    def test_tv_check_failure_reverts_and_logs_it(self):
        writes = []
        with mock.patch.object(dns, "probe_dot", lambda h: (True, "ok")), \
                mock.patch.object(dns, "current", lambda: (None, None)), \
                mock.patch.object(dns, "tv_resolves", lambda: False), \
                mock.patch.object(dns.adb, "shell", lambda cmd, **k: writes.append(cmd) or result()):
            with self.assertRaises(ui.Failure):
                dns.enable("dns.adguard.com")
        self.assertIn("settings delete global private_dns_mode", writes)
        first, revert = changelog.read_module("dns_adblock")
        self.assertEqual(revert["action"], "auto-revert")
        self.assertEqual(revert["reverts"], first["timestamp"])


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

    def test_removed_is_reinstalled_then_enabled_and_logged(self):
        cmds = []
        with mock.patch.object(debloat.adb, "shell", lambda c, **k: cmds.append(c) or result("Success")), \
                mock.patch.object(debloat.adb, "pm_list_packages", lambda f="": [] if f == "-d" else ["c.removed"]):
            r = debloat.restore({"id": "c.removed", "state": "removed"})
        self.assertEqual(r["status"], "restored")
        self.assertEqual(cmds, ["cmd package install-existing --user 0 c.removed", "pm enable --user 0 c.removed"])
        self.assertEqual(changelog.read_module("debloat")[-1]["action"], "restore")

    def test_success_without_the_package_is_a_failure(self):
        with mock.patch.object(debloat.adb, "shell", lambda c, **k: result("Package installed for user")), \
                mock.patch.object(debloat.adb, "pm_list_packages", lambda f="": []):
            r = debloat.restore({"id": "c.removed", "state": "removed"})
        self.assertEqual(r["status"], "failed")
        self.assertEqual(changelog.read_module("debloat"), [])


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
        with mock.patch.dict(os.environ, {"Q6CTL_DATA_DIR": self.tmp.name}), \
                mock.patch.object(projectivy, "remote_backups", lambda: ["/sdcard/Download/..\\..\\x.plbackup"]), \
                mock.patch.object(projectivy.adb, "pull") as pull:
            r = projectivy.pull_new()
        self.assertEqual(r[0]["status"], "skipped-unsafe-name")
        pull.assert_not_called()

    def test_corrupt_changelog_line_is_skipped(self):
        changelog.append({"module": "optimize", "key": "k"})
        with changelog.path().open("a", encoding="utf-8") as f:
            f.write("{not json\n")
        with mock.patch.object(ui, "warn"):
            self.assertEqual(len(changelog.read_all()), 1)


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
