# 1. Make Projectivy the Home app by disabling the stock launcher

Status: accepted

## Context

The physical Home button must open Projectivy Launcher, and keep doing so after a **cold boot**. Power cuts are common where this TV is used, so every restart is a cold boot, and anything that depends on standby state is useless.

TV: TCL Q6C ("Smart TV Pro", codename `G08`), Android 14, `armeabi-v7a`, about 2.45 GB RAM.

Google TV registers four Home candidates on this TV:

| Package | Role |
|---|---|
| `com.google.android.apps.tv.launcherx` | the stock launcher |
| `com.google.android.tungsten.setupwraith` | `RecoveryActivity`, an emergency fallback |
| `com.spocky.projengmenu` | Projectivy |
| `com.android.tv.settings` | `FallbackHome` |

Setting Projectivy as the preferred Home app (`cmd package set-home-activity`) is necessary but not enough: Google TV ignores the preference while launcherx is enabled.

## Decision

Register Projectivy as the preferred Home app, then disable both stock packages, setupwraith first:

```
cmd package set-home-activity --user 0 com.spocky.projengmenu/com.spocky.projengmenu.ui.home.MainActivity
pm disable-user --user 0 com.google.android.tungsten.setupwraith
pm disable-user --user 0 com.google.android.apps.tv.launcherx
```

Re-enable in the mirror order: launcherx first, then setupwraith. `q6ctl launcher set` and `q6ctl launcher restore` do this, and:

- refuse to disable anything unless the preferred-activity table shows Projectivy with `mAlways=true` under the HOME category, for user 0
- roll back only what they changed if the second step fails
- stop at the first failure when re-enabling, rather than carrying on into the unsafe state
- `launcher set` warns on any codename other than `G08` and goes ahead only after confirmation (`launcher restore` runs on any TV, so it can always recover)

## Why the order matters

Disabling **only** launcherx promotes setupwraith's `RecoveryActivity` to top Home candidate. It ships unable to load, and the TV boot-looped. Recovery took a manual power cycle and re-enabling launcherx over adb. So setupwraith goes down first and comes back last: there is never a moment where `RecoveryActivity` is the top candidate with no working launcher behind it.

## Consequences

- Projectivy starts at boot as a real Home task (`t4`), not something swapping itself in afterwards. Verified across a real power cycle: both packages stayed `enabled=3`, `accessibility_enabled=0`, and Home resolved to Projectivy. Casting and Android Settings still work.
- The Quick Settings panel and the remote's cog button stop working.
- Remote firmware updates need launcherx re-enabled.
- Settings stays reachable with `am start -a android.settings.SETTINGS` and from Projectivy's menu.
- Uninstalling Projectivy while the stock launcher is disabled would leave no launcher, so `q6ctl apps uninstall` refuses it until `q6ctl launcher restore`.

## Alternatives rejected

### Accessibility service (Projectivy's, and AT4K Launcher's)

Routes Home correctly while active, but **doesn't survive a cold boot**: the service unbinds and `accessibility_enabled` resets to `0`. It can only be restored by toggling it in the TV's own Settings with the remote. adb writes are reverted within about a second by a `TalkbackManager` inside `com.tcl.tv` (caught in logcat calling `disableAccessibilityService`).

Projectivy's service also flashed the stock launcher before switching, because it's reactive (`capabilities=9`, listening on `TYPE_WINDOW_STATE_CHANGED`): it acts after launcherx's window opens. AT4K Launcher (`capabilities=8`, `CAN_FILTER_KEY_EVENTS` only) intercepted the raw Home key and never flashed, but had the same cold-boot problem.

`am force-stop` on the stock launcher doesn't remove the flash: it's a race to handle the Home intent, not cold-start latency.

With the accessibility service off, Projectivy's volume long-press ramping bug also goes away.

### `appops AUTO_START` plus the deviceidle whitelist

From r/Projectivy_Launcher (post `1v13lgb`):

```
dumpsys deviceidle whitelist +com.spocky.projengmenu
appops set com.spocky.projengmenu AUTO_START allow
```

On this TV `AUTO_START` is the valid op name; `APP_AUTO_START` fails with "Unknown operation string" (it varies by Android version). Across a real cold boot, **the deviceidle entry survives but the appop is reset to `ignore` during boot**, and Projectivy's self-start is rejected at about 31 s uptime.

### Editing TCL's boot-optimizer allowlist

This is what resets the appop. Boot logcat shows `TclBootOptManager: resolveBootOptConfigFromJson`, and the policy is readable:

```
content query --uri content://com.tcl.providers.config/AppBootPolicy
```

```json
"pkgHeadWhiteList": {"packageName": ["com.google", "com.tcl", "com.spotify"]},
"autoStartWhiteList": {"packageName": ["com.cmhi.softmbh", "com.audiocn.karaoke.micmanager"]},
"powerOnCtlTime": 60,
"enable": true
```

It's a package-name **prefix** allowlist: anything not starting with `com.google`, `com.tcl` or `com.spotify` is denied auto-start for the first 60 seconds of boot, and `com.spocky.projengmenu` matches none. Adding Projectivy **isn't possible over adb without root**:

- `content update --bind` needs exactly `COLUMN:TYPE:VALUE`, and Android's parser splits on every colon and demands exactly 3 parts. A JSON value has hundreds of colons, so it can never be passed. (A colon-free value parses fine.)
- No boot-policy JSON exists in `/system`, `/vendor`, `/product` or `/odm`.
- `/data/data/com.tcl.providers.config/` is permission denied.

### Quick Start

Reportedly keeps the accessibility service alive across quick power cycles. Irrelevant here: a power cut removes standby power, so every restart is a true cold boot. The candidate setting on this TV is `system tcl_app_settings_standby_mode`.
