"""The web event viewer: an HTTP server for the browser page in saberview/web/.

Started by python/saberdaq-web.py. Only the Python standard library is used: a threaded HTTP
server answers the page's requests with JSON, and pushes news (new live events, a changed
setting, another file opened) over a server-sent event stream.

The analysis is the same as in the Tk viewer: Renderer.render() draws the waveform with the
active pulse finder and the enabled overlays on an off-screen matplotlib figure, and
figjson.convert() turns that into a Plotly figure the browser draws interactively.

What is shared and what is not, when several browsers are connected:
    shared      the file or live connection shown, the analysis modules and their settings
    per browser the event and channel shown, the display options (kept in the browser)

API (all answers are JSON unless said otherwise)
    GET  /api/state                     source, files that can be opened, modules
    GET  /api/event?k=&board=&channel=&subtract=&integral=&us=&log=&legend=
                                        plot and info of event k (k = -1: the newest)
    GET  /api/metadata                  file / board attributes or live connection status
    GET  /api/report.png?k=&board=...   the plot and the info text as an image
    GET  /api/updates                   server-sent events: {"version", "settings", "source"}
    POST /api/open      {"path"}        opens one of the files listed by /api/state
    POST /api/live      {"address"}     connects to a running DAQ (host:port)
    POST /api/close                     closes the file or live connection
    POST /api/module    {"action": "finder" | "overlay" | "param" | "reset", ...}

Security: the server listens on localhost unless told otherwise. Use an SSH tunnel to watch
from another computer. Requests whose Host header is not an allowed name are refused (this
stops other web sites from reaching the server through DNS rebinding). Changes must be POSTed
as application/json, which a page from another site cannot send without the server agreeing.
Files can be opened only from the folders and files given on the command line.
"""

import io
import json
import os
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import settings as settings_file
from .render import Display, Renderer, save_report
from .sources import FileSource, LiveSource, parse_address

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
SETTINGS_PATH = os.path.join(os.path.dirname(settings_file.PATH), "webviewer.json")
DATA_EXT = (".hdf5", ".h5", ".hdf")
MAX_FILES = 5000                # files listed from the data folders at most
LIVE_POLL_S = 0.5               # how often new live events are taken in
HEARTBEAT_S = 15                # an update stream sends a comment this often when idle

CONTENT_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".png": "image/png",
                 ".svg": "image/svg+xml", ".txt": "text/plain; charset=utf-8"}


class RequestError(Exception):
    """An error answered to the browser with an HTTP status and a message."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def param_info(p, value):
    """One parameter of a module, for the settings form."""
    kind = {bool: "bool", int: "int", float: "float"}.get(p.kind, "str")
    return {"name": p.name, "value": value, "default": p.default, "type": kind,
            "choices": list(p.choices) if p.choices is not None else None,
            "min": p.min, "max": p.max, "help": p.help}


class Viewer:
    """The state shared by all browsers: source, modules, and the news counter.

    All methods take self.lock, so requests served by different threads do not interfere.
    """

    def __init__(self, registry, folders=(), files=(), settings_path=SETTINGS_PATH,
                 rate_window=5.0, live_default="localhost:6510"):
        self.registry = registry
        if registry.finder_name is None and registry.names("finder"):
            registry.set_finder(registry.names("finder")[0])
        self.folders = [os.path.abspath(f) for f in folders]
        self.files = [os.path.abspath(f) for f in files]
        self.settings_path = settings_path
        self.rate_window = rate_window
        self.live_default = live_default
        self.source = None
        self.lock = threading.RLock()

        from matplotlib.figure import Figure
        self.renderer = Renderer(Figure(), registry)

        # news: every change increments version and wakes the update streams
        self.version = 0
        self.changed = threading.Condition(self.lock)
        self.message = ""           # last news worth telling the user (status line)
        self.settings_version = 0   # incremented when the analysis settings change
        self.source_id = 0          # incremented when a source is opened or closed

        self.stopping = threading.Event()
        self.poller = threading.Thread(target=self.poll_live, daemon=True)
        self.poller.start()

    # ---- news -----------------------------------------------------------------------------

    def notify(self, message=""):
        """Something changed: wake up the update streams."""
        with self.lock:
            self.version += 1
            if message:
                self.message = message
            self.changed.notify_all()

    def news(self):
        """What an update stream sends: the counter and the state of the source."""
        with self.lock:
            src = self.source
            return {"version": self.version, "message": self.message,
                    "settings": self.settings_version,
                    "source": None if src is None else {
                        "id": self.source_id, "name": src.name, "live": src.live, "n": len(src),
                        "dropped": getattr(src, "dropped", 0), "describe": src.describe()}}

    def wait_news(self, version, timeout):
        """Waits until the version differs from `version` (or the timeout passes)."""
        with self.lock:
            self.changed.wait_for(lambda: self.version != version or self.stopping.is_set(),
                                  timeout)
            return self.version

    def poll_live(self):
        """Thread: takes in new live events every LIVE_POLL_S seconds."""
        last_status = None
        while not self.stopping.wait(LIVE_POLL_S):
            with self.lock:
                src = self.source
                if src is None or not src.live:
                    continue
                n = src.refresh()
                client = getattr(src, "client", None)
                status = getattr(client, "status", None)
                if n or status != last_status:
                    last_status = status
                    self.notify()

    def stop(self):
        """Stops the poller and closes the source."""
        self.stopping.set()
        with self.lock:
            self.changed.notify_all()
            if self.source is not None:
                self.source.close()
                self.source = None

    # ---- files and sources ----------------------------------------------------------------

    def file_list(self):
        """The HDF5 files that can be opened: those given, then those in the folders."""
        out, seen = [], set()

        def add(path, folder):
            if path in seen or len(out) >= MAX_FILES:
                return
            seen.add(path)
            try:
                st = os.stat(path)
            except OSError:
                return
            out.append({"path": path, "name": os.path.relpath(path, folder) if folder else
                        os.path.basename(path), "folder": folder, "size": st.st_size,
                        "mtime": st.st_mtime})

        for f in self.files:
            add(f, None)
        for folder in self.folders:
            found = []
            for root, dirs, names in os.walk(folder):
                dirs[:] = sorted(d for d in dirs if not d.startswith("."))
                found += [os.path.join(root, n) for n in names
                          if n.lower().endswith(DATA_EXT) and not n.startswith(".")]
                if len(found) >= MAX_FILES:
                    break
            for path in sorted(found):
                add(path, folder)
        return out

    def allowed(self, path):
        """True if path is one of the files given or a data file in one of the folders."""
        path = os.path.realpath(path)
        if path in (os.path.realpath(f) for f in self.files):
            return True
        if not path.lower().endswith(DATA_EXT):
            return False
        return any(path.startswith(os.path.realpath(d) + os.sep) for d in self.folders)

    def set_source(self, src, message):
        """Replaces the source shown by everybody."""
        with self.lock:
            if self.source is not None:
                self.source.close()
            self.source = src
            self.source_id += 1
            self.notify(message)

    def open_file(self, path):
        """Opens an HDF5 file (only those allowed, see allowed())."""
        if not self.allowed(path):
            raise RequestError(403, f"not one of the data files: {path}")
        try:
            src = FileSource(path)
        except Exception as e:
            raise RequestError(400, f"cannot open {path}: {type(e).__name__}: {e}")
        self.set_source(src, f"opened {src.name}")

    def open_live(self, address):
        """Connects to the SaberGraphics stream of a running DAQ."""
        try:
            host, port = parse_address(address)
        except ValueError:
            raise RequestError(400, f"not an address: {address!r} (use host:port)")
        src = LiveSource(host, port, rate_window=self.rate_window)
        self.set_source(src, f"connecting to {host}:{port}")

    def close(self):
        """Closes the file or live connection."""
        self.set_source(None, "closed")

    # ---- modules --------------------------------------------------------------------------

    def modules(self):
        """Finders, overlays and the parameters of every module, for the Analysis tab."""
        reg = self.registry
        out = {"finder": reg.finder_name, "finders": reg.names("finder"),
               "overlays": [{"name": n, "enabled": n in reg.enabled}
                            for n in reg.names("overlay")],
               "errors": list(reg.errors), "modules": {}}
        for kind in ("finder", "overlay"):
            for n in reg.names(kind):
                m = reg.get(n)
                out["modules"][n] = {"kind": kind, "description": m.description,
                                     "source": m.source,
                                     "params": [param_info(p, m.p[p.name]) for p in m.params]}
        return out

    def change_module(self, req):
        """POST /api/module: choose the finder, switch an overlay, set or reset parameters."""
        reg = self.registry
        action, name = req.get("action"), req.get("name")
        with self.lock:
            try:
                if action == "finder":
                    reg.set_finder(name)
                elif action == "overlay":
                    reg.enable(name, bool(req.get("on")))
                elif action == "param":
                    if name not in reg.classes:
                        raise KeyError(f"no module {name!r}")
                    reg.get(name).set_value(req.get("param"), req.get("value"))
                elif action == "reset":
                    if name not in reg.classes:
                        raise KeyError(f"no module {name!r}")
                    reg.get(name).reset()
                else:
                    raise RequestError(400, f"unknown action {action!r}")
            except KeyError as e:
                raise RequestError(400, str(e.args[0]) if e.args else str(e))
            except ValueError as e:
                raise RequestError(400, str(e))
            self.save_settings()
            self.settings_version += 1
            self.notify()
        return self.modules()

    def save_settings(self):
        """Keeps the module settings for the next start."""
        data = settings_file.load(self.settings_path)
        data["registry"] = self.registry.state()
        settings_file.save(data, self.settings_path)

    # ---- events ---------------------------------------------------------------------------

    def state(self):
        """GET /api/state."""
        with self.lock:
            return {"news": self.news(), "files": self.file_list(),
                    "open": None if self.source is None or self.source.live else
                    self.source.path, "modules": self.modules(),
                    "live_default": self.live_default}

    def pick(self, q):
        """The source, position, event and channel a request asks for.

        k = -1 asks for the newest event. Live, a request may give `dropped`, the number of
        events pushed out of the history when the browser counted its position k: k is then
        moved by the events dropped since, so that it still names the same event.
        """
        src = self.source
        if src is None:
            raise RequestError(409, "nothing open")
        n = len(src)
        if n == 0:
            raise RequestError(409, "no events yet")
        try:
            k = int(q.get("k", 0))
            known = int(q["dropped"]) if "dropped" in q else None
        except ValueError:
            raise RequestError(400, "k and dropped must be integers")
        if k >= 0 and src.live and known is not None:
            k = max(0, k - max(0, src.dropped - known))
        k = n - 1 if k < 0 else min(k, n - 1)
        event = src.get(k)
        keys = event.keys()
        try:
            key = (int(q["board"]), int(q["channel"]))
        except (KeyError, ValueError):
            key = keys[0]
        if key not in keys:
            key = keys[0]
        return src, k, event, key

    @staticmethod
    def display(q):
        """Display options from the query (1 / 0), defaults of render.Display otherwise."""
        d = Display()
        for name in Display.__dataclass_fields__:
            if name in q:
                setattr(d, name, q[name] in ("1", "true", "yes", "on"))
        return d

    def event(self, q):
        """GET /api/event: the Plotly figure and the info text of one waveform."""
        from .figjson import convert

        with self.lock:
            src, k, event, key = self.pick(q)
            r = self.renderer
            r.display = self.display(q)
            info = r.render(src, k, event, key)
            figure = convert(r.ax, r.ax2)
            keys = []
            for b, c in event.keys():
                w = event.get(b, c)
                keys.append({"board": b, "channel": c, "label": w.label or ""})
            return {"k": k, "n": len(src), "index": event.index, "live": src.live,
                    "dropped": getattr(src, "dropped", 0), "key": list(key), "keys": keys,
                    "figure": figure, "info": info, "errors": r.errors,
                    "finder_failed": r.ctx is None}

    def report_png(self, q):
        """GET /api/report.png: the plot and the info text side by side (as --save)."""
        with self.lock:
            src, k, event, key = self.pick(q)
            buf = io.BytesIO()
            save_report(buf, src, k, event, key, self.registry, self.display(q))
            return buf.getvalue()

    def metadata(self):
        """GET /api/metadata."""
        with self.lock:
            if self.source is None:
                return []
            return [{"section": s, "items": [[str(k), str(v)] for k, v in items]}
                    for s, items in self.source.metadata()]


# ---- HTTP ---------------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    """Serves the page, its files and the API of one Viewer (self.server.viewer)."""

    server_version = "saberdaq-web"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if self.server.verbose:
            super().log_message(fmt, *args)

    # ---- answers --------------------------------------------------------------------------

    def send(self, status, body, ctype, extra=()):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, data, status=200):
        self.send(status, json.dumps(data, allow_nan=False).encode(),
                  "application/json; charset=utf-8")

    def send_error_json(self, status, message):
        self.send_json({"error": message}, status)

    # ---- checks ---------------------------------------------------------------------------

    def host_allowed(self):
        """The Host header names this server (see the module documentation)."""
        host = (self.headers.get("Host") or "").strip().lower()
        if host.startswith("["):                       # [::1]:8050
            name = host[1:host.find("]")] if "]" in host else host
        else:
            name = host.rsplit(":", 1)[0] if ":" in host else host
        return name in self.server.allowed_hosts

    # ---- requests -------------------------------------------------------------------------

    def do_GET(self):
        self.handle_request(self.get)

    def do_HEAD(self):
        self.handle_request(self.get)

    def do_POST(self):
        self.handle_request(self.post)

    def handle_request(self, fn):
        if not self.host_allowed():
            self.send_error_json(403, "host not allowed (use --allow-host)")
            return
        try:
            fn()
        except RequestError as e:
            self.send_error_json(e.status, str(e))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            if self.server.verbose:
                traceback.print_exc()
            self.send_error_json(500, f"{type(e).__name__}: {e}")

    def get(self):
        url = urlsplit(self.path)
        q = {k: v[-1] for k, v in parse_qs(url.query).items()}
        v = self.server.viewer
        route = url.path
        if route == "/api/state":
            self.send_json(v.state())
        elif route == "/api/event":
            self.send_json(v.event(q))
        elif route == "/api/metadata":
            self.send_json(v.metadata())
        elif route == "/api/report.png":
            self.send(200, v.report_png(q), "image/png")
        elif route == "/api/updates":
            self.updates()
        else:
            self.static(route)

    def post(self):
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            raise RequestError(415, "send application/json")
        length = int(self.headers.get("Content-Length") or 0)
        if length > 1_000_000:
            raise RequestError(413, "request too large")
        try:
            req = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            raise RequestError(400, "not valid JSON")
        if not isinstance(req, dict):
            raise RequestError(400, "expected a JSON object")

        v = self.server.viewer
        route = urlsplit(self.path).path
        if route == "/api/open":
            v.open_file(str(req.get("path", "")))
            self.send_json(v.news())
        elif route == "/api/live":
            v.open_live(req.get("address") or v.live_default)
            self.send_json(v.news())
        elif route == "/api/close":
            v.close()
            self.send_json(v.news())
        elif route == "/api/module":
            self.send_json(v.change_module(req))
        else:
            raise RequestError(404, "no such API")

    def static(self, route):
        """The page and its files, from WEB_DIR only."""
        if route in ("/", ""):
            route = "/index.html"
        path = os.path.realpath(os.path.join(WEB_DIR, route.lstrip("/")))
        if not path.startswith(os.path.realpath(WEB_DIR) + os.sep) or not os.path.isfile(path):
            raise RequestError(404, "not found")
        with open(path, "rb") as f:
            body = f.read()
        ctype = CONTENT_TYPES.get(os.path.splitext(path)[1], "application/octet-stream")
        self.send(200, body, ctype)

    def updates(self):
        """Server-sent events: the news whenever something changes, a comment when idle."""
        v = self.server.viewer
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        version = None
        try:
            while not v.stopping.is_set():
                if version is None or v.version != version:
                    news = v.news()
                    version = news["version"]
                    self.wfile.write(f"data: {json.dumps(news)}\n\n".encode())
                else:
                    self.wfile.write(b": idle\n\n")
                self.wfile.flush()
                v.wait_news(version, HEARTBEAT_S)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


class Server(ThreadingHTTPServer):
    """The HTTP server with its Viewer."""

    daemon_threads = True

    def __init__(self, address, viewer, allowed_hosts=(), verbose=False):
        super().__init__(address, Handler)
        self.viewer = viewer
        self.verbose = verbose
        self.allowed_hosts = {"localhost", "127.0.0.1", "::1"} | {
            h.lower() for h in allowed_hosts}
        host = address[0]
        if host not in ("", "0.0.0.0", "::"):
            self.allowed_hosts.add(host.lower())

    def server_close(self):
        self.viewer.stop()
        super().server_close()
