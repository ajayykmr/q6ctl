# Device notes: TCL Q6C quirks

Facts observed on the TV (model "Smart TV Pro", codename `G08`, Android 14, `armeabi-v7a`, about 2.45 GB RAM) that q6ctl relies on or works around.

## adb and wireless debugging

- **`adb reboot` breaks wireless debugging.** mDNS discovery times out afterwards. A real restart or power cycle is fine: pairing trust persists and only the connect port changes.
- **The connect port rotates on its own**, with no restart (saved `40527`, advertised `40889` after 8 hours of uptime).
- **adb may attach the TV under its mDNS service name** (`adb-<id>-<suffix>._adb-tls-connect._tcp`) instead of `ip:port`, so a hardcoded `-s <ip>:<port>` fails with "device not found" while `adb devices` shows the TV connected. q6ctl uses whichever serial is attached and treats both names as one TV.
- **The TV may also listen on the legacy port 5555** (`_adb._tcp`), which accepts any PC approved by an on-screen "Allow debugging?" prompt. q6ctl doesn't use it.

## Package manager

- **`pm uninstall --user 0` doesn't remove a third-party app.** It reports `Success` but only hides the app for that user. Plain `pm uninstall <pkg>` is needed. Always re-check `pm list packages` instead of trusting the exit code.
- **`pm` writes success to stdout and errors to stderr**, so a stdout-only capture is empty exactly when something failed.
- **`enabled=` in `dumpsys package` is a state constant, not a boolean**: `0` DEFAULT (effectively enabled), `1` ENABLED, `3` DISABLED_USER.
- **Some factory TCL apps are classed as third-party** (`com.tcl.browser`), so `pm list packages -3` includes them.
- **TCL's updater undoes `pm uninstall --user 0`.** `com.tcl.esticker` and `com.tcl.messagebox` were uninstalled for user 0 on 2026-09-06 and were back by December: `dumpsys package` shows an updated copy in `/data/app` with `installerPackageName=com.tcl.ttvs` and `lastUpdateTime` 2026-11-21 and 2026-12-09. Installing an update installs the package for the user again. `q6ctl debloat apply` then shows them as pending, and running it removes them again. The disabled packages stayed disabled, but none of them was updated in that period, so whether disabling survives a `ttvs` update isn't confirmed.

## Home routing

- **`cmd package resolve-activity -c android.intent.category.HOME` is unreliable** for real Home routing: it can name the stock launcher while the preferred-activity table shows another app with `mAlways=true`. The source of truth is `Preferred Activities User 0:` in `dumpsys package`; the real test is `input keyevent KEYCODE_HOME` and then `topResumedActivity` in `dumpsys activity activities`.
- See [decision 1](decisions/0001-replace-home-by-disabling-stock-launcher.md) for the boot-loop and TCL's boot-optimizer allowlist.

## Packages that must not be touched

- `com.tcl.waterfall.overseas` and `com.android.location.fused` are blocked in code regardless of the debloat catalog.
- `launcherx` and `setupwraith` are managed only as a pair, in order, by `q6ctl launcher`.

## Apps

- The TV is 32-bit ARM only. An arm64 APK fails with `INSTALL_FAILED_NO_MATCHING_ABIS`; this happened once when a bare `arm` in a file name matched `arm64` as a substring.
- 4K video wallpapers decode continuously behind Projectivy's UI. If the launcher feels slow, try a 1080p file.
