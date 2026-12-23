"""GTK4 / libadwaita window: remote, app launcher, send-to-TV."""

import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import adb, apps, config, links  # noqa: E402
from .server import Server, bookmarklet  # noqa: E402

APP_ID = "io.github.firetv_remote"

CSS = b"""
.dot { font-size: 18px; }
.dot-green { color: #33d17a; }
.dot-yellow { color: #f6d32d; }
.dot-red { color: #e01b24; }
.dot-grey { color: #888; }
.remote-btn { min-width: 64px; min-height: 52px; border-radius: 14px; }
.dpad-ok { min-width: 76px; min-height: 76px; border-radius: 38px; font-weight: bold; }
.flash { background: alpha(@accent_bg_color, 0.55); }
.hint { opacity: 0.6; font-size: smaller; }
.badge { border-radius: 6px; padding: 1px 7px; font-size: smaller; }
.badge-verified { background: alpha(#33d17a, 0.25); }
.badge-untested { background: alpha(#f6d32d, 0.25); }
.badge-home, .badge-launch { background: alpha(#e01b24, 0.22); }
"""

DOT = {
    adb.CONNECTED: "dot-green", adb.ASLEEP: "dot-yellow", adb.CONNECTING: "dot-yellow",
    adb.UNAUTHORIZED: "dot-red", adb.UNREACHABLE: "dot-red", adb.REFUSED: "dot-red",
    adb.NO_ADB: "dot-red", adb.NO_HOST: "dot-grey", adb.DISCONNECTED: "dot-grey",
}
STATUS_WORD = {
    adb.CONNECTED: "Connected", adb.ASLEEP: "TV asleep", adb.CONNECTING: "Connecting…",
    adb.UNAUTHORIZED: "Allow on TV", adb.UNREACHABLE: "Unreachable", adb.REFUSED: "Refused",
    adb.NO_ADB: "adb missing", adb.NO_HOST: "Set up", adb.DISCONNECTED: "Disconnected",
}
BADGE = {"verified": "opens title", "untested": "not yet tested",
         "home": "opens app home", "launch": "app only"}

# keyboard → remote key (Remote tab only)
KEYMAP = {
    "Up": "up", "Down": "down", "Left": "left", "Right": "right",
    "Return": "ok", "KP_Enter": "ok", "BackSpace": "back", "Escape": "back",
    "h": "home", "H": "home", "m": "menu", "M": "menu", "space": "playpause",
    "comma": "rewind", "less": "rewind", "period": "fastforward", "greater": "fastforward",
    "plus": "volup", "equal": "volup", "KP_Add": "volup",
    "minus": "voldown", "underscore": "voldown", "KP_Subtract": "voldown",
    "0": "mute", "KP_0": "mute",
}


def bg(fn, done=None):
    """Run fn in a thread; deliver its result to done() on the GTK thread."""
    def work():
        try:
            res, err = fn(), None
        except Exception as e:  # noqa: BLE001 - surface any failure in the UI
            res, err = None, e
        if done:
            GLib.idle_add(lambda: (done(res, err), False)[1])
    threading.Thread(target=work, daemon=True).start()


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Fire TV Remote")
        self.set_default_size(460, 720)
        self.cfg = config.load()
        self.installed = None
        self.buttons = {}

        self.tv = adb.FireTV(self.cfg["host"], self.cfg["port"], self.cfg["adb_path"],
                             on_status=lambda s: GLib.idle_add(self._on_status, s),
                             mac=self.cfg.get("mac", ""),
                             on_mac=lambda m: GLib.idle_add(self._save_mac, m))

        self.toasts = Adw.ToastOverlay()
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.toasts.set_child(root)
        self.set_content(self.toasts)

        # header
        header = Adw.HeaderBar()
        self.stack = Adw.ViewStack()
        title = Adw.ViewSwitcherTitle(stack=self.stack, title="Fire TV Remote")
        header.set_title_widget(title)
        root.append(header)

        self.status_btn = Gtk.MenuButton()
        sb = Gtk.Box(spacing=6)
        self.dot = Gtk.Label(label="●", css_classes=["dot", "dot-grey"])
        self.status_lbl = Gtk.Label(label="Starting…")
        sb.append(self.dot); sb.append(self.status_lbl)
        self.status_btn.set_child(sb)
        self.status_btn.set_tooltip_text("Connection settings")
        self.status_btn.set_popover(self._build_conn_popover())
        header.pack_start(self.status_btn)

        # problem banner
        self.info = Gtk.InfoBar(revealed=False, message_type=Gtk.MessageType.WARNING)
        self.info_lbl = Gtk.Label(wrap=True, xalign=0, hexpand=True)
        self.info.add_child(self.info_lbl)
        self.info_btn = self.info.add_button("Reconnect", 1)
        self.info.add_button("Find TV", 2)
        self.info.connect("response", self._on_info_response)
        root.append(self.info)

        self.stack.set_vexpand(True)
        root.append(self.stack)
        p = self.stack.add_titled(self._build_remote(), "remote", "Remote")
        p.set_icon_name("input-gaming-symbolic")
        p = self.stack.add_titled(self._build_apps(), "apps", "Apps")
        p.set_icon_name("view-grid-symbolic")
        p = self.stack.add_titled(self._build_send(), "send", "Send to TV")
        p.set_icon_name("send-to-symbolic")

        bar = Adw.ViewSwitcherBar(stack=self.stack)
        title.bind_property("title-visible", bar, "reveal", 0)
        root.append(bar)

        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

        self.server = Server(self.cfg["server_port"], self.cfg["token"], self._on_http_send)
        try:
            self.server.start()
        except OSError as e:
            self.server = None
            self.toast(f"Bookmarklet server off: port {self.cfg['server_port']} busy ({e})")

        self.tv.start()
        self.connect("close-request", self._on_close)

    # ---- helpers --------------------------------------------------------

    def toast(self, msg):
        t = Adw.Toast(title=GLib.markup_escape_text(msg))
        t.set_timeout(3)
        self.toasts.add_toast(t)

    def _btn(self, name, icon=None, label=None, tip="", classes=("remote-btn",)):
        b = Gtk.Button(css_classes=list(classes), tooltip_text=tip)
        if icon:
            b.set_icon_name(icon)
        else:
            b.set_label(label)
        b.connect("clicked", lambda *_: self.press(name))
        self.buttons[name] = b
        return b

    def _save_mac(self, mac):
        self.cfg["mac"] = mac
        config.save(self.cfg)
        return False

    def press(self, name):
        if name in ("power", "wakeup") and self.tv.status.state in (
                adb.UNREACHABLE, adb.DISCONNECTED, adb.CONNECTING):
            if self.tv.power_on():
                self.toast("Waking the TV…")
            else:
                self.toast(self.tv.status.message or "Not connected to the TV")
            return
        if not self.tv.status.ok:
            self.toast(self.tv.status.message or "Not connected to the TV")
            return
        if name == "power":
            name = "wakeup" if self.tv.status.state == adb.ASLEEP else "sleep"
            GLib.timeout_add(1500, lambda: (self.tv.reconnect(), False)[1])
        elif self.tv.status.state == adb.ASLEEP:
            self.tv.key("wakeup")
            GLib.timeout_add(1500, lambda: (self.tv.reconnect(), False)[1])
        self.tv.key(name)

    def _flash(self, name):
        b = self.buttons.get(name)
        if b:
            b.add_css_class("flash")
            GLib.timeout_add(140, lambda: (b.remove_css_class("flash"), False)[1])

    # ---- connection -----------------------------------------------------

    def _build_conn_popover(self):
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                      margin_top=10, margin_bottom=10, margin_start=10, margin_end=10)
        box.set_size_request(300, -1)
        self.pop_msg = Gtk.Label(wrap=True, xalign=0, max_width_chars=40)
        box.append(self.pop_msg)
        row = Gtk.Box(spacing=6)
        self.host_entry = Gtk.Entry(text=self.cfg["host"], placeholder_text="TV IP, e.g. 192.168.1.50",
                                    hexpand=True)
        self.port_entry = Gtk.Entry(text=str(self.cfg["port"]), width_chars=5, max_width_chars=5)
        self.host_entry.connect("activate", self._apply_host)
        row.append(self.host_entry); row.append(self.port_entry)
        box.append(row)
        btns = Gtk.Box(spacing=6, homogeneous=True)
        c = Gtk.Button(label="Connect", css_classes=["suggested-action"])
        c.connect("clicked", self._apply_host)
        f = Gtk.Button(label="Find TV")
        f.connect("clicked", lambda *_: self.find_tv())
        btns.append(c); btns.append(f)
        box.append(btns)
        self.scan_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.append(self.scan_box)
        pop.set_child(box)
        return pop

    def _apply_host(self, *_):
        host = self.host_entry.get_text().strip()
        try:
            port = int(self.port_entry.get_text().strip() or 5555)
        except ValueError:
            port = 5555
        self.cfg["host"], self.cfg["port"] = host, port
        config.save(self.cfg)
        self.installed = None
        bg(lambda: self.tv.set_target(host, port))

    def find_tv(self):
        self.status_btn.popup()
        child = self.scan_box.get_first_child()
        while child:
            nxt = child.get_next_sibling(); self.scan_box.remove(child); child = nxt
        spin = Gtk.Label(label="Scanning your network for devices with ADB on…")
        self.scan_box.append(spin)

        def done(hosts, err):
            self.scan_box.remove(spin)
            if err or not hosts:
                self.scan_box.append(Gtk.Label(wrap=True, xalign=0, label=
                    "No devices with ADB found. Check the TV is on and on the same Wi-Fi, "
                    "and that ADB debugging is enabled."))
                return
            for h in hosts:
                b = Gtk.Button(label=f"Use {h}")
                b.connect("clicked", lambda _b, h=h: (self.host_entry.set_text(h),
                                                      self._apply_host()))
                self.scan_box.append(b)
        bg(lambda: adb.scan_for_adb(int(self.port_entry.get_text() or 5555)), done)

    def _on_status(self, s):
        for cls in ("dot-green", "dot-yellow", "dot-red", "dot-grey"):
            self.dot.remove_css_class(cls)
        self.dot.add_css_class(DOT.get(s.state, "dot-grey"))
        self.status_lbl.set_label(STATUS_WORD.get(s.state, s.state))
        self.pop_msg.set_label(s.message or STATUS_WORD.get(s.state, ""))
        problem = s.state in (adb.UNAUTHORIZED, adb.UNREACHABLE, adb.REFUSED,
                              adb.NO_ADB, adb.NO_HOST)
        self.info.set_message_type(Gtk.MessageType.ERROR if s.state == adb.NO_ADB
                                   else Gtk.MessageType.WARNING)
        self.info_lbl.set_label(s.message)
        self.info.set_revealed(problem)
        if s.state == adb.NO_HOST:
            GLib.timeout_add(300, lambda: (self.status_btn.popup(), False)[1])
        if s.ok and self.installed is None:
            self.refresh_apps()
        return False

    def _on_info_response(self, _bar, resp):
        if resp == 1:
            self.tv.reconnect()
        elif resp == 2:
            self.find_tv()

    # ---- remote tab -----------------------------------------------------

    def _build_remote(self):
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                        margin_top=18, margin_bottom=18, margin_start=18, margin_end=18,
                        halign=Gtk.Align.CENTER)

        top = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER)
        top.append(self._btn("power", "system-shutdown-symbolic", tip="Power / sleep"))
        top.append(self._btn("home", "go-home-symbolic", tip="Home (H)"))
        top.append(self._btn("menu", "open-menu-symbolic", tip="Menu (M)"))
        top.append(self._btn("back", "edit-undo-symbolic", tip="Back (Backspace / Esc)"))
        outer.append(top)

        grid = Gtk.Grid(row_spacing=8, column_spacing=8, halign=Gtk.Align.CENTER)
        grid.attach(self._btn("up", "go-up-symbolic", tip="Up (↑)"), 1, 0, 1, 1)
        grid.attach(self._btn("left", "go-previous-symbolic", tip="Left (←)"), 0, 1, 1, 1)
        ok = self._btn("ok", label="OK", tip="Select (Enter)",
                       classes=("dpad-ok", "suggested-action"))
        grid.attach(ok, 1, 1, 1, 1)
        grid.attach(self._btn("right", "go-next-symbolic", tip="Right (→)"), 2, 1, 1, 1)
        grid.attach(self._btn("down", "go-down-symbolic", tip="Down (↓)"), 1, 2, 1, 1)
        outer.append(grid)

        media = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER)
        media.append(self._btn("rewind", "media-seek-backward-symbolic", tip="Rewind (,)"))
        media.append(self._btn("playpause", "media-playback-start-symbolic",
                               tip="Play / pause (Space)"))
        media.append(self._btn("fastforward", "media-seek-forward-symbolic",
                               tip="Fast-forward (.)"))
        outer.append(media)

        vol_tip = " (works if the TV supports HDMI-CEC volume)"
        vol = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER)
        vol.append(self._btn("voldown", "audio-volume-low-symbolic", tip="Volume down (-)" + vol_tip))
        vol.append(self._btn("mute", "audio-volume-muted-symbolic", tip="Mute (0)" + vol_tip))
        vol.append(self._btn("volup", "audio-volume-high-symbolic", tip="Volume up (+)" + vol_tip))
        outer.append(vol)

        tbox = Gtk.Box(spacing=6)
        self.type_entry = Gtk.Entry(placeholder_text="Type into the focused field on the TV",
                                    hexpand=True)
        self.type_entry.connect("activate", self._type_send)
        send = Gtk.Button(icon_name="mail-send-symbolic", tooltip_text="Type it on the TV")
        send.connect("clicked", self._type_send)
        bksp = Gtk.Button(icon_name="edit-clear-symbolic", tooltip_text="Delete a character on the TV")
        bksp.connect("clicked", lambda *_: self.press("del"))
        ent = Gtk.Button(label="⏎", tooltip_text="Press Enter on the TV keyboard")
        ent.connect("clicked", lambda *_: self.press("enter"))
        for w in (self.type_entry, send, bksp, ent):
            tbox.append(w)
        outer.append(tbox)

        outer.append(Gtk.Label(css_classes=["hint"], wrap=True, justify=Gtk.Justification.CENTER,
            label="Keys: arrows · Enter OK · Backspace/Esc back · H home · M menu\n"
                  "Space play/pause · , . rewind/ffwd · + − volume · 0 mute\n"
                  "Alt+1 / 2 / 3 switch tabs"))
        clamp = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        clamp.set_child(outer)
        return clamp

    def _type_send(self, *_):
        text = self.type_entry.get_text()
        if text and self.tv.status.ok:
            self.tv.text(text)
            self.type_entry.set_text("")
            self.toast(f"Typed {len(text)} characters")
        elif not self.tv.status.ok:
            self.toast("Not connected to the TV")

    def _on_key(self, _ctl, keyval, _code, state):
        kname = Gdk.keyval_name(keyval)
        if state & Gdk.ModifierType.ALT_MASK and kname in ("1", "2", "3"):
            self.stack.set_visible_child_name(("remote", "apps", "send")[int(kname) - 1])
            return True
        if self.stack.get_visible_child_name() != "remote":
            return False
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        focus = self.get_focus()
        if isinstance(focus, (Gtk.Text, Gtk.Entry, Gtk.TextView)):
            return False
        name = KEYMAP.get(Gdk.keyval_name(keyval))
        if not name:
            return False
        self._flash(name)
        self.press(name)
        return True

    # ---- apps tab -------------------------------------------------------

    def _build_apps(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                      margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        top = Gtk.Box(spacing=6)
        self.app_search = Gtk.SearchEntry(placeholder_text="Filter apps", hexpand=True)
        self.app_search.connect("search-changed", lambda *_: self.app_list.invalidate_filter())
        ref = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Reload app list")
        ref.connect("clicked", lambda *_: self.refresh_apps())
        top.append(self.app_search); top.append(ref)
        box.append(top)
        self.app_list = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
        self.app_list.set_filter_func(self._app_filter)
        self.app_list.set_header_func(self._app_header)
        self.app_list.set_placeholder(Gtk.Label(label="Connect to the TV to see its apps",
                                                margin_top=24, margin_bottom=24))
        self.app_list.connect("row-activated", lambda _l, row: self._launch(row.app))
        sw = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        sw.set_child(self.app_list)
        box.append(sw)
        return box

    def _app_filter(self, row):
        q = self.app_search.get_text().lower()
        return not q or q in row.app.name.lower() or q in row.app.package

    def _app_header(self, row, before):
        if before is None or before.app.streaming != row.app.streaming:
            row.set_header(Gtk.Label(label="Streaming" if row.app.streaming else "Other apps",
                                     xalign=0, css_classes=["heading"],
                                     margin_top=10, margin_bottom=4, margin_start=4))
        else:
            row.set_header(None)

    def refresh_apps(self):
        self.installed = set()

        def done(result, err):
            child = self.app_list.get_first_child()
            while child:
                nxt = child.get_next_sibling(); self.app_list.remove(child); child = nxt
            if err:
                self.installed = None
                self.toast(f"Couldn't list apps: {err}")
                return
            self.installed = {a.package for a in result}
            for a in result:
                row = Adw.ActionRow(title=GLib.markup_escape_text(a.name),
                                    subtitle=a.package, activatable=True)
                row.add_suffix(Gtk.Image(icon_name="media-playback-start-symbolic"))
                row.app = a
                self.app_list.append(row)
            self._refresh_services()
        bg(lambda: apps.list_apps(self.tv), done)

    def _launch(self, app):
        if not self.tv.status.ok:
            return self.toast("Not connected to the TV")
        if self.tv.status.state == adb.ASLEEP:
            self.tv.key("wakeup")

        def done(res, err):
            rc, out = res if res else (1, str(err))
            self.toast(f"Opened {app.name}" if rc == 0 and "Error" not in out
                       else f"Couldn't open {app.name}: {out.splitlines()[-1] if out else ''}")
        bg(lambda: apps.launch(self.tv, app), done)

    # ---- send tab -------------------------------------------------------

    def _build_send(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                      margin_top=14, margin_bottom=14, margin_start=14, margin_end=14)

        row = Gtk.Box(spacing=6)
        self.url_entry = Gtk.Entry(placeholder_text="Paste a Netflix, YouTube, Prime Video… link",
                                   hexpand=True)
        self.url_entry.connect("changed", self._on_url_changed)
        self.url_entry.connect("activate", lambda *_: self.send_url(self.url_entry.get_text()))
        go = Gtk.Button(label="Send to TV", css_classes=["suggested-action"])
        go.connect("clicked", lambda *_: self.send_url(self.url_entry.get_text()))
        row.append(self.url_entry); row.append(go)
        box.append(row)
        self.detect_lbl = Gtk.Label(xalign=0, css_classes=["hint"], wrap=True)
        box.append(self.detect_lbl)

        bm = Adw.PreferencesGroup(title="Send the page you're on",
            description="Add a bookmark that sends the current browser tab to the TV.")
        r1 = Adw.ActionRow(title="Bookmarklet", subtitle="Copy it, then create a bookmark "
                           "with this as the URL; or drag it from the setup page.")
        cp = Gtk.Button(label="Copy", valign=Gtk.Align.CENTER)
        cp.connect("clicked", self._copy_bookmarklet)
        op = Gtk.Button(label="Setup page", valign=Gtk.Align.CENTER)
        op.connect("clicked", lambda *_: Gtk.show_uri(
            self, f"http://127.0.0.1:{self.cfg['server_port']}/", Gdk.CURRENT_TIME))
        r1.add_suffix(cp); r1.add_suffix(op)
        bm.add(r1)
        box.append(bm)

        self.svc_group = Adw.PreferencesGroup(title="Supported services")
        self.svc_rows = []
        box.append(self.svc_group)
        self._refresh_services()

        self.hist_group = Adw.PreferencesGroup(title="Recently sent")
        self.hist_rows = []
        box.append(self.hist_group)
        self._refresh_history()

        sw = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        sw.set_child(box)
        return sw

    def _refresh_services(self):
        for r in self.svc_rows:
            self.svc_group.remove(r)
        self.svc_rows = []
        for s in links.SERVICES.values():
            inst = self.installed is None or any(p in self.installed for p in s.packages)
            if not inst:
                continue
            r = Adw.ActionRow(title=s.name, subtitle=GLib.markup_escape_text(s.note))
            r.add_suffix(Gtk.Label(label=BADGE[s.status], valign=Gtk.Align.CENTER,
                                   css_classes=["badge", f"badge-{s.status}"]))
            self.svc_group.add(r)
            self.svc_rows.append(r)

    def _refresh_history(self):
        for r in self.hist_rows:
            self.hist_group.remove(r)
        self.hist_rows = []
        for h in self.cfg["history"][:8]:
            r = Adw.ActionRow(title=GLib.markup_escape_text(h["label"]),
                              subtitle=GLib.markup_escape_text(h["url"]), activatable=True)
            r.connect("activated", lambda _r, u=h["url"]: self.send_url(u))
            r.add_suffix(Gtk.Image(icon_name="send-to-symbolic"))
            self.hist_group.add(r)
            self.hist_rows.append(r)
        self.hist_group.set_visible(bool(self.hist_rows))

    def _on_url_changed(self, entry):
        t = links.detect(entry.get_text())
        if not entry.get_text().strip():
            self.detect_lbl.set_label("")
        elif t:
            self.detect_lbl.set_label(f"{t.service.name} · {t.label} · {BADGE[t.service.status]}")
        else:
            self.detect_lbl.set_label("Not a supported streaming link")

    def _copy_bookmarklet(self, *_):
        js = bookmarklet(self.cfg["server_port"], self.cfg["token"])
        cb = self.get_clipboard()
        cb.set_content(Gdk.ContentProvider.new_for_bytes(
            "text/plain;charset=utf-8", GLib.Bytes.new(js.encode())))
        self.toast("Bookmarklet copied")

    def _record(self, url, msg):
        t = links.detect(url)
        label = f"{t.service.name}: {t.label}" if t else url
        hist = [h for h in self.cfg["history"] if h["url"] != url]
        hist.insert(0, {"url": url, "label": label, "time": int(time.time())})
        self.cfg["history"] = hist[:20]
        config.save(self.cfg)
        self._refresh_history()

    def send_url(self, url):
        url = url.strip()
        if not url:
            return

        def done(res, err):
            ok, msg = res if res else (False, str(err))
            self.toast(msg)
            if ok:
                self._record(url, msg)
        bg(lambda: links.send(self.tv, url, self.installed or None), done)

    def _on_http_send(self, url):
        """Called from the HTTP thread (bookmarklet / CLI)."""
        ok, msg = links.send(self.tv, url, self.installed or None)
        GLib.idle_add(lambda: (self.toast(msg), ok and self._record(url, msg), False)[2])
        return ok, msg

    def _on_close(self, *_):
        self.tv.stop()
        if self.server:
            self.server.stop()
        return False


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.connect("activate", self._activate)

    def _activate(self, *_):
        win = self.props.active_window
        if not win:
            prov = Gtk.CssProvider()
            prov.load_from_data(CSS)
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            win = Window(self)
        win.present()


def main(argv=None):
    import sys
    return App().run(argv if argv is not None else sys.argv[:1])
