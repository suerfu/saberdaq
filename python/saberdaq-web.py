#!/usr/bin/env python3
"""Event viewer in the web browser.

Starts a small web server; open the address it prints in a browser. The page shows the
waveform with the same analysis as saberdaq-viewer.py (pulse finder, overlays and their
settings), lets you zoom and pan, and follows the live stream of a running DAQ.

Several browsers can watch at once. They share the file or live connection shown and the
analysis settings; each one has its own event, channel and display options.

The server listens on localhost only. To watch from another computer, forward the port over
SSH and open http://localhost:8050 there:

    ssh -L 8050:localhost:8050 daqpc        # then, on daqpc: saberdaq-web.py --live

Files can be opened from the folders and files given on the command line only.

usage:
    saberdaq-web.py data/                        # choose a file of data/ in the page
    saberdaq-web.py run.hdf5 data/
    saberdaq-web.py --live                       # localhost:6510
    saberdaq-web.py --live daqpc:6510 data/
    saberdaq-web.py --port 8060 --finder onset data/
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from saberview import settings as settings_file                          # noqa: E402
from saberview.cli import add_module_args, list_modules, make_registry   # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="*", metavar="FILE|FOLDER",
                    help="HDF5 files and data folders that can be opened; the first file is "
                         "shown")
    ap.add_argument("--live", nargs="?", const=True, metavar="HOST:PORT",
                    help="show events from a running DAQ (SaberGraphics module), "
                         "default localhost:6510")
    ap.add_argument("--port", type=int, default=8050, help="port of the web server (8050)")
    ap.add_argument("--host", default="127.0.0.1",
                    help="address to listen on (default 127.0.0.1: this computer only; "
                         "prefer an SSH tunnel to opening it to the network)")
    ap.add_argument("--allow-host", action="append", default=[], metavar="NAME",
                    help="also accept requests for this host name (when reached by a name "
                         "other than localhost)")
    ap.add_argument("--browser", action="store_true", help="open the page in a web browser")
    ap.add_argument("--fresh", action="store_true", help="ignore the saved module settings")
    ap.add_argument("--rate-window", type=float, default=5.0, metavar="S",
                    help="live: average the trigger rate over the last S seconds (default 5)")
    ap.add_argument("-v", "--verbose", action="store_true", help="log every request")
    add_module_args(ap)
    args = ap.parse_args()

    from saberview.webapp import SETTINGS_PATH, Server, Viewer

    settings = {} if (args.fresh or args.list_modules) else settings_file.load(SETTINGS_PATH)
    reg = make_registry(args, settings)
    if args.list_modules:
        list_modules(reg)
        return

    files = [p for p in args.paths if not os.path.isdir(p)]
    folders = [p for p in args.paths if os.path.isdir(p)]
    for p in files:
        if not os.path.exists(p):
            ap.error(f"{p}: no such file or folder")

    import matplotlib
    matplotlib.use("Agg")       # figures are only converted, never shown

    live_default = args.live if isinstance(args.live, str) else "localhost:6510"
    viewer = Viewer(reg, folders=folders, files=files, rate_window=args.rate_window,
                    live_default=live_default)
    try:
        server = Server((args.host, args.port), viewer, allowed_hosts=args.allow_host,
                        verbose=args.verbose)
    except OSError as e:
        viewer.stop()
        raise SystemExit(f"cannot listen on {args.host}:{args.port}: {e.strerror or e}")

    if args.live:
        viewer.open_live(live_default)
    elif files:
        viewer.open_file(files[0])

    host = "localhost" if args.host in ("127.0.0.1", "0.0.0.0", "", "::") else args.host
    url = f"http://{host}:{args.port}/"
    print(f"saberdaq web viewer: {url}   (Ctrl+C to stop)", flush=True)
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("warning: listening on the network; anyone who can reach this port can view "
              "the data and change the analysis settings", file=sys.stderr)
    for e in reg.errors:
        print("module error:", e, file=sys.stderr)
    if args.browser:
        import webbrowser
        webbrowser.open(url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
