"""Apps: the list of apps to have on the TV (configs/apps.json), installed from
GitHub releases or the Play Store; sideloading local APKs; and uninstalling
user-installed apps.

An entry with `repo` is installed from that repo's latest GitHub release,
downloaded each time and deleted after installing. Install and update never
uninstall: always `adb install -r -d`, which keeps the app's data. An app
already at the latest release is skipped.

An entry without `repo` is a Play Store app. adb can't install from the Play
Store, so q6ctl opens the app's Play Store page on the TV, where Install is one
press of the remote, and the Play Store keeps it updated.

Picking the release file:
  1. asset_prefer, a substring hint from the catalog entry, NARROWS the
     candidates (for example TV Bro's "geckoExcluded")
  2. a match on the TV's CPU architecture family (arm64 / arm / x86_64 / x86),
     with boundary-safe matching so "arm" never matches "arm64"
  3. the one file with no architecture in its name (a universal build)
  4. otherwise ambiguous: the caller asks, or takes --asset
"""

import html
import json
import os
import re
import shlex
import tempfile
import urllib.request
from pathlib import Path

from . import adb, debloat, paths, ui

# "arm" is a substring of "arm64", and "x86" of "x86_64". A 32-bit TV taking a
# plain substring match grabbed an arm64 build for real once and failed with
# INSTALL_FAILED_NO_MATCHING_ABIS.
_AMBIGUOUS_FALLBACK = {
    "arm": re.compile(r"arm(?!64)", re.IGNORECASE),
    "x86": re.compile(r"x86(?!_64)", re.IGNORECASE),
}

ARCH_FAMILIES = {
    "arm64": ["arm64", "arm64-v8a"],
    "arm": ["armeabi-v7a", "armeabi", "arm-v7a"],
    "x86_64": ["x86_64"],
    # Bare "arm"/"x86" are matched only through _AMBIGUOUS_FALLBACK.
    "x86": [],
}


# How long, in a terminal, to wait for Install to be selected in the Play Store.
PLAY_WAIT = 300
PLAY_STORE = "com.android.vending"


# --- the app list ------------------------------------------------------------

def catalog_path():
    """configs/apps.json in the clone."""
    return paths.configs_dir() / "apps.json"


def _read_catalog():
    try:
        return json.loads(catalog_path().read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ui.Failure(f"{catalog_path()} is not valid JSON: {e}") from e


def _write_catalog(data):
    catalog_path().write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load_catalog():
    return _read_catalog()["apps"]


def source(entry):
    return "github" if entry.get("repo") else "play"


def source_label(entry):
    return entry["repo"] if entry.get("repo") else "Play Store"


def add_to_catalog(entries):
    data = _read_catalog()
    data["apps"].extend(entries)
    _write_catalog(data)


def remove_from_catalog(package):
    """Drop the entries for `package`. Returns their names."""
    data = _read_catalog()
    gone = [a["name"] for a in data["apps"] if a.get("package") == package]
    if gone:
        data["apps"] = [a for a in data["apps"] if a.get("package") != package]
        _write_catalog(data)
    return gone


def find(name):
    """Catalog entries whose name contains `name` (case-insensitive). An exact
    name or package match wins."""
    catalog = load_catalog()
    exact = [a for a in catalog if name.lower() in (a["name"].lower(), (a.get("package") or "").lower())]
    if exact:
        return exact
    return [a for a in catalog if name.lower() in a["name"].lower()]


# --- GitHub ------------------------------------------------------------------

def _request(url, accept="application/vnd.github+json"):
    headers = {"Accept": accept, "User-Agent": "q6ctl"}
    token = os.environ.get("GITHUB_TOKEN")
    if token and url.startswith("https://api.github.com/"):
        headers["Authorization"] = f"Bearer {token}"
    return urllib.request.Request(url, headers=headers)


def play_title(package):
    """The app's name from its Play Store page, or None (not on the Play Store,
    or no network)."""
    url = f"https://play.google.com/store/apps/details?id={package}&hl=en"
    try:
        with urllib.request.urlopen(_request(url, accept="text/html"), timeout=15) as resp:
            page = resp.read(4_000_000).decode("utf-8", "replace")
    except OSError:
        return None
    match = re.search(r"<title[^>]*>(.*?)</title>", page, re.S)
    if not match:
        return None
    title = html.unescape(match.group(1)).strip()
    title = re.sub(r"\s*-\s*Apps on Google Play$", "", title)
    return title or None


def latest_release(repo):
    ui.debug(f"GET https://api.github.com/repos/{repo}/releases/latest")
    with urllib.request.urlopen(_request(f"https://api.github.com/repos/{repo}/releases/latest"),
                                timeout=20) as resp:
        return json.loads(resp.read().decode())


def _download(url, dest):
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(_request(url, accept="application/octet-stream"), timeout=120) as resp, \
            open(tmp, "wb") as f:
        while chunk := resp.read(1024 * 1024):
            f.write(chunk)
    tmp.replace(dest)


# --- asset picking -----------------------------------------------------------

def _family_matches(name_lower, family):
    if any(t in name_lower for t in ARCH_FAMILIES[family]):
        return True
    fallback = _AMBIGUOUS_FALLBACK.get(family)
    return bool(fallback and fallback.search(name_lower))


def _abi_family(abi):
    abi_lower = abi.lower()
    for family in ARCH_FAMILIES:
        if _family_matches(abi_lower, family):
            return family
    return None


def _has_arch_token(name):
    return any(_family_matches(name.lower(), family) for family in ARCH_FAMILIES)


def apk_assets(assets):
    return [a for a in assets if a["name"].lower().endswith(".apk")]


def pick_asset(assets, abi, asset_prefer=None):
    """assets: [{name, browser_download_url}]. Returns one asset, or None when
    the caller must choose."""
    candidates = apk_assets(assets)
    if not candidates:
        return None
    family = _abi_family(abi)

    # asset_prefer NARROWS the candidates; it doesn't replace the ABI match.
    if asset_prefer:
        preferred = [a for a in candidates if asset_prefer.lower() in a["name"].lower()]
        if preferred:
            if family:
                for a in preferred:
                    if _family_matches(a["name"].lower(), family):
                        return a
            arch_free = [a for a in preferred if not _has_arch_token(a["name"])]
            if len(arch_free) == 1:
                return arch_free[0]
            if len(preferred) == 1:
                return preferred[0]

    if family:
        for a in candidates:
            if _family_matches(a["name"].lower(), family):
                return a

    universal = [a for a in candidates if not _has_arch_token(a["name"])]
    if len(universal) == 1:
        return universal[0]
    return None


# --- install / update --------------------------------------------------------

def _norm(version):
    """The leading dotted number: 'v1.1.2' and '1.1.2-0-gc530f5c5' are both
    '1.1.2', '32.99s' is '32.99'. Stripping every non-digit instead would turn
    a git-describe suffix into extra digits and reinstall an up-to-date app."""
    match = re.search(r"\d+(?:\.\d+)*", version or "")
    return match.group(0) if match else ""


def is_up_to_date(installed, tag):
    return bool(_norm(installed)) and _norm(installed) == _norm(tag)


def install_from_play(entry, dry_run=False):
    """Open the app's Play Store page on the TV. In a terminal, wait for Install
    to be selected there; otherwise report that the page is open."""
    package = entry["package"]
    installed = adb.package_version_name(package)
    base = {"name": entry["name"], "package": package, "installed": installed, "source": "play"}
    if installed:
        return {**base, "status": "already-installed", "detail": "the Play Store keeps it updated"}
    if dry_run:
        return {**base, "status": "would-open-play-store"}
    result = adb.shell("am start -a android.intent.action.VIEW -d "
                       + shlex.quote(f"market://details?id={package}"), check=False)
    if result.returncode != 0 or "Error" in result.stdout + result.stderr:
        return {**base, "status": "failed", "detail": adb.output(result)}
    if not ui.interactive():
        return {**base, "status": "play-store-opened", "detail": "select Install on the TV"}
    ui.info(f"The Play Store is open on the TV at {entry['name']}. Select Install with the remote.\n"
            f"Waiting up to {PLAY_WAIT // 60} minutes for it to finish...")
    for _ in range(PLAY_WAIT // 3):
        ui.pause(3)
        version = adb.package_version_name(package)
        if version:
            return {**base, "status": "installed", "latest": version}
    return {**base, "status": "failed", "detail": f"not installed after {PLAY_WAIT // 60} minutes"}


def install_app(entry, force=False, asset_name=None, dry_run=False):
    """Install or update one app from the list. Returns a result dict; raises
    only for real failures (network, adb)."""
    if source(entry) == "play":
        return install_from_play(entry, dry_run=dry_run)
    package = entry.get("package")
    release = latest_release(entry["repo"])
    tag = release.get("tag_name", "")
    installed = adb.package_version_name(package) if package else None
    base = {"name": entry["name"], "package": package, "installed": installed, "latest": tag}

    if not force and installed and is_up_to_date(installed, tag):
        return {**base, "status": "up-to-date"}

    candidates = apk_assets(release.get("assets", []))
    if not candidates:
        return {**base, "status": "failed", "detail": f"{entry['repo']} {tag} has no .apk file"}
    if asset_name:
        matches = [a for a in candidates if asset_name.lower() in a["name"].lower()]
        asset = matches[0] if matches else None
        if not asset:
            raise ui.UsageError(f"--asset {asset_name!r} matches no file in {entry['repo']} {tag}: "
                                + ", ".join(a["name"] for a in candidates))
    else:
        asset = pick_asset(candidates, adb.get_prop("ro.product.cpu.abi"), entry.get("asset_prefer"))
    if asset is None:
        return {**base, "status": "ambiguous", "candidates": [a["name"] for a in candidates]}

    if dry_run:
        return {**base, "status": "would-install", "asset": asset["name"]}

    # A temporary folder, deleted after installing: GitHub keeps every release.
    with tempfile.TemporaryDirectory(prefix="q6ctl-") as tmp:
        dest = Path(tmp) / "app.apk"
        ui.info(f"Downloading {asset['name']}...")
        _download(asset["browser_download_url"], dest)
        ui.info(f"Installing {entry['name']} {tag}...")
        result = adb.install(dest, check=False)
    if result.returncode != 0 or "Success" not in result.stdout:
        return {**base, "status": "failed", "asset": asset["name"], "detail": adb.output(result)}

    out = {**base, "status": "installed", "asset": asset["name"]}
    if entry.get("set_home_activity"):
        adb.shell(f"cmd package set-home-activity --user 0 {entry['set_home_activity']}", check=False)
        out["preferred_home"] = bool(package and adb.is_preferred_home_activity(package))
    return out


def catalog_status():
    """Listed apps with their installed version (no network)."""
    return [{
        "name": a["name"],
        "package": a.get("package"),
        "source": source(a),
        "repo": a.get("repo"),
        "installed": adb.package_version_name(a["package"]) if a.get("package") else None,
    } for a in load_catalog()]


def installers():
    """{package: installer} for user-installed apps; installer is None for an
    APK installed by hand (adb, Downloader, a file manager)."""
    out = {}
    for line in adb.shell_lines("pm list packages -i -3 --user 0"):
        match = re.match(r"package:(\S+)\s+installer=(\S+)", line.strip())
        if match:
            out[match.group(1)] = None if match.group(2) == "null" else match.group(2)
    return out


def unlisted_apps():
    """User-installed apps that aren't in the app list."""
    listed = {a.get("package") for a in load_catalog()}
    return [p for p in removable_apps() if p not in listed]


def new_entry(package, installer=None, repo=None, name=None):
    """A list entry for `package`: from GitHub when `repo` is given, from the
    Play Store when the Play Store installed it. None when neither (an APK
    installed by hand, with no repo given)."""
    if repo:
        release = latest_release(repo)
        if not apk_assets(release.get("assets", [])):
            raise ui.UsageError(f"{repo}'s latest release ({release.get('tag_name')}) has no .apk file.")
        return {"name": name or repo.split("/")[-1], "repo": repo, "package": package}
    if installer != PLAY_STORE:
        return None
    return {"name": name or play_title(package) or package, "package": package}


# --- sideload ----------------------------------------------------------------

def local_apks(directory):
    directory = Path(directory)
    if not directory.is_dir():
        return []
    return sorted(directory.glob("*.apk"))


def sideload(apk_paths):
    results = []
    for apk in apk_paths:
        ui.info(f"Installing {apk.name}...")
        result = adb.install(apk, check=False)
        ok = result.returncode == 0 and "Success" in result.stdout
        results.append({"file": str(apk), "status": "installed" if ok else "failed",
                        "detail": adb.output(result)})
    return results


# --- uninstall ---------------------------------------------------------------

def user_apps():
    """Third-party apps as the TV reports them now."""
    return sorted(adb.pm_list_packages("-3"))


def preinstalled_apps():
    """Apps that came with the TV and can be opened from its home screen
    (enabled, with a TV launcher entry)."""
    out = adb.shell("cmd package query-activities --brief -a android.intent.action.MAIN "
                    "-c android.intent.category.LEANBACK_LAUNCHER", check=False).stdout
    launchable = {line.strip().split("/")[0] for line in out.splitlines() if "/" in line}
    return sorted(launchable - set(user_apps()))


# How the TV compares to the list, per app.
STATES = {"ok": "ok", "missing": "not installed", "unlisted": "not in list", "preinstalled": "came with TV"}


def overview():
    """Every app to show, with how the TV compares to the list (no network).
    state: ok (listed and installed), missing (listed, not installed),
    unlisted (installed, not listed) or preinstalled (came with the TV, shown
    read-only: Debloat manages those)."""
    rows = [{**a, "listed": True, "state": "ok" if a["installed"] else "missing"} for a in catalog_status()]
    listed = {r["package"] for r in rows}
    by = installers()
    for p in unlisted_apps():
        rows.append({"name": p, "package": p, "repo": None, "listed": False, "installed": adb.package_version_name(p),
                     "source": "play" if by.get(p) == PLAY_STORE else "apk", "state": "unlisted"})
    for p in preinstalled_apps():
        if p not in listed:
            rows.append({"name": p, "package": p, "repo": None, "listed": False,
                         "installed": adb.package_version_name(p), "source": "preinstalled", "state": "preinstalled"})
    return rows


def source_text(row):
    return {"github": f"GitHub: {row.get('repo')}", "play": "Play Store", "apk": "APK file",
            "preinstalled": "Came with the TV"}[row["source"]]


def removable_apps():
    """user_apps() minus everything uninstall() would refuse. Some factory TCL
    apps (com.tcl.browser) are classed third-party by pm despite being
    catalogued bloat."""
    catalogued = {e["id"] for e in debloat.load_catalog()}
    return [p for p in user_apps() if p not in debloat.HARD_BLOCKED and p not in catalogued]


def check_removable(package):
    from . import launcher

    if package == launcher.PACKAGE and launcher.STOCK_LAUNCHER in adb.pm_list_packages("-d"):
        raise ui.Failure("Projectivy is the only Home app while the stock launcher is disabled. "
                         "Run `q6ctl launcher restore` first, or the TV is left without a launcher.")
    if package in debloat.HARD_BLOCKED:
        raise ui.Failure(f"{package} is system-critical. Refusing.")
    if package in {e["id"] for e in debloat.load_catalog()}:
        raise ui.Failure(f"{package} is a pre-installed TCL/system app. Use `q6ctl debloat` for it.")
    # Re-queried from the TV: this guard keeps the feature away from system apps,
    # so it must not run on stale data.
    if package not in user_apps():
        raise ui.Failure(f"{package} is not a user-installed app on the TV. Refusing.")


def uninstall(package):
    """Uninstall a user-installed app. Unlike debloat, NOT reversible: a
    third-party app has no /system copy, so its APK and data are gone."""
    check_removable(package)
    # No --user 0: for a third-party app, `pm uninstall --user 0` reports
    # Success but only hides the app for that user.
    result = adb.shell(f"pm uninstall {package}", check=False)
    still_there = package in user_apps()
    ok = result.returncode == 0 and "Failure" not in result.stdout and not still_there
    return {"package": package, "status": "uninstalled" if ok else "failed",
            "detail": adb.output(result)}
