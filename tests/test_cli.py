"""The command line's contract: help, version, exit codes, streams, and no
prompt without a terminal. Runs the real entry point; no TV needed."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from q6ctl import cli, ui


def q6(*args, stdin=subprocess.DEVNULL, env=None):
    tmp = tempfile.mkdtemp()
    full_env = {**os.environ, "Q6CTL_DATA_DIR": tmp, "Q6CTL_CACHE_DIR": tmp,
                "PATH": os.environ.get("PATH", ""), **(env or {})}
    return subprocess.run([sys.executable, "-m", "q6ctl", *args], capture_output=True, text=True,
                          stdin=stdin, env=full_env, timeout=60)


class Contract(unittest.TestCase):
    def test_help(self):
        r = q6("--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("usage: q6ctl", r.stdout)

    def test_version(self):
        r = q6("--version")
        self.assertEqual(r.returncode, 0)
        self.assertRegex(r.stdout, r"^q6ctl \d+\.\d+\.\d+")

    def test_unknown_option(self):
        r = q6("--bogus")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, "")
        self.assertIn("unrecognized arguments", r.stderr)

    def test_double_dash(self):
        r = q6("--", "--help")
        self.assertEqual(r.returncode, 2)
        self.assertIn("invalid choice", r.stderr)

    def test_missing_dependency_names_the_fix(self):
        import q6ctl

        err = io.StringIO()
        with mock.patch.dict(sys.modules, {"textual": None, "textual.app": None}), \
                mock.patch.object(ui, "interactive", lambda: True), mock.patch.object(sys, "stderr", err):
            sys.modules.pop("q6ctl.menu", None)  # import the menu afresh, without textual
            saved = q6ctl.__dict__.pop("menu", None)
            try:
                code = cli.main([])
            finally:
                if saved is not None:
                    q6ctl.menu = saved
        self.assertEqual(code, 1)
        self.assertIn("uv tool install -e .", err.getvalue())

    def test_double_dash_before_a_command_name(self):
        cli.build_parser()
        sep = cli._command_separator
        self.assertEqual(sep(["--", "status"]), ["status"])
        self.assertEqual(sep(["--yes", "--", "tweaks", "--", "reset", "--", "x"]),
                         ["--yes", "tweaks", "reset", "--", "x"])
        self.assertEqual(sep(["--device", "--", "status"]), ["--device", "--", "status"])
        self.assertEqual(sep(["--", "--json", "status"]), ["--", "--json", "status"])
        self.assertEqual(sep(["wallpapers", "sync", "--"]), ["wallpapers", "sync"])
        self.assertEqual(sep(["backups", "list", "--", "tvbro"]), ["backups", "list", "--", "tvbro"])

    def test_no_args_without_terminal(self):
        r = q6()
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, "")
        self.assertIn("needs a terminal", r.stderr)

    def test_group_without_subcommand(self):
        r = q6("apps")
        self.assertEqual(r.returncode, 2)

    def test_global_flags_after_subcommand(self):
        args = cli.build_parser().parse_args(["debloat", "restore", "--all", "--yes", "--json"])
        self.assertTrue(args.yes and args.json)
        args = cli.build_parser().parse_args(["--yes", "debloat", "restore", "--all"])
        self.assertTrue(args.yes)

    def test_undo_is_gone(self):
        r = q6("undo")
        self.assertEqual(r.returncode, 2)
        self.assertIn("invalid choice", r.stderr)


class DebloatRestoreCommand(unittest.TestCase):
    ROWS = [{"id": "a.disabled", "state": "disabled", "note": ""},
            {"id": "c.removed", "state": "removed", "note": ""}]

    def run_cmd(self, argv):
        args = cli.build_parser().parse_args(argv)
        cli._set_options(args)
        with mock.patch.object(cli, "_device", lambda a: None), \
                mock.patch.object(cli.debloat, "live_inventory", lambda: {}), \
                mock.patch.object(cli.debloat, "restorable", lambda inv: self.ROWS), \
                mock.patch.object(cli.debloat, "restore", lambda r: {"id": r["id"], "status": "restored"}), \
                mock.patch("sys.stdin.isatty", lambda: False):
            return cli.run(args), args

    def tearDown(self):
        cli._set_options(cli.build_parser().parse_args([]))

    def test_needs_a_choice_without_terminal(self):
        code, _ = self.run_cmd(["debloat", "restore", "--yes"])
        self.assertEqual(code, 2)

    def test_needs_yes_without_terminal(self):
        code, _ = self.run_cmd(["debloat", "restore", "--all"])
        self.assertEqual(code, 2)

    def test_unknown_package_is_a_usage_error(self):
        code, _ = self.run_cmd(["debloat", "restore", "b.active", "--yes"])
        self.assertEqual(code, 2)

    def test_dry_run_and_yes_succeed(self):
        self.assertEqual(self.run_cmd(["debloat", "restore", "--all", "--dry-run"])[0], 0)
        self.assertEqual(self.run_cmd(["debloat", "restore", "c.removed", "--yes"])[0], 0)


class LauncherSetInstallsProjectivy(unittest.TestCase):
    def tearDown(self):
        cli._set_options(cli.build_parser().parse_args([]))

    def test_installs_projectivy_first(self):
        states = iter([{"projectivy_installed": False, "home": "Google TV"},
                       {"projectivy_installed": True, "home": "Projectivy"}])
        installed = []
        args = cli.build_parser().parse_args(["launcher", "set", "--yes"])
        cli._set_options(args)
        with mock.patch.object(cli, "_device", lambda a: None), \
                mock.patch.object(cli.launcher, "model_warning", lambda: None), \
                mock.patch.object(cli.launcher, "state", lambda: next(states)), \
                mock.patch.object(cli.apps, "install_app", lambda e: installed.append(e["name"]) or
                                  {"status": "installed", "latest": "v1"}), \
                mock.patch("sys.stdin.isatty", lambda: False):
            self.assertEqual(cli.run(args), 0)
        self.assertEqual(installed, ["Projectivy Launcher"])

    def test_needs_yes_without_terminal(self):
        args = cli.build_parser().parse_args(["launcher", "set"])
        cli._set_options(args)
        with mock.patch.object(cli, "_device", lambda a: None), \
                mock.patch.object(cli.launcher, "model_warning", lambda: None), \
                mock.patch.object(cli.launcher, "state", lambda: {"projectivy_installed": False, "home": "x"}), \
                mock.patch.object(ui, "interactive", lambda: False):
            self.assertEqual(cli.run(args), 2)


class ReviewFixes(unittest.TestCase):
    def setUp(self):
        self.parser = cli.build_parser()

    def tearDown(self):
        cli._set_options(cli.build_parser().parse_args([]))
        ui.confirmed = False

    def test_json_failure_prints_one_document(self):
        args = self.parser.parse_args(["wallpapers", "remove", "a.mp4", "--yes", "--json"])
        cli._set_options(args)
        out = io.StringIO()
        with mock.patch.object(cli, "_device", lambda a: None), \
                mock.patch.object(cli.wallpapers, "remove", lambda n: [{"name": "a.mp4", "status": "failed"}]), \
                mock.patch("sys.stdout", out), mock.patch("sys.stderr", io.StringIO()):
            code = cli.run(args)
        self.assertEqual(code, 1)
        json.loads(out.getvalue())  # exactly one JSON document

    def test_os_error_is_clean_with_json(self):
        args = self.parser.parse_args(["status", "--json"])
        cli._set_options(args)
        out = io.StringIO()
        def boom(a):
            raise PermissionError("no access")
        with mock.patch.object(cli, "_device", boom), mock.patch("sys.stdout", out), \
                mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(cli.run(args), 1)
        self.assertFalse(json.loads(out.getvalue())["ok"])

    def test_pair_code_from_env_does_not_read_stdin(self):
        args = self.parser.parse_args(["connect", "--pair"])
        cli._set_options(args)
        seen = {}
        with mock.patch.dict(os.environ, {"Q6CTL_PAIR_CODE": "123456"}), \
                mock.patch("sys.stdin") as stdin, \
                mock.patch.object(cli.connect, "pair", lambda host, code: seen.update(code=code)), \
                mock.patch.object(cli.connect, "device_info",
                                  lambda: {"model": "m", "codename": "G08", "android": "14", "serial": "s",
                                          "address": "10.0.0.9"}), \
                mock.patch("sys.stdout", io.StringIO()):
            stdin.isatty.return_value = False
            self.assertEqual(cli.run(args), 0)
        stdin.readline.assert_not_called()
        self.assertEqual(seen["code"], "123456")

    def test_partial_debloat_pick_is_in_the_equivalent(self):
        rows = [{"id": p, "action": "disable", "risk": "low", "note": "", "state": "pending",
                 "category": "c"} for p in ("a.one", "b.two")]
        args = self.parser.parse_args(["debloat", "apply"])
        cli._set_options(args)
        with mock.patch.object(cli, "_device", lambda a: None), \
                mock.patch.object(cli.debloat, "live_inventory", lambda: {}), \
                mock.patch.object(cli.debloat, "plan", lambda inv, cat: rows), \
                mock.patch.object(cli.ui, "interactive", lambda: True), \
                mock.patch.object(cli.ui, "checkbox", lambda *a, **k: ["b.two"]), \
                mock.patch.object(cli.ui, "confirm", lambda *a, **k: setattr(ui, "confirmed", True)), \
                mock.patch.object(cli.debloat, "apply", lambda e: [{"id": r["id"], "status": "applied"} for r in e]), \
                mock.patch("sys.stdout", io.StringIO()), mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(cli.run(args), 0)
        self.assertEqual(cli.equivalent(args), "q6ctl debloat apply --yes b.two")

    def test_custom_dns_asks_for_a_hostname(self):
        args = self.parser.parse_args(["dns", "set"])
        cli._set_options(args)
        asked = []
        def select(message, choices, **k):
            return dict((t, v) for t, v in choices)[next(t for t, v in choices if "Custom" in t)]
        with mock.patch.object(cli, "_device", lambda a: None), \
                mock.patch.object(cli.ui, "interactive", lambda: True), \
                mock.patch.object(cli.ui, "select", select), \
                mock.patch.object(cli.ui, "text", lambda *a, **k: asked.append(1) or "dns.example.org"), \
                mock.patch.object(cli.dns, "current", lambda: ("hostname", "dns.example.org")), \
                mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(cli.run(args), 0)
        self.assertEqual(asked, [1])
        self.assertEqual(args.hostname, "dns.example.org")


class Equivalent(unittest.TestCase):
    def test_rebuilds_command(self):
        parser = cli.build_parser()
        args = parser.parse_args(["apps", "install"])
        args.names = ["SmartTube", "TV Bro"]
        ui.confirmed = False
        self.assertEqual(cli.equivalent(args), "q6ctl apps install SmartTube 'TV Bro'")

    def test_adds_yes_after_confirmation(self):
        args = cli.build_parser().parse_args(["debloat", "restore"])
        args.all = True
        ui.confirmed = True
        try:
            self.assertEqual(cli.equivalent(args), "q6ctl debloat restore --all --yes")
        finally:
            ui.confirmed = False


if __name__ == "__main__":
    unittest.main()
