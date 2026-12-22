"""Installed-app listing with friendly names and streaming apps first."""

import re
from dataclasses import dataclass

# Streaming apps, in the order they should appear at the top of the list.
STREAMING = [
    ("com.netflix.ninja", "Netflix"),
    ("org.smarttube.stable", "SmartTube (YouTube, no ads)"),
    ("com.amazon.firetv.youtube", "YouTube"),
    ("com.amazon.firebat", "Prime Video"),
    ("com.amazon.avod", "Prime Video"),
    ("com.hulu.plus", "Hulu"),
    ("com.disney.disneyplus", "Disney+"),
    ("com.hbo.hbonow", "Max"),
    ("com.peacock.peacockfiretv", "Peacock"),
    ("com.cbs.ott", "Paramount+"),
    ("com.apple.atve.amazon.appletv", "Apple TV"),
    ("com.amazon.firetv.youtube.tv", "YouTube TV"),
    ("com.sling", "Sling TV"),
    ("com.fubo.firetv.screen", "Fubo"),
    ("com.philo.philo", "Philo"),
    ("com.crunchyroll.crunchyroid", "Crunchyroll"),
    ("com.starz.amazon.starzplay", "Starz"),
    ("com.showtime.standalone", "Showtime"),
    ("com.espn.gtv", "ESPN"),
    ("com.tubitv.ott", "Tubi"),
    ("tv.pluto.android", "Pluto TV"),
    ("com.roku.web.trc", "The Roku Channel"),
    ("com.amazon.imdb.tv.android.app", "Freevee"),
    ("com.plexapp.android", "Plex"),
    ("org.jellyfin.androidtv", "Jellyfin"),
    ("org.xbmc.kodi", "Kodi"),
    ("tv.twitch.android.app", "Twitch"),
    ("com.future.moviesByFawesomeAndroidTV", "Movies by Fawesome"),
    ("com.future.HappyKids", "HappyKids"),
    ("org.pbskids.video", "PBS KIDS Video"),
    ("com.spotify.tv.android", "Spotify"),
    ("com.amazon.bueller.music", "Amazon Music"),
]
STREAMING_RANK = {pkg: i for i, (pkg, _) in enumerate(STREAMING)}

NAMES = dict(STREAMING) | {
    "com.amazon.cloud9": "Silk Browser",
    "com.apple.airplay.amazon.airplay": "AirPlay",
    "com.volleygames.phoenix": "Volley Games",
    "com.amazon.tv.settings.v2": "Settings",
    "com.amazon.tv.launcher": "Home",
    "com.amazon.venezia": "Appstore",
    "com.amazon.avls.experience": "Live TV",
    "com.amazon.ssm": "Amazon Photos",
    "com.amazon.bueller.photos": "Amazon Photos",
    "com.amazon.tv.notificationcenter": "Notifications",
}

_NOISE = {"com", "org", "tv", "net", "android", "amazon", "firetv", "fire", "ott",
          "app", "apps", "androidtv", "atv", "leanback", "plus", "free", "www", "mobile"}


def friendly_name(pkg):
    if pkg in NAMES:
        return NAMES[pkg]
    parts = [p for p in pkg.split(".") if p.lower() not in _NOISE] or pkg.split(".")[-1:]
    word = max(parts, key=len)
    word = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", word).replace("_", " ")
    return word[:1].upper() + word[1:]


@dataclass
class App:
    package: str
    component: str
    name: str

    @property
    def streaming(self):
        return self.package in STREAMING_RANK


def parse_activities(output):
    """Parse `cmd package query-activities --brief` output into components."""
    comps = []
    for line in output.splitlines():
        line = line.strip()
        if "/" in line and " " not in line and not line.startswith(("priority", "Activity")):
            comps.append(line)
    return comps


def list_apps(tv):
    """Launchable apps on the TV, streaming ones first."""
    rc, out = tv.shell("cmd package query-activities --brief "
                       "-a android.intent.action.MAIN "
                       "-c android.intent.category.LEANBACK_LAUNCHER", timeout=20)
    if rc != 0:
        raise RuntimeError(out or "couldn't list apps")
    seen, apps = set(), []
    for comp in parse_activities(out):
        pkg = comp.split("/")[0]
        if pkg in seen:
            continue
        seen.add(pkg)
        apps.append(App(pkg, comp, friendly_name(pkg)))
    apps.sort(key=lambda a: (STREAMING_RANK.get(a.package, 10_000), a.name.lower()))
    return apps


def launch(tv, app):
    return tv.shell(f"am start -n {app.component}", timeout=15)
