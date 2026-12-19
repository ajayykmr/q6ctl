"""Where q6ctl keeps things, the same way on every OS.

Your files (wallpapers, APKs to sideload, Projectivy backups) live in the data
folder: `data/` in the clone q6ctl runs from, which git ignores. Outside a
clone (a non-editable install) it is the OS data folder from platformdirs.
Settings (`config.json`) stay in the OS config folder, and adb, when q6ctl
downloads it, goes to the OS cache folder: both are found by platformdirs.

Settings precedence: flag, then environment variable, then the user config file
(`config.json` in the config folder), then the default.

  config.json keys        environment variable       default
  wallpapers_dir          Q6CTL_WALLPAPERS_DIR       <data folder>/wallpapers
  apk_dir                 Q6CTL_APK_DIR              <data folder>/apk
"""

import json
import os
from importlib import resources
from pathlib import Path

from platformdirs import PlatformDirs

_dirs = PlatformDirs("q6ctl", appauthor=False)


def config_dir():
    return Path(os.environ.get("Q6CTL_CONFIG_DIR") or _dirs.user_config_path)


def clone_dir():
    """The clone q6ctl runs from (installed with `uv tool install -e .`), or
    None when it runs from an installed copy."""
    root = Path(__file__).resolve().parents[2]
    return root if (root / "pyproject.toml").is_file() else None


def data_dir():
    """Your files: pulled backups and the default wallpaper and APK folders."""
    if os.environ.get("Q6CTL_DATA_DIR"):
        return Path(os.environ["Q6CTL_DATA_DIR"])
    clone = clone_dir()
    return clone / "data" if clone else _dirs.user_data_path


def cache_dir():
    """Downloads q6ctl can fetch again (adb's platform-tools)."""
    return Path(os.environ.get("Q6CTL_CACHE_DIR") or _dirs.user_cache_path)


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

