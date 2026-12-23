"""Per-user settings, stored outside the repo in ~/.config/firetv-remote/config.json."""

import json
import os
import secrets
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "firetv-remote"
CONFIG_FILE = CONFIG_DIR / "config.json"

DEFAULTS = {
    "host": "",          # TV IP address, set on first run
    "port": 5555,        # ADB port on the TV
    "server_port": 8765, # localhost port for the bookmarklet / CLI
    "token": "",         # random secret so other web pages can't drive your TV
    "adb_path": "",      # optional explicit path to adb
    "mac": "",           # TV's MAC address, learned automatically, for Wake-on-LAN
    "history": [],       # recently sent links
}


def load():
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(CONFIG_FILE.read_text()))
    except (OSError, ValueError):
        pass
    if not cfg["token"]:
        cfg["token"] = secrets.token_urlsafe(16)
        save(cfg)
    return cfg


def save(cfg):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2))
    os.chmod(tmp, 0o600)
    tmp.replace(CONFIG_FILE)
