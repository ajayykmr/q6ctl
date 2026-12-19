# Troubleshooting

## If the TV gets stuck after `launcher set`

Use this if the TV boot-loops, shows a blank or black Home screen, or Home stops working.

1. Put the stock launcher back:

   ```
   q6ctl launcher restore --yes
   ```

   If q6ctl isn't available, find the TV's address with `adb mdns services` (the `_adb-tls-connect` line), connect with `adb connect <TV-IP>:<PORT>`, then enable both packages in this order:

   ```
   adb shell pm enable --user 0 com.google.android.apps.tv.launcherx
   ```

   ```
   adb shell pm enable --user 0 com.google.android.tungsten.setupwraith
   ```

   The order matters: see [why](#why-the-order-matters) below.

2. Check that Home works: `q6ctl status`, or press Home on the remote.

If adb can't reach the TV and the screen is blank, Settings can't be opened from the remote either (the cog button needs the stock launcher). The last resort is TCL's hardware recovery, which erases all apps, sign-ins and every change q6ctl made: unplug the TV for about 30 seconds, hold the Power button on the TV, plug it back in while still holding it, wait for the Recovery Mode menu, and choose "Wipe Data/Factory Reset".

## How the Home app is replaced

The Home button has to open Projectivy and keep doing so after a cold boot (a power cut), not only after standby.

Google TV registers four Home apps: its launcher (`com.google.android.apps.tv.launcherx`), an emergency recovery screen (`com.google.android.tungsten.setupwraith`), Projectivy, and Android's fallback in Settings. Making Projectivy the preferred Home app isn't enough: Google TV ignores the preference while its launcher is enabled. So `q6ctl launcher set`:

1. makes Projectivy the preferred Home app, and checks that the TV recorded it as the default for Home before changing anything else
2. disables the recovery screen
3. disables the launcher

`q6ctl launcher restore` enables them in the reverse order. If a step fails, `launcher set` undoes only what it changed, and `launcher restore` stops at the first failure rather than carry on into an unsafe state. On a TV that doesn't report codename `G08` (the Q6C), `launcher set` warns and asks before going ahead.

### Why the order matters

With only the launcher disabled, the recovery screen becomes the top Home app. It can't load, so the TV boot-loops: this happened during development, and recovery took a power cycle and re-enabling the launcher over adb. Disabling the recovery screen first and enabling it last means it's never the top Home app without a working launcher behind it.

### What you lose

- The remote's Settings (cog) button and Google TV's Quick Settings panel stop working. The remote's ≡ button still opens TCL's quick settings (brightness, picture, sound), and Settings stays reachable from Projectivy's menu.
- Notifications can't be opened, TV update notices included: check for updates in Settings.
- Uninstalling Projectivy while the stock launcher is off would leave no Home app, so `q6ctl apps uninstall` refuses it until `q6ctl launcher restore`.

### Tried and rejected

- **Projectivy's accessibility service** (and AT4K Launcher's): routes Home while it runs, but every cold boot switches it off, and turning it back on over adb is undone within a second by TCL's system app. Projectivy's version also flashed the stock launcher before switching.
- **Letting Projectivy start itself at boot** (`appops set com.spocky.projengmenu AUTO_START allow` plus the battery-optimization allowlist): TCL's boot optimizer resets the permission at every boot. It only lets packages starting with `com.google`, `com.tcl` or `com.spotify` start in the first 60 seconds.
- **Adding Projectivy to that boot allowlist:** the policy can be read but not changed over adb without root.
- **Quick Start (fast standby):** keeps state only through standby; a power cut is always a cold boot.
