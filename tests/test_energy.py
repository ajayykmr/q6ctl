"""The energy mode: reading it, setting it through TV Settings' provider, and
`q6ctl energy set`. A fake TV stands in for adb."""

import io
import types
import unittest
from unittest import mock

from q6ctl import cli, energy, ui


def result(stdout="", returncode=0, stderr=""):
    return types.SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)


class FakeTV:
    """Holds a policy identifier; the provider call changes it unless `refuse`."""

    def __init__(self, identifier="low_energy_use", lps="1", refuse=None):
        self.identifier, self.lps, self.refuse, self.calls = identifier, lps, refuse, []

    def get_setting(self, namespace, key):
        return self.lps if (namespace, key) == ("global", "low_power_standby_enabled") else None

    def shell(self, cmd, check=True, timeout=30):
        self.calls.append(cmd)
        if cmd.startswith("dumpsys power"):
            return result(f"    mIdentifier={self.identifier}\n")
        if cmd.startswith("content call"):
            if self.refuse:
                return result(stderr=self.refuse, returncode=1)
            self.identifier = cmd.rsplit(" ", 1)[1]
            return result("Result: null\n")
        raise AssertionError(cmd)

    def patch(self):
        return [mock.patch.object(energy.adb, "get_setting", self.get_setting),
                mock.patch.object(energy.adb, "shell", self.shell)]


class Module(unittest.TestCase):
    def run_with(self, tv, fn, *a):
        patches = tv.patch()
        for p in patches:
            p.start()
        try:
            return fn(*a)
        finally:
            for p in patches:
                p.stop()

    def test_current_names_the_mode(self):
        self.assertEqual(self.run_with(FakeTV("moderate_energy_use"), energy.current), "optimized")
        self.assertEqual(self.run_with(FakeTV("vendor_mode"), energy.current), "vendor_mode")
        self.assertEqual(self.run_with(FakeTV(lps="0"), energy.current), "off")

    def test_set_uses_the_provider_and_reads_back(self):
        tv = FakeTV()
        r = self.run_with(tv, energy.set_mode, "optimized")
        self.assertEqual(r, {"mode": "optimized", "id": "moderate_energy_use", "prior": "low"})
        self.assertIn("content call --uri content://com.android.tv.settings.device.eco.energymodes "
                      "--method setEnergyMode --arg moderate_energy_use", tv.calls)

    def test_refused_change_fails(self):
        tv = FakeTV(refuse="java.lang.SecurityException: needs MANAGE_LOW_POWER_STANDBY")
        with self.assertRaises(ui.Failure):
            self.run_with(tv, energy.set_mode, "optimized")

    def test_unknown_mode_is_a_usage_error(self):
        with self.assertRaises(ui.UsageError):
            energy.check_mode("turbo")


class Command(unittest.TestCase):
    def tearDown(self):
        cli._set_options(cli.build_parser().parse_args([]))
        ui.confirmed = False

    def run_cmd(self, *argv, tv=None, interactive=False):
        tv = tv or FakeTV()
        args = cli.build_parser().parse_args(["energy", "set", *argv])
        cli._set_options(args)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "_device", lambda a: None), \
                mock.patch.object(ui, "interactive", lambda: interactive), \
                mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            for p in tv.patch():
                p.start()
            try:
                code = cli.run(args)
            finally:
                mock.patch.stopall()
        return code, out.getvalue() + err.getvalue(), tv

    def test_change_needs_yes_without_a_terminal(self):
        code, text, tv = self.run_cmd("optimized")
        self.assertEqual(code, 2)
        self.assertEqual(tv.identifier, "low_energy_use")

    def test_yes_changes_it(self):
        code, text, tv = self.run_cmd("optimized", "--yes")
        self.assertEqual(code, 0)
        self.assertEqual(tv.identifier, "moderate_energy_use")
        self.assertIn("now Optimized", text)

    def test_dry_run_changes_nothing(self):
        code, text, tv = self.run_cmd("increased", "--dry-run")
        self.assertEqual(code, 0)
        self.assertEqual(tv.identifier, "low_energy_use")
        self.assertIn("dry run", text)

    def test_same_mode_is_left_alone(self):
        code, text, tv = self.run_cmd("low", "--yes")
        self.assertEqual(code, 0)
        self.assertIn("already Low", text)
        self.assertFalse(any(c.startswith("content call") for c in tv.calls))

    def test_no_mode_without_a_terminal_is_a_usage_error(self):
        code, text, tv = self.run_cmd()
        self.assertEqual(code, 2)
        self.assertIn("MODE", text)

    def test_unknown_mode_is_rejected_by_the_parser(self):
        with mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit) as e:
            cli.build_parser().parse_args(["energy", "set", "turbo"])
        self.assertEqual(e.exception.code, 2)
