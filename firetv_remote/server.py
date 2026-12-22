"""Tiny localhost HTTP server so a browser bookmarklet or the CLI can send links.

Only listens on 127.0.0.1, checks the Host header (DNS-rebinding guard) and
requires the per-install token, so other web pages can't drive your TV.
"""

import html
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


def bookmarklet(port, token):
    return ("javascript:(()=>{window.open('http://127.0.0.1:%d/send?token=%s&url='"
            "+encodeURIComponent(location.href),'firetv','width=380,height=170')})()"
            % (port, token))


PAGE = """<!doctype html><meta charset=utf-8><title>{title}</title>
<style>body{{font:15px system-ui,sans-serif;margin:24px;background:#1e1e1e;color:#eee}}
.ok{{color:#5c5}}.err{{color:#e66}}a.bm{{display:inline-block;padding:8px 14px;
background:#3584e4;color:#fff;border-radius:8px;text-decoration:none}}</style>
{body}"""


class Server:
    def __init__(self, port, token, on_send):
        """on_send(url) -> (ok, message); called from a server thread."""
        self.port, self.token, self.on_send = port, token, on_send
        self.httpd = None

    def start(self):
        srv = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _reply(self, code, body, ctype="text/html; charset=utf-8"):
                data = body.encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)

            def _host_ok(self):
                host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
                return host in ("127.0.0.1", "localhost")

            def _send(self, url, token, as_json):
                if token != srv.token:
                    ok, msg = False, "Bad or missing token. Re-copy the bookmarklet from the app."
                    code = 403
                else:
                    ok, msg = srv.on_send(url)
                    code = 200 if ok else 502
                if as_json:
                    return self._reply(code, json.dumps({"ok": ok, "message": msg}),
                                       "application/json")
                cls = "ok" if ok else "err"
                close = "<script>setTimeout(()=>window.close(),1800)</script>" if ok else ""
                self._reply(code, PAGE.format(title="Fire TV", body=
                    f"<p class={cls}>{'✓' if ok else '✗'} {html.escape(msg)}</p>{close}"))

            def do_GET(self):
                if not self._host_ok():
                    return self._reply(403, "forbidden", "text/plain")
                u = urlparse(self.path)
                q = parse_qs(u.query)
                if u.path == "/send":
                    return self._send(q.get("url", [""])[0], q.get("token", [""])[0], False)
                if u.path == "/":
                    bm = html.escape(bookmarklet(srv.port, srv.token), quote=True)
                    return self._reply(200, PAGE.format(title="Fire TV Remote", body=
                        "<h2>Send to Fire TV</h2><p>Drag this button to your bookmarks bar:</p>"
                        f"<p><a class=bm href=\"{bm}\">📺 Send to TV</a></p>"
                        "<p>Then, on a Netflix, YouTube, Prime Video, Hulu, Disney+, Max… page, "
                        "click it to open that title on the TV.</p>"))
                self._reply(404, "not found", "text/plain")

            def do_POST(self):
                if not self._host_ok() or urlparse(self.path).path != "/send":
                    return self._reply(404, "not found", "text/plain")
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    data = json.loads(self.rfile.read(min(n, 65536)) or b"{}")
                except ValueError:
                    data = {}
                self._send(str(data.get("url", "")), str(data.get("token", "")), True)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True, name="http").start()

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
