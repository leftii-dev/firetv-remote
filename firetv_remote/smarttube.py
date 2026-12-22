"""Install and keep SmartTube (ad-free YouTube client) up to date on the TV.

SmartTube is an open-source YouTube app for Android TV:
https://github.com/yuliskov/SmartTube. Google changes YouTube often and
SmartTube ships fixes quickly, so this checks GitHub for a newer stable
release and installs it over ADB.

Safety:
- Downloads only from the official GitHub repo's releases, and checks the file
  against the SHA-256 digest GitHub publishes for it.
- Android itself refuses an update signed by a different key than the
  installed copy, so a tampered APK can't replace a genuine install.
- Never updates while SmartTube is on screen (it would stop playback).
"""

import hashlib
import json
import os
import re
import time
import urllib.request
from pathlib import Path

PACKAGE = "org.smarttube.stable"
REPO = "yuliskov/SmartTube"
API = f"https://api.github.com/repos/{REPO}/releases?per_page=15"
CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "firetv-remote"
REMOTE_TMP = "/data/local/tmp/firetv-remote-smarttube.apk"


def _vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def installed_version(tv):
    rc, out = tv.shell(f"dumpsys package {PACKAGE} | grep -m1 versionName=", timeout=10)
    m = re.search(r"versionName=(\S+)", out)
    return m.group(1) if rc == 0 and m else None


def tv_abi(tv):
    rc, out = tv.shell("getprop ro.product.cpu.abi", timeout=5)
    out = out.strip()
    return out if out in ("armeabi-v7a", "arm64-v8a", "x86") else "universal"


def latest_release(abi):
    """Newest stable release asset for this ABI: dict(version, name, url, sha256)."""
    req = urllib.request.Request(API, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": "firetv-remote"})
    with urllib.request.urlopen(req, timeout=20) as r:
        releases = json.load(r)
    for rel in releases:
        if rel.get("prerelease") or rel.get("draft"):
            continue
        for want in (abi, "universal"):
            for a in rel.get("assets", []):
                m = re.fullmatch(r"SmartTube_stable_([\d.]+)_" + re.escape(want) + r"\.apk", a["name"])
                if m:
                    digest = (a.get("digest") or "").removeprefix("sha256:")
                    return {"version": m.group(1), "name": a["name"],
                            "url": a["browser_download_url"], "sha256": digest}
    raise RuntimeError("no stable SmartTube release found on GitHub")


def download(asset):
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / asset["name"]
    if not path.exists() or _sha256(path) != asset["sha256"]:
        tmp = path.with_suffix(".part")
        req = urllib.request.Request(asset["url"], headers={"User-Agent": "firetv-remote"})
        with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
            while chunk := r.read(1 << 16):
                f.write(chunk)
        tmp.replace(path)
    if not asset["sha256"]:
        raise RuntimeError("GitHub published no checksum for this file; not installing it")
    if _sha256(path) != asset["sha256"]:
        path.unlink(missing_ok=True)
        raise RuntimeError("download doesn't match GitHub's checksum; not installing it")
    for old in CACHE.glob("SmartTube_stable_*.apk"):  # keep only the newest
        if old != path:
            old.unlink(missing_ok=True)
    return path


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def foreground_package(tv):
    rc, out = tv.shell("dumpsys activity activities | grep -m1 mResumedActivity", timeout=10)
    m = re.search(r"u0 ([\w.]+)/", out)
    return m.group(1) if m else None


def install(tv, apk_path):
    """Copy the APK to the TV and install it there. (Streamed `adb install`
    can hang on Fire OS; push + pm install reports errors reliably.)"""
    rc, out = tv._adb("-s", tv.serial, "push", str(apk_path), REMOTE_TMP, timeout=300)
    if rc != 0:
        raise RuntimeError(f"copy to TV failed: {out.splitlines()[-1] if out else rc}")
    try:
        rc, out = tv.shell(f"pm install -r {REMOTE_TMP}", timeout=300)
    finally:
        tv.shell(f"rm -f {REMOTE_TMP}", timeout=10)
    if "Success" not in out:
        if "UPDATE_INCOMPATIBLE" in out:
            raise RuntimeError("the new APK is signed by a different key than the installed "
                               "SmartTube; refusing (uninstall SmartTube first if you trust it)")
        raise RuntimeError(f"install failed: {out.strip().splitlines()[-1] if out else rc}")


def update(tv, force=False, log=print):
    """Install or update SmartTube. Returns a short status string."""
    have = installed_version(tv)
    asset = latest_release(tv_abi(tv))
    if have and _vtuple(have) >= _vtuple(asset["version"]) and not force:
        return f"SmartTube {have} is up to date"
    if have and foreground_package(tv) == PACKAGE and not force:
        return f"SmartTube {asset['version']} available, but SmartTube is on screen; will retry later"
    log(f"Downloading {asset['name']}…")
    path = download(asset)
    log(f"Installing SmartTube {asset['version']} (was {have or 'not installed'})…")
    install(tv, path)
    now = installed_version(tv)
    if not now or _vtuple(now) < _vtuple(asset["version"]):
        raise RuntimeError(f"install reported success but TV has version {now}")
    return f"SmartTube updated: {have or 'none'} → {now}"


# ---- daily auto-update via a systemd user timer ----------------------------

UNIT_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "systemd" / "user"
UNIT = "firetv-remote-smarttube-update"


def enable_auto_update(exe):
    UNIT_DIR.mkdir(parents=True, exist_ok=True)
    (UNIT_DIR / f"{UNIT}.service").write_text(f"""[Unit]
Description=Update SmartTube on the Fire TV
After=network-online.target

[Service]
Type=oneshot
ExecStart={exe} smarttube update
""")
    (UNIT_DIR / f"{UNIT}.timer").write_text(f"""[Unit]
Description=Check for SmartTube updates for the Fire TV twice a day

[Timer]
OnCalendar=*-*-* 04,16:00
RandomizedDelaySec=20min
Persistent=true

[Install]
WantedBy=timers.target
""")
    return UNIT


def auto_update_status():
    return (UNIT_DIR / f"{UNIT}.timer").exists()


def disable_auto_update():
    for ext in ("service", "timer"):
        (UNIT_DIR / f"{UNIT}.{ext}").unlink(missing_ok=True)
    return UNIT


def now_str():
    return time.strftime("%Y-%m-%d %H:%M")
