"""q6ctl: set up a TCL Q6C Google TV over adb."""

try:
    from importlib.metadata import PackageNotFoundError, version

    __version__ = version("q6ctl")
except PackageNotFoundError:
    __version__ = "0.1.0"
