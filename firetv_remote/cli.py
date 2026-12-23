"""Command line: no args opens the GUI; `send URL` / `key NAME` for the terminal."""

import argparse
import json
import sys
import time
import urllib.request


def _post(cfg, url):
    req = urllib.request.Request(
        f"http://127.0.0.1:{cfg['server_port']}/send",
        data=json.dumps({"url": url, "token": cfg["token"]}).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read() or b"{}")


def _direct_tv(cfg):
    from . import adb, config

    def save_mac(m):
        cfg["mac"] = m
        config.save(cfg)
    tv = adb.FireTV(cfg["host"], cfg["port"], cfg["adb_path"],
                    mac=cfg.get("mac", ""), on_mac=save_mac)
    tv.start()
    for _ in range(60):
        if tv.status.ok or tv.status.state not in (adb.DISCONNECTED, adb.CONNECTING):
            break
        time.sleep(0.25)
    return tv


def _smarttube_timer(on):
    import os
    import subprocess
    from . import smarttube
    exe = os.path.realpath(sys.argv[0]) if sys.argv[0].endswith("firetv-remote") \
        else os.path.expanduser("~/.local/bin/firetv-remote")
    unit = smarttube.enable_auto_update(exe) if on else None
    if not on:
        subprocess.run(["systemctl", "--user", "disable", "--now",
                        f"{smarttube.UNIT}.timer"], capture_output=True)
        smarttube.disable_auto_update()
    subprocess.run(["systemctl", "--user", "daemon-reload"])
    if on:
        r = subprocess.run(["systemctl", "--user", "enable", "--now", f"{unit}.timer"],
                           capture_output=True, text=True)
        if r.returncode != 0:
            print(r.stderr.strip(), file=sys.stderr); return 1
        print("Auto-update on: checks at 4 AM and 4 PM (or when the laptop wakes, if it missed one).\n"
              f"Log: journalctl --user -u {unit}.service")
    else:
        print("Auto-update off.")
    return 0


def _wake(cfg):
    from . import adb
    tv = _direct_tv(cfg)
    try:
        if not tv.status.ok and not tv.power_on():
            print("The TV is unreachable and its MAC address isn't known yet. Wake it "
                  "with the remote once while this computer is connected, and "
                  "next time this will work.", file=sys.stderr)
            return 1
        if tv.status.ok:
            tv.key("wakeup")
        for _ in range(120):  # up to ~30 s
            if tv.status.state == adb.CONNECTED:
                print("TV is on."); time.sleep(0.5); return 0
            time.sleep(0.25)
        print(tv.status.message or "The TV didn't wake up.", file=sys.stderr)
        return 1
    finally:
        tv.stop()


def main(argv=None):
    p = argparse.ArgumentParser(prog="firetv-remote",
                                description="Control a Fire TV over ADB.")
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("send", help="open a Netflix/YouTube/… link on the TV")
    s.add_argument("url")
    k = sub.add_parser("key", help="press remote keys, e.g. `key home` or `key down down ok`")
    k.add_argument("names", nargs="+")
    t = sub.add_parser("type", help="type text into the focused field on the TV")
    t.add_argument("text")
    sub.add_parser("wake", help="turn the TV on, even from deep sleep (Wake-on-LAN)")
    sub.add_parser("detect", help="show which service a link belongs to").add_argument("url")
    st = sub.add_parser("smarttube", help="install/update SmartTube (ad-free YouTube)")
    st.add_argument("action", choices=["status", "update", "auto-update-on", "auto-update-off"])
    st.add_argument("--force", action="store_true", help="reinstall / update even if SmartTube is on screen")
    args = p.parse_args(argv)

    from . import config
    cfg = config.load()

    if args.cmd is None:
        from .app import main as gui
        return gui()

    if args.cmd == "detect":
        from .links import detect
        t = detect(args.url)
        print(f"{t.service.name}: {t.label} -> {t.url} [{t.service.status}]" if t
              else "unsupported")
        return 0 if t else 1

    if args.cmd == "send":
        try:  # prefer the running app (it already holds the connection)
            r = _post(cfg, args.url)
            print(r.get("message", r)); return 0 if r.get("ok") else 1
        except OSError:
            pass
        from . import links
        tv = _direct_tv(cfg)
        ok, msg = links.send(tv, args.url)
        print(msg); return 0 if ok else 1

    if args.cmd == "wake":
        return _wake(cfg)

    if args.cmd == "smarttube" and args.action.startswith("auto-update"):
        return _smarttube_timer(args.action == "auto-update-on")

    tv = _direct_tv(cfg)
    if not tv.status.ok:
        print(tv.status.message or "not connected", file=sys.stderr); return 1
    if args.cmd == "smarttube":
        from . import smarttube
        try:
            if args.action == "status":
                have = smarttube.installed_version(tv)
                latest = smarttube.latest_release(smarttube.tv_abi(tv))["version"]
                print(f"installed: {have or 'no'}\nlatest stable: {latest}\n"
                      f"auto-update: {'on' if smarttube.auto_update_status() else 'off'}")
            else:
                print(smarttube.update(tv, force=args.force))
            return 0
        except Exception as e:  # noqa: BLE001
            print(f"SmartTube: {e}", file=sys.stderr); return 1
        finally:
            tv.stop()
    if args.cmd == "key":
        from .adb import KEYS
        bad = [n for n in args.names if n not in KEYS and not n.isdigit()]
        if bad:
            print("unknown keys: " + ", ".join(bad) + "\nknown: " + " ".join(KEYS),
                  file=sys.stderr); return 2
        for n in args.names:
            tv.key(n)
    else:
        tv.text(args.text)
    time.sleep(0.3)
    while not tv._keys.empty():
        time.sleep(0.1)
    time.sleep(1.0)
    tv.stop()
    return 0
