"""App backups (q6ctl backups): finding them on the TV and copying them both
ways. No TV needed."""

import io
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from q6ctl import backups, cli, ui


def result(stdout=""):
    return types.SimpleNamespace(stdout=stdout, stderr="", returncode=0)


class Backups(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        patcher = mock.patch.dict(os.environ, {"Q6CTL_DATA_DIR": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_file_backups_match_the_apps_names_newest_first(self):
        stats = ("1797000000 /sdcard/Download/tvbro-bookmarks-2026-12-01.html\n"
                 "1797600000 /sdcard/Download/tvbro-bookmarks-2026-12-19.html\n"
                 "1797700000 /sdcard/Download/notes.html\n1797700000 /sdcard/Download/Wholphin.apk\n")
        with mock.patch.object(backups.adb, "shell", lambda c, **k: result(stats)):
            found = backups.on_tv(backups.APPS["tvbro"])
        self.assertEqual([(b["name"], b["time"]) for b in found],
                         [("tvbro-bookmarks-2026-12-19.html", 1797600000),
                          ("tvbro-bookmarks-2026-12-01.html", 1797000000)])

    def test_projectivy_finds_its_own_backups_and_exports_saved_elsewhere(self):
        cmds = []
        own = "/sdcard/Android/data/com.spocky.projengmenu/files/backups"

        def shell(cmd, **k):
            cmds.append(cmd)
            if own in cmd:
                return result(f"1797694221 {own}/projectivy-settings-20261219_210021.plbackup\n"
                              f"1795000000 {own}/__auto_projectivy-settings-20261126_182708.plbackup\n")
            return result("1797694000 /sdcard/Download/projectivy-settings-20261219_205651.plbackup\n")
        with mock.patch.object(backups.adb, "shell", shell):
            found = backups.on_tv(backups.APPS["projectivy"])
        self.assertIn(f"find {own} -maxdepth 1 -type f", cmds[0])
        self.assertIn("find /sdcard/ -path /sdcard/Android -prune", cmds[1])
        self.assertEqual([b["name"] for b in found],
                         ["projectivy-settings-20261219_210021.plbackup",
                          "projectivy-settings-20261219_205651.plbackup",
                          "__auto_projectivy-settings-20261126_182708.plbackup"])

    def test_projectivy_restore_goes_to_download_for_its_import(self):
        f = Path(self.tmp.name) / "projectivy-settings-1.plbackup"
        f.write_text("x")
        with mock.patch.object(backups.adb, "push") as push:
            r = backups.push(backups.APPS["projectivy"], f)
        self.assertEqual(push.call_args.args[1], "/sdcard/Download/projectivy-settings-1.plbackup")
        self.assertIn("Import settings", r["next"])

    def test_smarttube_backups_are_its_zips_in_documents_named_by_time(self):
        cmds = []
        stats = ("1788712633 /sdcard/Documents/SmartTubeBackup/org.smarttube.stable_20260806-223138.zip\n"
                 "1797694443 /sdcard/Documents/SmartTubeBackup/org.smarttube.stable_20260908-121910.zip\n"
                 "1797694443 /sdcard/Documents/SmartTubeBackup/notes.txt\n")
        with mock.patch.object(backups.adb, "shell", lambda c, **k: cmds.append(c) or result(stats)):
            found = backups.on_tv(backups.APPS["smarttube"])
        self.assertIn("find /sdcard/Documents/SmartTubeBackup -maxdepth 1", cmds[0])
        # SmartTube reuses one name for every backup: the time tells them apart.
        self.assertEqual([(b["name"], b["path"].rsplit("/", 1)[1]) for b in found],
                         [(f"org.smarttube.stable_{backups._stamp(1797694443)}.zip",
                           "org.smarttube.stable_20260908-121910.zip"),
                          (f"org.smarttube.stable_{backups._stamp(1788712633)}.zip",
                           "org.smarttube.stable_20260806-223138.zip")])

    def test_the_latest_backup_takes_its_time_from_the_tv(self):
        d = Path(self.tmp.name) / "backups" / "tvbro"
        d.mkdir(parents=True)
        for name, seconds in (("tvbro-bookmarks-a.html", 1797900000), ("tvbro-bookmarks-b.html", 1797800000)):
            (d / name).write_text("x")
            os.utime(d / name, (seconds, seconds))
        tv = [{"name": "tvbro-bookmarks-a.html", "path": "p", "time": 1797000000},
              {"name": "tvbro-bookmarks-c.html", "path": "p", "time": 1797100000}]
        rows = backups.merged(backups.APPS["tvbro"], tv=tv, pc=backups.on_pc(backups.APPS["tvbro"]))
        self.assertEqual([(r["name"], r["latest"]) for r in rows],
                         [("tvbro-bookmarks-b.html", True), ("tvbro-bookmarks-c.html", False),
                          ("tvbro-bookmarks-a.html", False)])
        self.assertEqual(rows[2]["local"], d / "tvbro-bookmarks-a.html")

    def test_smarttube_restore_puts_the_zip_where_its_restore_reads_it(self):
        f = Path(self.tmp.name) / "org.smarttube.stable_20260908-121910.zip"
        f.write_text("zip")
        with mock.patch.object(backups.adb, "push") as push:
            r = backups.push(backups.APPS["smarttube"], f)
        self.assertEqual(push.call_args.args[1],
                         "/sdcard/Android/media/org.smarttube.stable/org.smarttube.stable_20260908-121910.zip")
        self.assertIn("Restore app data", r["next"])

    def test_push_refuses_a_file_that_isnt_the_apps_backup(self):
        f = Path(self.tmp.name) / "other.zip"
        f.write_text("zip")
        with self.assertRaises(ui.UsageError):
            backups.push(backups.APPS["smarttube"], f)

    def test_pull_copies_the_latest_backup_only_unless_asked_for_all(self):
        app = backups.APPS["tvbro"]
        tv = [{"name": "tvbro-bookmarks-2.html", "path": "/sdcard/Download/tvbro-bookmarks-2.html", "time": 2},
              {"name": "tvbro-bookmarks-1.html", "path": "/sdcard/Download/tvbro-bookmarks-1.html", "time": 1}]
        with mock.patch.object(backups, "on_tv", lambda a: tv), mock.patch.object(backups.adb, "pull") as pull:
            self.assertEqual([r["status"] for r in backups.pull(app, dry_run=True)], ["would-copy"])
            pull.assert_not_called()
            self.assertEqual([r["name"] for r in backups.pull(app)], ["tvbro-bookmarks-2.html"])
            self.assertTrue(pull.call_args.kwargs["keep_times"])
            self.assertEqual([r["status"] for r in backups.pull(app, everything=True, dry_run=True)],
                             ["would-copy", "would-copy"])


class Commands(unittest.TestCase):
    def run_cli(self, *argv):
        args = cli.build_parser().parse_args(argv)
        cli._set_options(args)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "_device", lambda a: None), mock.patch.object(ui, "interactive", lambda: False), \
                mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            code = cli.run(args)
        cli._set_options(cli.build_parser().parse_args([]))
        return code, out.getvalue(), err.getvalue()

    def test_push_without_a_backup_name_takes_the_latest_on_this_pc(self):
        found = [{"name": "tv-only", "local": None}, {"name": "new", "local": Path("new.plbackup")},
                 {"name": "old", "local": Path("old.plbackup")}]
        with mock.patch.object(backups, "merged", lambda app: found), \
                mock.patch.object(backups, "push", lambda app, local, dry_run: {
                    "app": app.key, "local": str(local), "remote": "r", "next": "n", "status": "would-copy"}):
            code, out, _ = self.run_cli("--dry-run", "backups", "push", "projectivy")
        self.assertEqual(code, 0)
        self.assertIn("new.plbackup", out)

    def test_list_shows_the_latest_backup_unless_asked_for_all(self):
        found = [{"name": "b", "time": 2, "tv": {}, "local": None, "latest": True},
                 {"name": "a", "time": 1, "tv": None, "local": Path("a"), "latest": False}]
        with mock.patch.object(backups, "merged", lambda app: found if app.key == "tvbro" else []):
            _, out, _ = self.run_cli("backups", "list", "tvbro")
            self.assertIn(" b ", out + " ")
            self.assertNotIn(" a ", out)
            self.assertIn("--all", out)
            _, out, _ = self.run_cli("backups", "list", "--all", "tvbro")
            self.assertIn(" a ", out)

    def test_unknown_app_is_a_usage_error(self):
        with self.assertRaises(SystemExit) as cm, mock.patch("sys.stderr", io.StringIO()):
            cli.build_parser().parse_args(["backups", "pull", "netflix"])
        self.assertEqual(cm.exception.code, 2)

    def test_pull_explains_how_to_make_a_backup_when_there_is_none(self):
        with mock.patch.object(backups, "on_tv", lambda a: []), mock.patch.object(backups, "on_pc", lambda a: []):
            code, _, err = self.run_cli("backups", "pull", "smarttube")
        self.assertEqual(code, 0)
        self.assertIn("Backup app data", err)


class WallpapersSync(unittest.TestCase):
    """wallpapers sync: each side gets the other's missing files; nothing is replaced."""

    def test_copies_what_each_side_lacks_and_leaves_differing_files(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            for name, size in (("both.mp4", 3), ("pc-only.mp4", 4), ("differs.mp4", 5)):
                (folder / name).write_bytes(b"x" * size)
            on_tv = {"both.mp4": 3, "tv-only.mp4": 7, "differs.mp4": 9, "notes.txt": 1}
            pushed, pulled = [], []
            args = cli.build_parser().parse_args(["wallpapers", "sync", "--dir", d])
            cli._set_options(args)
            err = io.StringIO()
            with mock.patch.object(cli, "_device", lambda a: None), \
                    mock.patch.object(cli.wallpapers, "device_files", lambda: on_tv), \
                    mock.patch.object(cli.wallpapers, "push",
                                      lambda files: pushed.extend(p.name for p in files) or
                                      [{"name": p.name, "status": "pushed"} for p in files]), \
                    mock.patch.object(cli.wallpapers, "pull",
                                      lambda planned, folder: pulled.extend(n for n, a, _ in planned) or
                                      [{"name": n, "status": "pulled"} for n, a, _ in planned]), \
                    mock.patch("sys.stdout", io.StringIO()), mock.patch("sys.stderr", err):
                code = cli.run(args)
            cli._set_options(cli.build_parser().parse_args([]))
        self.assertEqual(code, 0)
        self.assertEqual((pushed, pulled), (["pc-only.mp4"], ["tv-only.mp4"]))
        self.assertIn("differs.mp4", err.getvalue())
