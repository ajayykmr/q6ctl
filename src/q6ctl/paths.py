"""Where q6ctl keeps things, on every OS (via platformdirs).

Settings precedence: flag, then environment variable, then the user config file
(`config.json` in the config folder), then the default.

  config.json keys        environment variable       default
  wallpapers_dir          Q6CTL_WALLPAPERS_DIR       <data folder>/wallpapers
  apk_dir                 Q6CTL_APK_DIR              <data folder>/apk

The config folder can also hold `apps.json`, which adds apps to (or replaces
apps in, by name) the bundled install catalog.
"""

import json
import os
from importlib import resources
from pathlib import Path

from platformdirs import PlatformDirs

_dirs = PlatformDirs("q6ctl", appauthor=False)


def config_dir():
    return Path(os.environ.get("Q6CTL_CONFIG_DIR") or _dirs.user_config_path)


def state_dir():
    """Changelog and the last-connected TV."""
    return Path(os.environ.get("Q6CTL_STATE_DIR") or _dirs.user_state_path)


def data_dir():
    """Pulled backups and the default wallpaper and APK folders."""
    return Path(os.environ.get("Q6CTL_DATA_DIR") or _dirs.user_data_path)


def user_config():
    path = config_dir() / "config.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        from .ui import Failure

        raise Failure(f"{path} is not valid JSON: {e}") from e


def setting(key, env, default, flag=None):
    if flag:
        return Path(flag).expanduser()
    if os.environ.get(env):
        return Path(os.environ[env]).expanduser()
    value = user_config().get(key)
    if value:
        return Path(value).expanduser()
    return default


def wallpapers_dir(flag=None):
    return setting("wallpapers_dir", "Q6CTL_WALLPAPERS_DIR", data_dir() / "wallpapers", flag)


def apk_dir(flag=None):
    return setting("apk_dir", "Q6CTL_APK_DIR", data_dir() / "apk", flag)


def bundled_json(name):
    return json.loads(resources.files("q6ctl.data").joinpath(name).read_text(encoding="utf-8"))


def user_json(name):
    path = config_dir() / name
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        from .ui import Failure

        raise Failure(f"{path} is not valid JSON: {e}") from e
