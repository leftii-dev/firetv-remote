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
    from . import adb
    tv = adb.FireTV(cfg["host"], cfg["port"], cfg["adb_path"])
    tv.start()
    for _ in range(60):
        if tv.status.ok or tv.status.state not in (adb.DISCONNECTED, adb.CONNECTING):
            break
        time.sleep(0.25)
    return tv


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
    sub.add_parser("detect", help="show which service a link belongs to").add_argument("url")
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

    tv = _direct_tv(cfg)
    if not tv.status.ok:
        print(tv.status.message or "not connected", file=sys.stderr); return 1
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
