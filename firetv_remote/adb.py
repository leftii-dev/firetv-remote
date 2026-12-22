"""ADB connection to a Fire TV.

One long-lived `adb shell` process carries key presses and text, so a button
press is a line written to a pipe instead of a new process. A watchdog thread
keeps the connection alive, reconnects, and reports a status with a
human-readable explanation when something is wrong.
"""

import ipaddress
import os
import queue
import shutil
import socket
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

# Android key codes
KEYS = {
    "up": 19, "down": 20, "left": 21, "right": 22, "ok": 23,
    "back": 4, "home": 3, "menu": 82,
    "playpause": 85, "rewind": 89, "fastforward": 90,
    "volup": 24, "voldown": 25, "mute": 164,
    "sleep": 223, "wakeup": 224, "power": 26,
    "del": 67, "enter": 66,
}

# Status values
DISCONNECTED = "disconnected"
CONNECTING = "connecting"
CONNECTED = "connected"
ASLEEP = "asleep"
UNAUTHORIZED = "unauthorized"
UNREACHABLE = "unreachable"
REFUSED = "refused"
NO_ADB = "no-adb"
NO_HOST = "no-host"

_MARK = "__ftv_done__"


@dataclass
class Status:
    state: str
    message: str = ""

    @property
    def ok(self):
        return self.state in (CONNECTED, ASLEEP)


def find_adb(explicit=""):
    for cand in (explicit, shutil.which("adb"),
                 os.path.expanduser("~/Android/Sdk/platform-tools/adb"),
                 os.path.expanduser("~/platform-tools/adb")):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def shell_quote(s):
    return "'" + s.replace("'", "'\\''") + "'"


def text_arg(text):
    """Escape text for `input text`: spaces must be %s, then shell-quote."""
    return shell_quote(text.replace("%", "\\%").replace(" ", "%s"))


class FireTV:
    def __init__(self, host, port=5555, adb_path="", on_status=None):
        self.host, self.port = host, int(port)
        self.adb = find_adb(adb_path)
        self.on_status = on_status or (lambda s: None)
        self.status = Status(DISCONNECTED)
        self._shell = None
        self._shell_lock = threading.Lock()
        self._marks = queue.Queue()
        self._keys = queue.Queue()
        self._kick = threading.Event()
        self._stop = threading.Event()
        self._last_wake_check = 0.0

    # ---- public API -------------------------------------------------------

    @property
    def serial(self):
        return f"{self.host}:{self.port}"

    def start(self):
        threading.Thread(target=self._watchdog, daemon=True, name="adb-watchdog").start()
        threading.Thread(target=self._key_worker, daemon=True, name="adb-keys").start()

    def stop(self):
        self._stop.set()
        self._kick.set()
        self._close_shell()

    def set_target(self, host, port=5555):
        if (host, int(port)) != (self.host, self.port):
            self._close_shell()
            if self.host:
                self._adb("disconnect", self.serial, timeout=5)
            self.host, self.port = host, int(port)
            self._set(Status(CONNECTING, f"Connecting to {self.serial}…"))
        self.reconnect()

    def reconnect(self):
        self._kick.set()

    def key(self, name_or_code):
        code = KEYS.get(name_or_code, name_or_code)
        self._keys.put(f"input keyevent {int(code)}")

    def text(self, text):
        if text:
            self._keys.put(f"input text {text_arg(text)}")

    def shell(self, cmd, timeout=15):
        """Run a one-off command that needs its output. Returns (rc, output)."""
        if not self.adb:
            return 127, "adb not found"
        return self._adb("-s", self.serial, "shell", cmd, timeout=timeout)

    def wake(self):
        self._keys.put(f"input keyevent {KEYS['wakeup']}")

    # ---- internals --------------------------------------------------------

    def _set(self, status):
        if status != self.status:
            self.status = status
            self.on_status(status)

    def _adb(self, *args, timeout=10):
        try:
            p = subprocess.run([self.adb, *args], capture_output=True, text=True,
                               timeout=timeout)
            return p.returncode, (p.stdout + p.stderr).strip()
        except subprocess.TimeoutExpired:
            return 124, "timed out"
        except OSError as e:
            return 126, str(e)

    def _device_state(self):
        rc, out = self._adb("devices", timeout=5)
        for line in out.splitlines():
            parts = line.split()
            if parts and parts[0] == self.serial:
                return parts[1] if len(parts) > 1 else "unknown"
        return None

    def _diagnose_connect(self, out):
        o = out.lower()
        if "refused" in o:
            return Status(REFUSED,
                f"{self.host} answered but refused ADB on port {self.port}. "
                "ADB debugging may be off (Settings → My Fire TV → Developer options), "
                "or the TV just restarted and isn't ready yet.")
        if "authenticate" in o or "unauthorized" in o:
            return self._unauthorized()
        return Status(UNREACHABLE,
            f"Can't reach {self.host}. The TV may be off or in deep sleep, or its "
            "IP address changed (use “Find TV” to scan your network).")

    def _unauthorized(self):
        return Status(UNAUTHORIZED,
            "The TV is asking whether to allow this computer. On the TV, tick "
            "“Always allow from this computer” and press OK. If no dialog shows, "
            "wake the TV and press Reconnect.")

    def _connect(self):
        if not self.adb:
            self._set(Status(NO_ADB, "adb isn't installed. See the README for setup."))
            return False
        if not self.host:
            self._set(Status(NO_HOST, "Enter your TV's IP address to get started."))
            return False
        state = self._device_state()
        if state == "device":
            return True
        if state in ("offline", "unknown"):
            self._adb("disconnect", self.serial, timeout=5)
        elif state == "unauthorized":
            # Waiting on the TV's "Allow USB debugging?" dialog; once accepted
            # adb flips the state to "device" by itself. Reconnecting here
            # would pop the dialog again and again, so just wait.
            self._set(self._unauthorized())
            return False
        self._set(Status(CONNECTING, f"Connecting to {self.serial}…"))
        rc, out = self._adb("connect", self.serial, timeout=8)
        if "connected to" in out and "cannot" not in out:
            for _ in range(10):  # wait for the handshake to settle
                state = self._device_state()
                if state != "offline" and state is not None:
                    break
                time.sleep(0.3)
            if state == "device":
                return True
            if state == "unauthorized":
                self._set(self._unauthorized())
                return False
        self._set(self._diagnose_connect(out))
        return False

    def _open_shell(self):
        with self._shell_lock:
            if self._shell and self._shell.poll() is None:
                return True
            try:
                self._shell = subprocess.Popen(
                    [self.adb, "-s", self.serial, "shell"],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True, bufsize=1)
            except OSError:
                self._shell = None
                return False
            threading.Thread(target=self._reader, args=(self._shell,),
                             daemon=True, name="adb-reader").start()
            return True

    def _reader(self, proc):
        for line in proc.stdout:
            if _MARK in line:
                self._marks.put(True)
        self._marks.put(False)  # shell ended
        self._kick.set()

    def _close_shell(self):
        with self._shell_lock:
            if self._shell:
                try:
                    self._shell.kill()
                except OSError:
                    pass
                self._shell = None

    def _write(self, line):
        with self._shell_lock:
            p = self._shell
            if not p or p.poll() is not None:
                return False
            try:
                p.stdin.write(line + f"; echo {_MARK}\n")
                p.stdin.flush()
                return True
            except (BrokenPipeError, OSError):
                return False

    def _key_worker(self):
        """Send queued commands. Consecutive key events are merged into one
        `input keyevent a b c` call, because each `input` call costs ~0.3 s
        on the TV; this keeps rapid presses from piling up lag."""
        while not self._stop.is_set():
            try:
                cmd = self._keys.get(timeout=0.5)
            except queue.Empty:
                continue
            batch = [cmd]
            while True:
                try:
                    batch.append(self._keys.get_nowait())
                except queue.Empty:
                    break
            lines, codes = [], []
            for c in batch:
                if c.startswith("input keyevent "):
                    codes.append(c.split()[-1])
                else:
                    if codes:
                        lines.append("input keyevent " + " ".join(codes)); codes = []
                    lines.append(c)
            if codes:
                lines.append("input keyevent " + " ".join(codes))
            for line in lines:
                if not self.status.ok:
                    break  # drop presses while disconnected
                while not self._marks.empty():
                    self._marks.get_nowait()
                if not self._write(line):
                    self._kick.set()
                    break
                try:
                    if not self._marks.get(timeout=5):
                        break
                except queue.Empty:
                    pass

    def _check_awake(self):
        rc, out = self.shell("dumpsys power | grep -m1 mWakefulness=", timeout=6)
        if rc != 0:
            return None
        return "Awake" in out

    def _watchdog(self):
        backoff = 1
        while not self._stop.is_set():
            ok = self._connect() and self._open_shell()
            if ok:
                backoff = 1
                now = time.monotonic()
                if now - self._last_wake_check > 10 or not self.status.ok:
                    self._last_wake_check = now
                    awake = self._check_awake()
                    if awake is False:
                        self._set(Status(ASLEEP, "Connected. The TV screen is asleep; "
                                         "press Power or any key to wake it."))
                    elif awake is True:
                        self._set(Status(CONNECTED, f"Connected to {self.serial}"))
                    else:
                        self._close_shell()
                        continue
                wait = 3
            else:
                self._close_shell()
                wait = backoff
                backoff = min(backoff * 2, 20)
            self._kick.wait(wait)
            self._kick.clear()


# ---- network scan for "IP changed" ------------------------------------------

def local_subnets():
    nets = set()
    try:
        out = subprocess.run(["ip", "-4", "-o", "addr", "show", "scope", "global"],
                             capture_output=True, text=True, timeout=3).stdout
        for line in out.splitlines():
            ifname, cidr = line.split()[1], line.split()[3]
            if ifname.startswith(("docker", "br-", "veth", "virbr", "lxc", "tun", "wg", "tailscale")):
                continue  # skip container/VPN networks
            net = ipaddress.ip_interface(cidr).network
            if net.prefixlen < 24:  # don't sweep huge networks
                net = ipaddress.ip_interface(cidr.split("/")[0] + "/24").network
            if net.is_private:
                nets.add(net)
    except (OSError, IndexError, ValueError, subprocess.SubprocessError):
        pass
    return sorted(nets)


def scan_for_adb(port=5555, timeout=0.4):
    """Return LAN hosts with the ADB port open."""
    def probe(ip):
        try:
            with socket.create_connection((str(ip), port), timeout=timeout):
                return str(ip)
        except OSError:
            return None
    hosts = [ip for net in local_subnets() for ip in net.hosts()]
    with ThreadPoolExecutor(max_workers=64) as ex:
        return [h for h in ex.map(probe, hosts) if h]
