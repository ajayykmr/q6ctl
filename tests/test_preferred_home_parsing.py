"""adb.is_preferred_home_activity's dumpsys parsing.

This function is the ONLY gate on disabling the stock launcher, and a false
positive there can boot-loop the TV. The fixtures are real `dumpsys package`
output captured from the TV, plus the shapes a fixed-size-lookback parser gets
wrong.
"""

import types
import unittest
from unittest import mock

from q6ctl import adb

PKG = "com.spocky.projengmenu"

# Captured verbatim from the live TV while Projectivy was correctly set as Home.
REAL_TRUE = """
Preferred Activities User 0:
  Non-Data Actions:
      android.intent.action.MAIN:
        70868d7 com.spocky.projengmenu/.ui.home.MainActivity
         mMatch=0x100000 mAlways=true
          Selected from:
            com.spocky.projengmenu/.ui.home.MainActivity
            com.android.tv.settings/.system.FallbackHome
          Action: "android.intent.action.MAIN"
          Category: "android.intent.category.HOME"
          Category: "android.intent.category.DEFAULT"

Domain verification status:
"""

# The HOME entry is mAlways=FALSE. An unanchored lookback would scan backwards
# past it, hit the previous entry's mAlways=true, and wrongly return True --
# authorising the boot-loop-capable operation.
SPILLOVER_FALSE = """
Preferred Activities User 0:
  Non-Data Actions:
      android.intent.action.VIEW:
        aaaaaaa com.spocky.projengmenu/.ui.other.ViewActivity
         mMatch=0x100000 mAlways=true
          Action: "android.intent.action.VIEW"
      android.intent.action.MAIN:
        bbbbbbb com.spocky.projengmenu/.ui.home.MainActivity
         mMatch=0x100000 mAlways=false
          Action: "android.intent.action.MAIN"
          Category: "android.intent.category.HOME"

Domain verification status:
"""

# Preference exists, but under a different user profile. Every mutation we make
# is --user 0, so this must not count.
OTHER_USER_FALSE = """
Preferred Activities User 10:
  Non-Data Actions:
      android.intent.action.MAIN:
        ccccccc com.spocky.projengmenu/.ui.home.MainActivity
         mMatch=0x100000 mAlways=true
          Category: "android.intent.category.HOME"

Domain verification status:
"""

# mAlways=true under HOME, but for a DIFFERENT package.
OTHER_PACKAGE_FALSE = """
Preferred Activities User 0:
  Non-Data Actions:
      android.intent.action.MAIN:
        ddddddd com.google.android.apps.tv.launcherx/.home.HomeActivity
         mMatch=0x100000 mAlways=true
          Category: "android.intent.category.HOME"

Domain verification status:
"""

NO_SECTION_FALSE = "Activity Resolver Table:\n  Nothing relevant here.\n"

CASES = [
    ("real captured output, correctly set", REAL_TRUE, True),
    ("HOME entry is mAlways=false (spillover trap)", SPILLOVER_FALSE, False),
    ("preference under user 10, not user 0", OTHER_USER_FALSE, False),
    ("mAlways=true but different package", OTHER_PACKAGE_FALSE, False),
    ("no Preferred Activities section at all", NO_SECTION_FALSE, False),
]



class PreferredHomeParsing(unittest.TestCase):
    def test_cases(self):
        for name, fixture, expected in CASES:
            with self.subTest(name), mock.patch.object(
                    adb, "shell",
                    lambda cmd, check=False, _f=fixture: types.SimpleNamespace(stdout=_f, stderr="", returncode=0)):
                self.assertEqual(adb.is_preferred_home_activity(PKG), expected)


if __name__ == "__main__":
    unittest.main()
