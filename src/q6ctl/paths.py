"""Where q6ctl keeps things, the same way on every OS.

The lists you edit (apps, debloat, DNS providers) are in `configs/` in the
clone, committed. Your files (wallpapers, APKs to sideload, Projectivy backups)
live in the data folder: `data/` in the clone q6ctl runs from, which git ignores. Outside a
clone (a non-editable install) it is the OS data folder from platformdirs.
adb, when q6ctl downloads it, goes to the OS cache folder (from platformdirs).

A folder setting comes from its flag, then its environment variable, then the
default:

  environment variable       default
  Q6CTL_WALLPAPERS_DIR       <data folder>/wallpapers
  Q6CTL_APK_DIR              <data folder>/apk
"""

import json
import os
from pathlib import Path

from platformdirs import PlatformDirs

_dirs = PlatformDirs("q6ctl", appauthor=False)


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


def setting(env, default, flag=None):
    if flag:
        return Path(flag).expanduser()
    if os.environ.get(env):
        return Path(os.environ[env]).expanduser()
    return default


def wallpapers_dir(flag=None):
    return setting("Q6CTL_WALLPAPERS_DIR", data_dir() / "wallpapers", flag)


def apk_dir(flag=None):
    return setting("Q6CTL_APK_DIR", data_dir() / "apk", flag)


def configs_dir():
    """`configs/` in the clone: the app list, the debloat list and the DNS
    providers, which you can edit and commit."""
    clone = clone_dir()
    if not clone:
        from .ui import Failure

        raise Failure("q6ctl reads its lists from configs/ in its clone. Install it from a clone "
                      "with `uv tool install -e .`.")
    return clone / "configs"


def config_json(name):
    path = configs_dir() / name
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        from .ui import Failure

        raise Failure(f"{path} is not valid JSON: {e}") from e

