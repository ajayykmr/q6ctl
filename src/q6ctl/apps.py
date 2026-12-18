"""Apps: install and update from GitHub releases, sideload local APKs, and
uninstall user-installed apps.

Install and update never uninstall: always `adb install -r -d`, which keeps the
app's data. An app already at the latest release is skipped.

Picking the release file:
  1. asset_prefer, a substring hint from the catalog entry, NARROWS the
     candidates (for example TV Bro's "geckoExcluded")
  2. a match on the TV's CPU architecture family (arm64 / arm / x86_64 / x86),
     with boundary-safe matching so "arm" never matches "arm64"
  3. the one file with no architecture in its name (a universal build)
  4. otherwise ambiguous: the caller asks, or takes --asset
"""

import json
import os
import re
import tempfile
import urllib.request
from pathlib import Path

from . import adb, changelog, debloat, paths, ui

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


# --- catalog -----------------------------------------------------------------

def load_catalog():
    """Bundled apps, plus apps.json in the config folder (same name replaces)."""
    apps = {a["name"]: a for a in paths.bundled_json("apps.json")["apps"]}
    user = paths.user_json("apps.json")
    for a in (user or {}).get("apps", []):
        apps[a["name"]] = a
    return list(apps.values())


def find(name):
    """Catalog entries whose name contains `name` (case-insensitive). An exact
    match wins."""
    catalog = load_catalog()
    exact = [a for a in catalog if a["name"].lower() == name.lower()]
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


def install_app(entry, force=False, asset_name=None, dry_run=False):
    """Install or update one catalog app. Returns a result dict; raises only for
    real failures (network, adb)."""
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
    changelog.append({
        "module": "github_apps",
        "repo": entry["repo"],
        "package": package,
        "tag": tag,
        "asset": asset["name"],
    })
    return out


def catalog_status():
    """Catalog apps with their installed version (no network)."""
    return [{
        "name": a["name"],
        "package": a.get("package"),
        "repo": a["repo"],
        "installed": adb.package_version_name(a["package"]) if a.get("package") else None,
    } for a in load_catalog()]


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
        if ok:
            changelog.append({"module": "sideload", "file": apk.name})
    return results


# --- uninstall ---------------------------------------------------------------

def user_apps():
    """Third-party apps as the TV reports them now."""
    return sorted(adb.pm_list_packages("-3"))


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
    if ok:
        changelog.append({
            "module": "user_app_uninstall",
            "package": package,
            "action": "uninstall",
            "note": "third-party app: not restorable, no /system copy",
        })
    return {"package": package, "status": "uninstalled" if ok else "failed",
            "detail": adb.output(result)}
