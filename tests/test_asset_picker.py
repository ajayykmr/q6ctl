"""apps.pick_asset. The TV is armeabi-v7a (32-bit ARM only): an arm64 file
fails at install with INSTALL_FAILED_NO_MATCHING_ABIS, which happened for real
when a bare "arm" matched "arm64" as a substring."""

import unittest

from q6ctl.apps import is_up_to_date, pick_asset


def assets(*names):
    return [{"name": n, "browser_download_url": "https://example/u"} for n in names]


CASES = [
    # Real release shapes seen in this project's catalog.
    ("SmartTube, 32-bit device",
     assets("smarttube_stable_arm64-v8a.apk", "smarttube_stable_armeabi-v7a.apk"),
     "armeabi-v7a", None, "smarttube_stable_armeabi-v7a.apk"),

    # The original bug: bare "arm" matching "arm64" as a substring.
    ("TizenTube short arch tokens",
     assets("cobalt-arm.apk", "cobalt-arm64.apk"),
     "armeabi-v7a", None, "cobalt-arm.apk"),

    ("TizenTube on a 64-bit device",
     assets("cobalt-arm.apk", "cobalt-arm64.apk"),
     "arm64-v8a", None, "cobalt-arm64.apk"),

    ("Wholphin universal fallback",
     assets("Wholphin.apk"), "armeabi-v7a", None, "Wholphin.apk"),

    ("Wholphin per-ABI preferred over universal",
     assets("Wholphin.apk", "Wholphin-armeabi-v7a.apk", "Wholphin-arm64-v8a.apk"),
     "armeabi-v7a", None, "Wholphin-armeabi-v7a.apk"),

    # asset_prefer must NARROW, not override, the ABI match.
    ("TV Bro as shipped today (generic geckoExcluded)",
     assets("tvbro-2.1.6-generic-geckoExcluded.apk",
            "tvbro-2.1.6-armeabi-v7a-geckoIncluded.apk",
            "tvbro-2.1.6-arm64-v8a-geckoIncluded.apk"),
     "armeabi-v7a", "geckoExcluded", "tvbro-2.1.6-generic-geckoExcluded.apk"),

    ("TV Bro if geckoExcluded ever ships per-ABI",
     assets("tvbro-3.0-arm64-v8a-geckoExcluded.apk",
            "tvbro-3.0-armeabi-v7a-geckoExcluded.apk"),
     "armeabi-v7a", "geckoExcluded", "tvbro-3.0-armeabi-v7a-geckoExcluded.apk"),

    ("asset_prefer matching nothing falls through to ABI",
     assets("app-armeabi-v7a.apk", "app-arm64-v8a.apk"),
     "armeabi-v7a", "nosuchvariant", "app-armeabi-v7a.apk"),

    ("x86 must not match x86_64",
     assets("app-x86.apk", "app-x86_64.apk"), "x86", None, "app-x86.apk"),

    ("non-apk assets ignored",
     assets("release-notes.txt", "app-armeabi-v7a.apk"),
     "armeabi-v7a", None, "app-armeabi-v7a.apk"),

    # Genuinely ambiguous -> None, so the caller prompts instead of guessing.
    ("ambiguous multiple universal builds",
     assets("app-foo.apk", "app-bar.apk"), "armeabi-v7a", None, None),
]



class AssetPicker(unittest.TestCase):
    def test_cases(self):
        for label, items, abi, prefer, expected in CASES:
            with self.subTest(label):
                picked = pick_asset(items, abi, prefer)
                self.assertEqual(picked["name"] if picked else None, expected)


class VersionMatch(unittest.TestCase):
    def test_cases(self):
        cases = [
            ("1.1.2-0-gc530f5c5", "v1.1.2", True),   # Wholphin, seen on the TV
            ("4.74", "4.74", True),
            ("3.2.0", "v3.2.0", True),
            ("32.97", "32.99s", False),               # SmartTube, a real update
            ("2.0.2", "v2.0.3", False),
            ("", "v1.0", False),
        ]
        for installed, tag, expected in cases:
            with self.subTest(installed=installed, tag=tag):
                self.assertEqual(is_up_to_date(installed, tag), expected)


if __name__ == "__main__":
    unittest.main()
