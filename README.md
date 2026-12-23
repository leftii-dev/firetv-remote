# Fire TV Remote

A small Linux desktop app (GTK4 + Python) that controls an Amazon Fire TV over
ADB on your home Wi-Fi:

- **Remote**: d-pad, OK, Back, Home, Menu, play/pause, rewind, fast-forward,
  volume, mute and power, with keyboard shortcuts and a box that types into
  whatever field is focused on the TV.
- **Apps**: every launchable app on the TV, streaming apps first, one click to open.
- **Send to TV**: paste a Netflix / YouTube / Prime Video / … link, or click a
  bookmarklet in your browser, and the TV opens that title.
- **Connection handling**: one persistent ADB shell (no new process per key
  press), auto-reconnect, a status light, and plain-language messages when the
  TV is asleep, unreachable, refusing ADB or waiting for you to allow this computer.
- **Wakes from deep sleep**: after a long sleep the TV turns its Wi-Fi off and ADB
  can't reach it. Power then sends a Wake-on-LAN packet (the TV's MAC address is
  learned automatically the first time you connect) and turns the screen on.
- **Ad-free YouTube**: optional SmartTube install with a self-updater.
- **Terminal too**: `firetv-remote send <url>`, `firetv-remote key home`, `firetv-remote type "text"`, `firetv-remote wake`.

## Requirements

- Linux with GTK 4 and libadwaita 1.x Python bindings (preinstalled on Pop!_OS
  22.04+, Ubuntu 22.04+ desktop, Fedora Workstation). Otherwise install
  `python3-gi gir1.2-gtk-4.0 gir1.2-adw-1` (Debian/Ubuntu) or
  `python3-gobject gtk4 libadwaita` (Fedora).
- `adb` (Android platform-tools). Either from your package manager:

  ```
  sudo apt install adb
  ```

  or without sudo: download *SDK Platform-Tools for Linux* from
  developer.android.com, unzip it to `~/platform-tools` (the app looks there and
  in `~/Android/Sdk/platform-tools` automatically).

No Python packages beyond the standard library are needed.

## Setup

1. **On the Fire TV**: Settings → My Fire TV → About → click the device name
   7 times to unlock Developer options, then Settings → My Fire TV →
   Developer options → **ADB debugging: ON**.
2. Find the TV's IP: Settings → My Fire TV → About → Network.
3. Get the app and add it to your app menu:

   ```
   git clone https://github.com/leftii-dev/firetv-remote.git ~/firetv-remote
   ```

   ```
   ~/firetv-remote/install.sh
   ```

4. Open **Fire TV Remote** from the app menu. Click the status button
   (top-left), enter the TV's IP (or click **Find TV**), and press Connect.
5. The TV shows **"Allow USB debugging?"**. Tick *Always allow from this
   computer* and press OK. The status light turns green.

Settings live in `~/.config/firetv-remote/config.json` (TV address, the
bookmarklet token and recent links). Nothing is stored in the repo.

## Keyboard (Remote tab)

| Key | Action | Key | Action |
|---|---|---|---|
| ← ↑ → ↓ | d-pad | Space | play / pause |
| Enter | OK | , / . | rewind / fast-forward |
| Backspace, Esc | Back | + / − | volume up / down |
| H | Home | 0 | mute |
| M | Menu | Alt+1/2/3 | switch tabs |

Volume and mute go through HDMI-CEC, so they only work if your TV or soundbar
accepts volume commands from the Fire TV.

## Send to TV

Paste a link into the **Send to TV** tab; the app says which service it
detected before you send. To send the page you're on, use the bookmarklet:
click **Setup page** in the app and drag the button to your bookmarks bar
(or **Copy** it and create a bookmark with it as the URL). The bookmarklet opens a tiny
pop-up on `127.0.0.1` that hands the link to the running app.

From a terminal:

```
firetv-remote send "https://www.netflix.com/title/80057281"
```

### Which deep links work

Tested on a Fire TV running Fire OS 7 (Android 9) in December 2026. Streaming
apps update often, so results may differ on yours.

| Service | Link formats | Result |
|---|---|---|
| Netflix | `netflix.com/title/<id>`, `/watch/<id>`, `/browse?jbv=<id>` | ✅ opens the title |
| YouTube | `youtube.com/watch?v=`, `youtu.be/`, `/shorts/`, `/live/` | ✅ plays the video (start times `&t=` are ignored by the TV app) |
| Prime Video | `primevideo.com/detail/<id>`, `amazon.com/gp/video/detail/<id>` | ✅ opens the title page¹ |
| Disney+ | `disneyplus.com/browse/entity-<id>`, older `/series/…` and `/movies/…` links | ✅ opens the title page² |
| Paramount+ | `paramountplus.com/shows/…` | ❌ shows the profile picker, then closes, so the app just opens Paramount+ |
| Hulu | `hulu.com/series/…`, `/watch/…` | ❌ the Hulu app shows an error, so the app just opens Hulu |
| Peacock | `peacocktv.com/…` | ❌ the app accepts no links, so the app just opens Peacock |
| Max, Tubi, Pluto TV, Plex, Spotify | site URLs | ❔ not tested yet (sent as the app's own web links) |

¹ The Prime Video TV app ignores the ID in website URLs. It needs Amazon's
internal `amzn1.dv.gti.…` ID, so the app fetches the public title page and
reads that ID from it, which takes about a second. Titles your profile can't
play (for example, mature titles on a kids profile) still open, but show "unavailable".

² The Disney+ TV app only understands `/browse/entity-…` links. Older
`/series/…` and `/movies/…` links are resolved through disneyplus.com's own
redirect. If Disney+ wasn't running, it asks "Who's watching?" first and then
opens the title.

The **Send to TV** tab shows each service's status next to its name.

## How the remote stays fast

`adb shell input keyevent` starts a Java process on the TV for every key,
which takes about 1 second on Fire TV hardware. Instead, the app keeps one
`adb shell` open and writes raw Linux input events into the TV's virtual
keyboard device (`amzkeyboard`) with the shell's built-in `print`. That takes
about 30 ms per key. Keys pressed while one is in flight are batched. If that
device isn't available on your model, the app falls back to `input keyevent`
automatically.

## Ad-free YouTube (SmartTube, optional)

[SmartTube](https://github.com/yuliskov/SmartTube) is an open-source YouTube
app for Android TV that blocks ads and can skip sponsor segments
(SponsorBlock). Using it is against YouTube's terms of service, so that choice
is yours. Install it on the TV:

```
firetv-remote smarttube update
```

Google changes YouTube often, and SmartTube usually ships a fix within days.
To keep it current, turn on the auto-updater: a systemd **user** timer (no
sudo) that checks GitHub at 4 AM and 4 PM, catching up when the laptop wakes:

```
firetv-remote smarttube auto-update-on
```

```
firetv-remote smarttube status
```

The updater:
- downloads only stable releases from the official GitHub repo and checks each
  file against the SHA-256 checksum GitHub publishes for it;
- relies on Android refusing an update signed by a different key, so a
  tampered APK can't replace the real app;
- never updates while SmartTube is on screen, and retries at the next check instead;
- installs by copying the APK to the TV and running `pm install`, because a
  streamed `adb install` can hang on Fire OS. An update takes about 3 minutes.

Once SmartTube is installed, YouTube links sent from the laptop open in it.
SmartTube doesn't use YouTube Kids' filtering, so check its settings if
young kids use it unsupervised.

## Troubleshooting

- **Red light, "Allow on TV"**: the TV is showing the authorization dialog (wake it
  if the screen is off). Accept it with *Always allow*.
- **"Can't reach …"**: the TV is in deep sleep, on another network, or its IP
  changed. Press **Power** first (Wake-on-LAN); if that doesn't help, click
  **Find TV** to scan your network. Reserving the TV's IP in your
  router (a DHCP reservation) stops it from changing.
- **"refused ADB"**: ADB debugging is off, or the TV is still booting.
- **Yellow light, "TV asleep"**: connected but the screen is off. Power or any key wakes it.
- `input text` can't type emoji or other non-ASCII characters (Android limitation).

## Security

The bookmarklet server listens only on `127.0.0.1`, rejects requests whose
`Host` header isn't localhost (DNS-rebinding guard), and requires a random
per-install token, so other web pages can't drive your TV. Anyone with ADB
access to your TV can control it fully: only enable ADB debugging on a network
you trust.

## Development

```
python3 -m unittest discover -s tests -t .
```

Layout: `firetv_remote/adb.py` (connection, persistent shell, key batching,
watchdog), `apps.py`, `links.py` (URL detection and intents), `server.py`
(bookmarklet endpoint), `app.py` (GTK UI), `cli.py`.

## License

MIT
