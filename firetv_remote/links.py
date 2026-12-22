"""Turn a browser URL into an `am start` deep link for the matching TV app.

Each service records how well its deep links were found to work on a real
Fire TV (see the table in the README):
  verified   - opens the exact title
  home       - only opens the app's home screen
  untested   - expected to work from the app's declared link handlers
  launch     - app declares no web links; we can only open the app
"""

import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlparse, urlencode

from .adb import shell_quote


@dataclass
class Service:
    key: str
    name: str
    packages: list
    status: str = "untested"
    note: str = ""


SERVICES = {s.key: s for s in [
    Service("netflix", "Netflix", ["com.netflix.ninja"], "verified"),
    Service("youtube", "YouTube", ["com.amazon.firetv.youtube", "com.google.android.youtube.tv"]),
    Service("prime", "Prime Video", ["com.amazon.firebat", "com.amazon.avod"]),
    Service("hulu", "Hulu", ["com.hulu.plus"]),
    Service("disney", "Disney+", ["com.disney.disneyplus"]),
    Service("max", "Max", ["com.hbo.hbonow"]),
    Service("paramount", "Paramount+", ["com.cbs.ott"]),
    Service("peacock", "Peacock", ["com.peacock.peacockfiretv"], "launch",
            "Peacock's Fire TV app declares no web links, so links only open the app."),
    Service("tubi", "Tubi", ["com.tubitv.ott"]),
    Service("pluto", "Pluto TV", ["tv.pluto.android"]),
    Service("plex", "Plex", ["com.plexapp.android"]),
    Service("spotify", "Spotify", ["com.spotify.tv.android"]),
]}


@dataclass
class Target:
    service: Service
    url: str            # the URL handed to the app
    label: str          # what we detected, for display
    extras: dict = field(default_factory=dict)
    component: str = "" # explicit activity, when needed


def _host(u):
    h = (u.hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def detect(raw):
    """Return a Target for a supported URL, or None."""
    raw = (raw or "").strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = "https://" + raw
    u = urlparse(raw)
    host, path, q = _host(u), u.path, parse_qs(u.query)
    S = SERVICES

    if host.endswith("netflix.com"):
        m = re.search(r"/(title|watch)/(\d+)", path)
        kind, vid = (m.group(1), m.group(2)) if m else ("title", (q.get("jbv") or [""])[0])
        if vid.isdigit():
            return Target(S["netflix"], f"https://www.netflix.com/{kind}/{vid}",
                          f"{'play' if kind == 'watch' else 'title page'} {vid}",
                          extras={"source": "30"},
                          component="com.netflix.ninja/.MainActivity")
        return Target(S["netflix"], "https://www.netflix.com/browse", "home",
                      extras={"source": "30"}, component="com.netflix.ninja/.MainActivity")

    if host in ("youtube.com", "m.youtube.com", "youtu.be", "music.youtube.com"):
        vid = None
        if host == "youtu.be":
            vid = path.strip("/").split("/")[0]
        elif "v" in q:
            vid = q["v"][0]
        else:
            m = re.match(r"/(shorts|live|embed)/([\w-]{6,})", path)
            vid = m.group(2) if m else None
        if vid:
            params = {"v": vid}
            t = (q.get("t") or q.get("start") or [None])[0]
            if t:
                params["t"] = t
            if "list" in q:
                params["list"] = q["list"][0]
            return Target(S["youtube"], "https://www.youtube.com/watch?" + urlencode(params),
                          f"video {vid}")
        if "list" in q:
            return Target(S["youtube"], "https://www.youtube.com/playlist?list=" + q["list"][0],
                          "playlist")
        return Target(S["youtube"], "https://www.youtube.com" + path, "page")

    if host.endswith("primevideo.com") or (host.startswith("amazon.") and "/video/" in path) \
            or host == "watch.amazon.com":
        m = re.search(r"/detail/(?:[^/]+/)?([A-Za-z0-9.]{10,})", path) \
            or re.search(r"/gp/video/detail/([A-Za-z0-9.]{10,})", path)
        vid = m.group(1) if m else (q.get("gti") or q.get("asin") or [""])[0]
        if vid:
            key = "asin" if re.fullmatch(r"B0[A-Z0-9]{8}", vid) else "gti"
            return Target(S["prime"], f"https://watch.amazon.com/detail?{key}={vid}",
                          f"title {vid}")
        return Target(S["prime"], "https://watch.amazon.com/landing", "home")

    if host.endswith("hulu.com"):
        return Target(S["hulu"], f"https://www.hulu.com{path}", _tail(path))

    if host.endswith("disneyplus.com"):
        return Target(S["disney"], f"https://www.disneyplus.com{path}", _tail(path))

    if host in ("max.com", "play.max.com", "hbomax.com", "play.hbomax.com"):
        return Target(S["max"], f"https://play.max.com{path}", _tail(path))

    if host.endswith("paramountplus.com"):
        return Target(S["paramount"], f"https://www.paramountplus.com{path}", _tail(path))

    if host.endswith("peacocktv.com"):
        return Target(S["peacock"], raw, "app")

    if host.endswith("tubitv.com"):
        return Target(S["tubi"], f"https://tubitv.com{path}", _tail(path))

    if host.endswith("pluto.tv"):
        return Target(S["pluto"], f"https://pluto.tv{path}", _tail(path))

    if host.endswith("plex.tv"):
        return Target(S["plex"], raw, _tail(path))

    if host == "open.spotify.com":
        return Target(S["spotify"], raw, _tail(path))

    return None


def _tail(path):
    bits = [b for b in path.split("/") if b]
    return " / ".join(bits[:2]) if bits else "home"


def am_command(target, package):
    """Build the `am start` command line for a target."""
    if target.service.status == "launch":
        return f"monkey -p {package} -c android.intent.category.LEANBACK_LAUNCHER 1"
    parts = ["am start -a android.intent.action.VIEW"]
    if target.component:
        parts.append(f"-n {target.component}")
    else:
        parts.append(f"-p {package}")
    parts.append(f"-d {shell_quote(target.url)}")
    for k, v in target.extras.items():
        parts.append(f"-e {k} {shell_quote(v)}")
    return " ".join(parts)


def send(tv, raw, installed=None):
    """Open a URL on the TV. Returns (ok, message)."""
    t = detect(raw)
    if not t:
        return False, "That link isn't from a supported service."
    pkgs = t.service.packages
    if installed is not None:
        pkgs = [p for p in pkgs if p in installed]
        if not pkgs:
            return False, f"{t.service.name} isn't installed on the TV."
    pkg = pkgs[0]
    if not tv.status.ok:
        return False, "Not connected to the TV."
    if tv.status.state != "connected":
        tv.key("wakeup")
    rc, out = tv.shell(am_command(t, pkg), timeout=20)
    if rc != 0 or "Error" in out or "unable to resolve" in out.lower():
        # Fall back to opening the app with the link as data.
        rc, out2 = tv.shell(f"monkey -p {pkg} -c android.intent.category.LEANBACK_LAUNCHER 1")
        if rc == 0 and "aborted" not in out2.lower():
            return True, f"{t.service.name} didn't accept the link; opened the app instead."
        return False, f"{t.service.name}: {out.splitlines()[-1] if out else 'failed'}"
    msg = f"Sent to {t.service.name}: {t.label}"
    if t.service.status == "home":
        msg += " (this app usually only opens to its home screen)"
    elif t.service.status == "launch":
        msg = f"Opened {t.service.name} (it can't open specific titles from links)"
    return True, msg
