# Recovery: getting the stock Google TV launcher back

Use this if the TV shows a blank or black Home screen, boot-loops, or Home stops working after `q6ctl launcher set`.

## 1. Connect

Wireless debugging comes back on its own after a real restart. Pairing trust survives it; only the port changes.

```
q6ctl connect
```

If q6ctl isn't available, use adb directly:

```
adb mdns services
```

```
adb connect <TV-IP>:<PORT>
```

Use the `_adb-tls-connect` line's address. If nothing is listed, wait about 30 seconds and try again. If it's still empty, turn Wireless debugging off and on in the TV's Developer options.

## 2. Re-enable both launcher packages

```
q6ctl launcher restore --yes
```

Or with adb, in this order:

```
adb shell pm enable --user 0 com.google.android.apps.tv.launcherx
```

```
adb shell pm enable --user 0 com.google.android.tungsten.setupwraith
```

**The order matters.** launcherx goes back first. Enabling setupwraith while launcherx is still disabled is the exact state that boot-looped the TV: setupwraith's broken `RecoveryActivity` becomes the top Home candidate with no working launcher behind it.

## 3. Check

```
q6ctl status
```

Or press Home and check what's in front:

```
adb shell input keyevent KEYCODE_HOME
```

```
adb shell "dumpsys activity activities | grep topResumedActivity"
```

## If the screen is blank but the remote works

While the stock launcher is disabled, the remote's Settings (cog) button doesn't work, so Settings can't be reached from the remote. If adb still connects, re-enable the stock launcher as above. Otherwise use the last resort below.

## Last resort (erases everything)

TCL hardware recovery: unplug the TV for about 30 seconds, hold the Power button, plug it back in while still holding, wait for the Recovery Mode menu, and choose "Wipe Data/Factory Reset". This gives a working TV but erases all apps, sign-ins and every change q6ctl made.
