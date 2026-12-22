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
- **Terminal too**: `firetv-remote send <url>`, `firetv-remote key home`, `firetv-remote type "text"`.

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

Tested on a Fire TV running Fire OS 7. App versions change, so results may differ on yours.

| Service | Link formats | Result |
|---|---|---|
| Netflix | `netflix.com/title/<id>`, `/watch/<id>`, `/browse?jbv=<id>` | ✅ opens the title |
| YouTube | `youtube.com/watch?v=`, `youtu.be/`, `/shorts/` | (pending) |
| Prime Video | `primevideo.com/detail/<id>`, `amazon.com/gp/video/detail/<id>` | (pending) |
| Hulu | `hulu.com/series/…`, `/movie/…`, `/watch/…` | (pending) |
| Disney+ | `disneyplus.com/…` | (pending) |
| Max | `max.com/…`, `play.max.com/…` | (pending) |
| Paramount+ | `paramountplus.com/shows/…`, `/movies/…` | (pending) |
| Tubi, Pluto TV, Plex | site URLs | (pending) |
| Peacock | — | ❌ app accepts no links; it just opens the app |

## Troubleshooting

- **Red light, "Allow on TV"**: the TV is showing the authorization dialog (wake it
  if the screen is off). Accept it with *Always allow*.
- **"Can't reach …"**: the TV is off, in deep sleep, on another network, or its IP
  changed. Click **Find TV** to scan your network. Reserving the TV's IP in your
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
