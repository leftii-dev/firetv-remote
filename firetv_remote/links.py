"""Turn a browser URL into an `am start` deep link for the matching TV app.

Each service records how well its deep links were found to work on a real
Fire TV (see the table in the README):
  verified   - opens the exact title
  home       - only opens the app's home screen
  untested   - expected to work from the app's declared link handlers
  launch     - links can't open titles; we just open the app

Two services need a lookup on the laptop first, because their TV apps don't
understand the IDs in website URLs:
  Prime Video - the app wants the internal "amzn1.dv.gti.…" title ID, which
                is read from the public primevideo.com page.
  Disney+     - the app only understands /browse/entity-… URLs; older
                /series/… and /movies/… links are redirected by the site.
"""

import re
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urljoin, urlparse, urlencode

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
    Service("youtube", "YouTube",
            ["org.smarttube.stable", "com.amazon.firetv.youtube", "com.google.android.youtube.tv"],
            "verified", "Plays the video, in SmartTube (no ads) when it's installed."),
    Service("prime", "Prime Video", ["com.amazon.firebat", "com.amazon.avod"], "verified",
            "Opens the title's page. The app looks up Amazon's internal title ID from the "
            "public Prime Video page first, which takes a second or two."),
    Service("hulu", "Hulu", ["com.hulu.plus"], "launch",
            "Hulu shows an error for links on this TV, so links just open the app. "
            "Hulu titles also play inside Disney+."),
    Service("disney", "Disney+", ["com.disney.disneyplus"], "verified",
            "Opens the title's page (after “Who's watching?” if the app wasn't running)."),
    Service("max", "Max", ["com.hbo.hbonow"]),
    Service("paramount", "Paramount+", ["com.cbs.ott"], "launch",
            "Paramount+ shows its profile picker for a link and then closes, so links "
            "just open the app."),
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
    resolve: str = ""   # lookup needed before sending: "prime" or "disney"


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
        gti = re.search(r"amzn1\.dv\.gti\.[0-9a-fA-F-]{36}", raw)
        if gti:
            return Target(S["prime"], f"https://watch.amazon.com/detail?gti={gti.group(0)}",
                          "title")
        m = re.search(r"/detail/(?:[^/]+/)?([A-Z0-9]{10,})", path) \
            or re.search(r"/gp/video/detail/([A-Z0-9]{10,})", path) \
            or re.search(r"/dp/([A-Z0-9]{10,})", path)
        vid = m.group(1) if m else (q.get("gti") or q.get("asin") or [""])[0]
        if vid:
            return Target(S["prime"], f"https://www.primevideo.com/detail/{vid}",
                          f"title {vid}", resolve="prime")
        return Target(S["prime"], "https://watch.amazon.com/landing", "home")

    if host.endswith("hulu.com"):
        return Target(S["hulu"], f"https://www.hulu.com{path}", _tail(path))

    if host.endswith("disneyplus.com"):
        m = re.search(r"/browse/(entity-[0-9a-f-]{36})", path)
        if m:
            return Target(S["disney"], f"https://www.disneyplus.com/browse/{m.group(1)}", "title")
        return Target(S["disney"], f"https://www.disneyplus.com{path}", _tail(path),
                      resolve="disney" if re.search(r"/(series|movies|video)/", path) else "")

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


_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
       "Chrome/130.0 Safari/537.36")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _fetch(url, follow=True, limit=4_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept-Language": "en-US"})
    opener = urllib.request.build_opener() if follow else urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=10) as r:
            return r.geturl(), r.read(limit).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:  # a 3xx when not following
        return urljoin(url, e.headers.get("Location") or url), ""


def prime_title_id(page_html):
    """Pick the main title's amzn1.dv.gti ID from a Prime Video page."""
    m = re.search(r'"pageTitleId":"(amzn1\.dv\.gti\.[0-9a-f-]{36})"', page_html)
    if m:
        return m.group(1)
    ids = Counter(re.findall(r"amzn1\.dv\.gti\.[0-9a-f-]{36}", page_html))
    return ids.most_common(1)[0][0] if ids else None


def resolve(target):
    """Do any network lookup a target needs. Returns (target, error)."""
    try:
        if target.resolve == "prime":
            _, page = _fetch(target.url)
            gti = prime_title_id(page)
            if not gti:
                return target, "Couldn't find that title on Prime Video."
            target.url = f"https://watch.amazon.com/detail?gti={gti}"
        elif target.resolve == "disney":
            final, _ = _fetch(target.url, follow=False)
            m = re.search(r"/browse/(entity-[0-9a-f-]{36})", final)
            if not m:
                return target, "Couldn't find that title on Disney+."
            target.url = f"https://www.disneyplus.com/browse/{m.group(1)}"
    except OSError as e:
        return target, f"Lookup failed ({e})."
    target.resolve = ""
    return target, None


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
    if installed is None and len(pkgs) > 1:
        rc, out = tv.shell("pm list packages", timeout=15)
        if rc == 0:
            installed = {l.split(":", 1)[1].strip() for l in out.splitlines() if ":" in l}
    if installed is not None:
        pkgs = [p for p in pkgs if p in installed]
        if not pkgs:
            return False, f"{t.service.name} isn't installed on the TV."
    pkg = pkgs[0]
    if not tv.status.ok:
        return False, "Not connected to the TV."
    if t.resolve and t.service.status != "launch":
        t, err = resolve(t)
        if err:
            return False, f"{t.service.name}: {err}"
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
    if pkg == "org.smarttube.stable":
        msg = f"Sent to SmartTube: {t.label}"
    if t.service.status == "home":
        msg += " (this app usually only opens to its home screen)"
    elif t.service.status == "launch":
        msg = f"Opened {t.service.name} (it can't open specific titles from links)"
    return True, msg
