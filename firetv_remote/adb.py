"""ADB connection to a Fire TV.

One long-lived `adb shell` process carries key presses and text, so a button
press is a line written to a pipe instead of a new process.

Remote keys are written as raw Linux input events straight into the TV's
virtual keyboard device (/dev/input/eventN named "amzkeyboard"), using the
shell's built-in `print`. That takes ~30 ms per key, versus ~1 s for
`input keyevent`, which starts a Java process on the TV for every call. If
that device isn't present or writable, keys fall back to `input keyevent`. A watchdog thread
keeps the connection alive, reconnects, and reports a status with a
human-readable explanation when something is wrong.
"""

import ipaddress
import os
import queue
import re
import shutil
import socket
import struct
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

# Linux input event codes (see amzkeyboard.kl on the TV) for raw injection
RAW_KEYS = {
    "up": 103, "down": 108, "left": 105, "right": 106, "ok": 353,
    "back": 158, "home": 172, "menu": 139,
    "playpause": 164, "rewind": 168, "fastforward": 208,
    "volup": 115, "voldown": 114, "mute": 113,
    "sleep": 142, "wakeup": 143, "power": 116,
    "del": 14, "enter": 28,
}
RAW_DEVICE_NAMES = ("amzkeyboard",)


def raw_key_bytes(codes, size=16):
    """Press+release events for each code. 16-byte events for 32-bit
    userspace (most Fire TVs), 24-byte for 64-bit."""
    fmt = "<IIHHi" if size == 16 else "<QQHHi"
    out = b""
    for c in codes:
        for value in (1, 0):
            out += struct.pack(fmt, 0, 0, 1, c, value) + struct.pack(fmt, 0, 0, 0, 0, 0)
    return out


def raw_key_command(device, codes, size=16):
    esc = "".join(f"\\x{b:02x}" for b in raw_key_bytes(codes, size))
    return f"print -n '{esc}' > {device}"


def parse_input_devices(getevent_p):
    """Map device name -> path from `getevent -p` output."""
    devs, path = {}, None
    for line in getevent_p.splitlines():
        m = re.match(r"add device \d+: (\S+)", line.strip())
        if m:
            path = m.group(1)
            continue
        m = re.match(r'name:\s+"(.*)"', line.strip())
        if m and path:
            devs[m.group(1)] = path
            path = None
    return devs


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
    def __init__(self, host, port=5555, adb_path="", on_status=None, mac="", on_mac=None):
        self.host, self.port = host, int(port)
        self.mac = mac            # learned from the laptop's ARP table, for Wake-on-LAN
        self.on_mac = on_mac or (lambda m: None)
        self._wake_pending = 0.0  # monotonic deadline: send WAKEUP once ADB is back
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
        self.raw_device = None   # e.g. /dev/input/event4, found on connect
        self.raw_size = 16
        self._raw_checked = False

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
        """Re-check the connection and screen state now."""
        self._last_wake_check = 0.0
        self._kick.set()

    def key(self, name_or_code):
        """Queue a remote key: a name from KEYS, or an Android key code."""
        if name_or_code not in KEYS:
            int(name_or_code)  # validate
        self._keys.put(("key", name_or_code))

    def text(self, text):
        if text:
            self._keys.put(("cmd", f"input text {text_arg(text)}"))

    def shell(self, cmd, timeout=15):
        """Run a one-off command that needs its output. Returns (rc, output)."""
        if not self.adb:
            return 127, "adb not found"
        return self._adb("-s", self.serial, "shell", cmd, timeout=timeout)

    def wake(self):
        self.key("wakeup")

    def power_on(self):
        """Wake the TV even from deep sleep, when its Wi-Fi is off and ADB can't
        reach it. Sends a Wake-on-LAN packet, then presses WAKEUP once ADB is
        back. Returns False if we don't know the TV's MAC address yet."""
        if self.status.ok:
            self.key("wakeup")
            return True
        if not self.mac:
            return False
        send_wol(self.mac, self.host)
        self._wake_pending = time.monotonic() + 45
        self._set(Status(CONNECTING, "Waking the TV…"))
        threading.Thread(target=self._wol_retry, daemon=True).start()
        self.reconnect()
        return True

    def _wol_retry(self):
        # Packets can be dropped by Wi-Fi power saving; resend for a little while.
        for _ in range(5):
            time.sleep(3)
            if self.status.ok or not self._wake_pending:
                return
            send_wol(self.mac, self.host)
            self.reconnect()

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
            f"Can't reach {self.host}. The TV may be in deep sleep (press Power "
            "to wake it), or its IP address changed (use “Find TV”).")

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
        """Send queued keys and commands in order. Keys that arrive together
        are merged into one write (raw events) or one `input keyevent a b c`
        call, so fast repeated presses don't pile up lag."""
        while not self._stop.is_set():
            try:
                item = self._keys.get(timeout=0.5)
            except queue.Empty:
                continue
            batch = [item]
            while True:
                try:
                    batch.append(self._keys.get_nowait())
                except queue.Empty:
                    break
            for line in self._lines_for(batch):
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

    def _lines_for(self, batch):
        lines, run = [], []

        def flush():
            if not run:
                return
            if self.raw_device and all(k in RAW_KEYS for k in run):
                lines.append(raw_key_command(self.raw_device,
                                             [RAW_KEYS[k] for k in run], self.raw_size))
            else:
                lines.append("input keyevent " + " ".join(str(KEYS.get(k, k)) for k in run))
            run.clear()

        for kind, val in batch:
            if kind == "key":
                if run and ((val in RAW_KEYS) != (run[-1] in RAW_KEYS)):
                    flush()
                run.append(val)
            else:
                flush()
                lines.append(val)
        flush()
        return lines

    def _detect_raw(self):
        """Find a writable virtual keyboard for fast raw key injection."""
        self._raw_checked = True
        self.raw_device = None
        rc, out = self.shell("getevent -p 2>/dev/null; echo; "
                             "od -An -tx1 -j4 -N1 /system/bin/sh", timeout=8)
        if rc != 0:
            return
        devs = parse_input_devices(out)
        for name in RAW_DEVICE_NAMES:
            path = devs.get(name)
            if path and self.shell(f"test -w {path}", timeout=5)[0] == 0:
                self.raw_device = path
                break
        self.raw_size = 24 if out.strip().endswith("02") else 16

    def _learn_mac(self):
        mac = arp_mac(self.host)
        if mac and mac != self.mac:
            self.mac = mac
            self.on_mac(mac)

    def _check_awake(self):
        rc, out = self.shell("dumpsys power | grep -m1 mWakefulness=", timeout=6)
        if rc != 0:
            return None
        return "Awake" in out

    def _watchdog(self):
        backoff = 1
        while not self._stop.is_set():
            fresh = not (self._shell and self._shell.poll() is None)
            ok = self._connect() and self._open_shell()
            if ok:
                backoff = 1
                if fresh or not self._raw_checked:
                    self._detect_raw()
                    self._learn_mac()
                if self._wake_pending:
                    if time.monotonic() < self._wake_pending:
                        self.key("wakeup")
                        self._last_wake_check = 0.0
                    self._wake_pending = 0.0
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


# ---- Wake-on-LAN -------------------------------------------------------------

MAC_RE = re.compile(r"^([0-9a-f]{2}[:-]){5}[0-9a-f]{2}$", re.I)


def arp_mac(ip, arp_file="/proc/net/arp"):
    """The MAC address the laptop has cached for `ip`, or ""."""
    try:
        lines = open(arp_file).read().splitlines()[1:]
    except OSError:
        return ""
    for line in lines:
        f = line.split()
        if len(f) >= 4 and f[0] == ip and f[3] != "00:00:00:00:00:00" and MAC_RE.match(f[3]):
            return f[3].lower()
    return ""


def wol_packet(mac):
    raw = bytes.fromhex(re.sub(r"[:-]", "", mac))
    if len(raw) != 6:
        raise ValueError(f"bad MAC address: {mac}")
    return b"\xff" * 6 + raw * 16


def send_wol(mac, ip=""):
    """Send a magic packet to the LAN broadcast, the /24 broadcast and the TV's
    last IP (some routers drop one or the other)."""
    pkt = wol_packet(mac)
    targets = ["255.255.255.255"]
    if ip:
        try:
            targets += [str(ipaddress.ip_network(f"{ip}/24", strict=False).broadcast_address), ip]
        except ValueError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for t in targets:
            for port in (9, 7):
                try:
                    s.sendto(pkt, (t, port))
                except OSError:
                    pass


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
