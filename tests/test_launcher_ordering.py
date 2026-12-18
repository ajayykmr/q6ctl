"""The one operation in q6ctl that can brick the TV.

Invariant: the TV must NEVER be left with setupwraith enabled while launcherx
is disabled. Google TV then routes Home to setupwraith's RecoveryActivity, which
can't load: it boot-looped the TV once. Every disable/enable path, including
partial failures and failed rollbacks, runs here against a fake adb.
"""

import types
import unittest
from unittest import mock

from q6ctl import launcher as lc

LX, SW = lc.STOCK_LAUNCHER, lc.SETUP_WRAITH
BOOT_LOOP = {LX: "disabled", SW: "enabled"}


def fake_shell(state, fail_on):
    def shell(cmd, check=False):
        verb = "disable" if "disable-user" in cmd else "enable"
        package = cmd.split()[-1]
        failed = (verb, package) in fail_on
        if not failed:
            state[package] = "disabled" if verb == "disable" else "enabled"
        return types.SimpleNamespace(returncode=1 if failed else 0, stdout="",
                                     stderr="simulated failure" if failed else "")
    return shell


class LauncherOrdering(unittest.TestCase):
    def run_op(self, op, fail_on, start):
        state = dict(start)
        with mock.patch.object(lc.adb, "shell", fake_shell(state, fail_on)), \
                mock.patch.object(lc.adb, "is_preferred_home_activity", lambda p: True), \
                mock.patch.object(lc.changelog, "append", lambda e: e):
            result = op()
        self.assertNotEqual(state, BOOT_LOOP, f"reached the boot-loop state: {state}")
        return state, result

    def disable(self, fail_on):
        return self.run_op(lc.disable_stock_launcher, fail_on, {LX: "enabled", SW: "enabled"})

    def enable(self, fail_on):
        return self.run_op(lc.enable_stock_launcher, fail_on, {LX: "disabled", SW: "disabled"})

    def test_disable_all_succeed(self):
        state, result = self.disable(set())
        self.assertEqual(state, {LX: "disabled", SW: "disabled"})
        self.assertEqual(result["status"], "disabled")

    def test_disable_first_fails_no_spurious_rollback(self):
        state, result = self.disable({("disable", SW)})
        self.assertEqual(state, {LX: "enabled", SW: "enabled"})
        self.assertEqual(result["rolled_back"], {"status": "nothing-to-undo"})

    def test_disable_second_fails_rolls_back(self):
        state, _ = self.disable({("disable", LX)})
        self.assertEqual(state, {LX: "enabled", SW: "enabled"})

    def test_disable_second_fails_and_rollback_fails(self):
        self.disable({("disable", LX), ("enable", SW)})

    def test_enable_all_succeed(self):
        state, result = self.enable(set())
        self.assertEqual(state, {LX: "enabled", SW: "enabled"})
        self.assertEqual(result["status"], "enabled")

    def test_enable_launcherx_fails_must_stop(self):
        state, result = self.enable({("enable", LX)})
        self.assertEqual(state, {LX: "disabled", SW: "disabled"})
        self.assertEqual(result["status"], "failed")

    def test_enable_setupwraith_fails(self):
        self.enable({("enable", SW)})

    def test_refuses_without_preferred_home(self):
        with mock.patch.object(lc.adb, "is_preferred_home_activity", lambda p: False):
            with self.assertRaises(lc.HomeNotReadyError):
                lc.disable_stock_launcher()


if __name__ == "__main__":
    unittest.main()
