"""The app list (configs/apps.json): Play Store entries, `apps add`, `apps drop`,
`apps sync`, and how the TV compares to the list. No TV needed."""

import io
import json
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from q6ctl import apps, cli, ui


def result(stdout="", returncode=0, stderr=""):
    return types.SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)


class ListFile(unittest.TestCase):
    """Each test gets its own copy of the list, so the real one is never written."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "apps.json"
        self.path.write_text(json.dumps({"_comment": "keep me", "apps": [
            {"name": "Gh", "repo": "o/gh", "package": "gh.app"},
            {"name": "Play", "package": "play.app"},
        ]}))
        patcher = mock.patch.object(apps, "catalog_path", lambda: self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()
        cli._set_options(cli.build_parser().parse_args([]))
        ui.confirmed = False

    def saved(self):
        return json.loads(self.path.read_text())


class PlayStoreInstall(ListFile):
    def test_installed_play_app_is_left_alone(self):
        with mock.patch.object(apps.adb, "package_version_name", lambda p: "1.0"), \
                mock.patch.object(apps.adb, "shell") as shell:
            r = apps.install_app({"name": "Play", "package": "play.app"})
        self.assertEqual(r["status"], "already-installed")
        shell.assert_not_called()

    def test_dry_run_opens_nothing(self):
        with mock.patch.object(apps.adb, "package_version_name", lambda p: None), \
                mock.patch.object(apps.adb, "shell") as shell:
            r = apps.install_app({"name": "Play", "package": "play.app"}, dry_run=True)
        self.assertEqual(r["status"], "would-open-play-store")
        shell.assert_not_called()

    def test_without_a_terminal_opens_the_page_and_returns(self):
        calls = []
        with mock.patch.object(apps.adb, "package_version_name", lambda p: None), \
                mock.patch.object(apps.adb, "shell", lambda cmd, check=True: calls.append(cmd) or result()), \
                mock.patch.object(ui, "interactive", lambda: False):
            r = apps.install_app({"name": "Play", "package": "play.app"})
        self.assertEqual(r["status"], "play-store-opened")
        self.assertEqual(len(calls), 1)
        self.assertIn("market://details?id=play.app", calls[0])

    def test_in_a_terminal_waits_for_the_install(self):
        versions = iter([None, None, "2.0"])
        with mock.patch.object(apps.adb, "package_version_name", lambda p: next(versions)), \
                mock.patch.object(apps.adb, "shell", lambda cmd, check=True: result()), \
                mock.patch.object(ui, "interactive", lambda: True), \
                mock.patch.object(ui, "pause", lambda s: None), mock.patch.object(ui, "info"):
            r = apps.install_app({"name": "Play", "package": "play.app"})
        self.assertEqual(r["status"], "installed")
        self.assertEqual(r["latest"], "2.0")

    def test_update_skips_play_apps(self):
        installed = []
        args = cli.build_parser().parse_args(["apps", "update"])
        cli._set_options(args)
        with mock.patch.object(cli, "_device", lambda a: None), \
                mock.patch.object(apps.adb, "package_version_name", lambda p: "1"), \
                mock.patch.object(cli.apps, "install_app",
                                  lambda e, **k: installed.append(e["name"]) or {"name": e["name"], "status": "up-to-date"}), \
                mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(cli.run(args), 0)
        self.assertEqual(installed, ["Gh"])


class AddAndRemove(ListFile):
    def run_add(self, *argv, installers=None, unlisted=None):
        args = cli.build_parser().parse_args(["apps", "add", *argv])
        cli._set_options(args)
        out = io.StringIO()
        with mock.patch.object(cli, "_device", lambda a: None), \
                mock.patch.object(apps, "installers", lambda: installers or {}), \
                mock.patch.object(apps, "removable_apps", lambda: unlisted or []), \
                mock.patch.object(apps, "play_title", lambda p: f"Title of {p}"), \
                mock.patch.object(ui, "interactive", lambda: False), mock.patch("sys.stdout", out):
            code = cli.run(args)
        return code, out.getvalue()

    def test_adds_play_store_apps_and_keeps_the_file_comment(self):
        code, _ = self.run_add("--all", installers={"new.app": "com.android.vending"},
                               unlisted=["new.app", "play.app"])
        self.assertEqual(code, 0)
        data = self.saved()
        self.assertEqual(data["_comment"], "keep me")
        self.assertEqual(data["apps"][-1], {"name": "Title of new.app", "package": "new.app"})

    def test_apk_without_repo_is_refused_and_nothing_written(self):
        before = self.path.read_text()
        code, out = self.run_add("side.app", installers={"side.app": None})
        self.assertEqual(code, 1)
        self.assertIn("--repo", out)
        self.assertEqual(self.path.read_text(), before)

    def test_repo_adds_a_github_entry(self):
        release = {"tag_name": "v1", "assets": [{"name": "x.apk", "browser_download_url": "u"}]}
        with mock.patch.object(apps, "latest_release", lambda repo: release):
            code, _ = self.run_add("side.app", "--repo", "me/side", "--name", "Side",
                                   installers={"side.app": None})
        self.assertEqual(code, 0)
        self.assertEqual(self.saved()["apps"][-1], {"name": "Side", "repo": "me/side", "package": "side.app"})

    def test_repo_without_apk_is_a_usage_error(self):
        release = {"tag_name": "v1", "assets": [{"name": "notes.txt", "browser_download_url": "u"}]}
        with mock.patch.object(apps, "latest_release", lambda repo: release):
            code, _ = self.run_add("side.app", "--repo", "me/side", installers={"side.app": None})
        self.assertEqual(code, 2)

    def test_dry_run_writes_nothing(self):
        before = self.path.read_text()
        args = ("--all", "--dry-run")
        code, out = self.run_add(*args, installers={"new.app": "com.android.vending"}, unlisted=["new.app"])
        self.assertEqual(code, 0)
        self.assertIn("would-add", out)
        self.assertEqual(self.path.read_text(), before)

    def test_already_listed_is_not_added_twice(self):
        code, _ = self.run_add("play.app", installers={"play.app": "com.android.vending"})
        self.assertEqual(code, 0)
        self.assertEqual([a["package"] for a in self.saved()["apps"]].count("play.app"), 1)

    def run_cmd(self, *argv):
        args = cli.build_parser().parse_args(argv)
        cli._set_options(args)
        out = io.StringIO()
        with mock.patch.object(cli, "_device", lambda a: None), mock.patch.object(ui, "info"), \
                mock.patch.object(ui, "interactive", lambda: False), mock.patch("sys.stdout", out):
            code = cli.run(args)
        return code, out.getvalue()

    def test_uninstall_leaves_the_list_alone(self):
        with mock.patch.object(apps, "check_removable", lambda p: None), \
                mock.patch.object(apps, "uninstall", lambda p: {"package": p, "status": "uninstalled"}):
            code, _ = self.run_cmd("apps", "uninstall", "play.app", "--yes")
        self.assertEqual(code, 0)
        self.assertEqual([a["package"] for a in self.saved()["apps"]], ["gh.app", "play.app"])

    def test_drop_takes_apps_out_of_the_list_only(self):
        with mock.patch.object(apps, "uninstall") as uninstall:
            code, out = self.run_cmd("apps", "drop", "Play")
        self.assertEqual(code, 0)
        uninstall.assert_not_called()
        self.assertEqual([a["package"] for a in self.saved()["apps"]], ["gh.app"])
        self.assertIn("stay on the TV", out)

    def test_drop_matches_a_package_name_too(self):
        code, _ = self.run_cmd("apps", "drop", "gh.app")
        self.assertEqual(code, 0)
        self.assertEqual([a["package"] for a in self.saved()["apps"]], ["play.app"])

    def test_drop_dry_run_writes_nothing(self):
        before = self.path.read_text()
        code, _ = self.run_cmd("apps", "drop", "Play", "--dry-run")
        self.assertEqual(code, 0)
        self.assertEqual(self.path.read_text(), before)

    def test_sync_installs_every_listed_app(self):
        seen = []
        with mock.patch.object(apps, "unlisted_apps", lambda: ["extra.app"]), \
                mock.patch.object(apps, "install_app",
                                  lambda e, **k: seen.append(e["name"]) or {"name": e["name"], "status": "up-to-date"}):
            code, _ = self.run_cmd("apps", "sync")
        self.assertEqual(code, 0)
        self.assertEqual(seen, ["Gh", "Play"])


class Overview(ListFile):
    def test_states_compare_the_tv_with_the_list(self):
        versions = {"gh.app": "1.0", "extra.app": "2.0", "com.netflix.ninja": "9"}
        with mock.patch.object(apps.adb, "package_version_name", lambda p: versions.get(p)), \
                mock.patch.object(apps, "installers", lambda: {"extra.app": apps.PLAY_STORE}), \
                mock.patch.object(apps, "unlisted_apps", lambda: ["extra.app"]), \
                mock.patch.object(apps, "preinstalled_apps", lambda: ["com.netflix.ninja"]):
            rows = {r["package"]: r for r in apps.overview()}
        self.assertEqual({p: r["state"] for p, r in rows.items()},
                         {"gh.app": "ok", "play.app": "missing", "extra.app": "unlisted",
                          "com.netflix.ninja": "preinstalled"})
        self.assertEqual(apps.source_text(rows["gh.app"]), "GitHub: o/gh")
        self.assertEqual(apps.source_text(rows["com.netflix.ninja"]), "Came with the TV")

    def test_preinstalled_means_launchable_and_not_user_installed(self):
        out = "com.netflix.ninja/.Main\ncom.spocky.projengmenu/.Home\ncom.android.tv.settings/.Main\n"
        with mock.patch.object(apps.adb, "shell", lambda c, **k: result(out)), \
                mock.patch.object(apps, "user_apps", lambda: ["com.spocky.projengmenu"]):
            self.assertEqual(apps.preinstalled_apps(), ["com.android.tv.settings", "com.netflix.ninja"])


class RealListIsValid(unittest.TestCase):
    def test_every_entry_has_a_name_and_package(self):
        entries = apps.load_catalog()
        self.assertTrue(entries)
        for e in entries:
            with self.subTest(e.get("name")):
                self.assertTrue(e.get("name"))
                self.assertRegex(e.get("package", ""), r"^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)+$")
        self.assertEqual(len({e["package"] for e in entries}), len(entries))


if __name__ == "__main__":
    unittest.main()
