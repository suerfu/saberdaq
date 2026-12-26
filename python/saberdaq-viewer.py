#!/usr/bin/env python3
"""Interactive event viewer for saberdaq.

Shows one waveform at a time with
  * baseline, pulse-finding threshold, trigger position and the pulse region,
  * maximum and minimum markers with their values,
  * the running integral of the pulse as a separate line on its own (right) y axis,
  * a panel with event information and pulse quantities (baseline and RMS, max/min,
    amplitude, integral, rise/fall time, mean time, saturation, ...),
  * the trigger rate, from the board's event counter and trigger time tag,
  * the results of the enabled analysis modules (CFD time, decay-time fit, pulse shape
    discrimination, multiple pulses, ... and modules you write yourself).

The pulse finder (how the baseline and pulse region are decided) can be chosen and its
parameters changed in the Analysis tab; your own finders and overlays are Python files (see
saberview/plugin.py and examples/viewer_module_template.py).

The window has a data browser on the left: open data folders (they stay open the next time),
browse their HDF5 files, open and close files, folders and live connections.

The Spectra window (View > Spectra Window, Ctrl+P) shows the pulse-height spectrum, the charge
spectrum and height vs charge of the channel shown, with each population (good, no pulse,
noise, too small, spike, incomplete; from the "pulse quality" module) in its own colour.
Live events are added as they arrive; a file is added with "fill from file". Changing a pulse
finding or quality parameter recomputes the spectra.

Data come from HDF5 files written by SaberHDF5Recorder, or live from the SaberGraphics
module of a running DAQ (--live).

usage:
    saberdaq-viewer.py                           # empty window: open folders / files from the menu
    saberdaq-viewer.py run.hdf5
    saberdaq-viewer.py data/                     # open a data folder in the browser
    saberdaq-viewer.py run.hdf5 --event 120 --channel 0:1
    saberdaq-viewer.py --live                    # localhost:6510
    saberdaq-viewer.py --live daqpc:6510
    saberdaq-viewer.py run.hdf5 --finder "fixed window" --overlay "CFD time" --overlay "decay time fit"
    saberdaq-viewer.py run.hdf5 --set "fixed window.length_ns=1500"
    saberdaq-viewer.py run.hdf5 --modules ~/my-modules
    saberdaq-viewer.py run.hdf5 --event 5 --save event5.png   # no window
    saberdaq-viewer.py --live --spectra          # with the spectra window
    saberdaq-viewer.py run.hdf5 --finder onset --save-spectra spectra.png   # no window
    saberdaq-viewer.py --list-modules
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from saberview.plugin import Registry                   # noqa: E402
from saberview.render import Display                    # noqa: E402
from saberview.sources import FileSource, LiveSource, parse_address   # noqa: E402


def make_registry(args, settings):
    """Loads the analysis modules and applies the saved settings, then the command line.

    Exits with a message if a module, overlay or parameter named on the command line does not
    exist.
    """
    # built-in modules, plus the module paths of the last session and --modules
    reg = Registry()
    reg.load_default(extra=list(settings.get("registry", {}).get("paths", []))
                     + (args.modules or []))
    if settings.get("registry"):
        reg.restore(settings["registry"])

    # command line options override the saved settings
    if args.nsigma is not None and "threshold" in reg.classes:
        reg.get("threshold").set_value("nsigma", args.nsigma)
    try:
        if args.finder:
            reg.set_finder(args.finder)
        for name in args.overlay or []:
            reg.enable(name)
        for name in args.no_overlay or []:
            reg.enable(name, False)
    except KeyError as e:
        raise SystemExit(f"{e.args[0]} (see --list-modules)")

    # --set MODULE.PARAM=VALUE (the module name may contain dots: split at the last one)
    for item in args.set or []:
        target, _, value = item.partition("=")
        module, _, param = target.rpartition(".")
        if not module or not value:
            raise SystemExit(f"--set {item}: expected MODULE.PARAM=VALUE")
        if module not in reg.classes:
            raise SystemExit(f"--set {item}: no module {module!r}")
        try:
            reg.get(module).set_value(param, value)
        except (KeyError, ValueError) as e:
            raise SystemExit(f"--set {item}: {e}")
    return reg


def list_modules(reg):
    """Prints the modules with their parameters (* marks the active finder / enabled overlays)."""
    for kind, title in (("finder", "pulse finders"), ("overlay", "overlays")):
        print(f"{title}:")
        for n in reg.names(kind):
            m = reg.get(n)
            mark = "*" if (n == reg.finder_name or n in reg.enabled) else " "
            src = "" if m.source == "built-in" else f"   [{m.source}]"
            print(f" {mark} {n}{src}")
            for p in m.params:
                print(f"       {p.name} = {m.p[p.name]!r}   {p.help}")
    for e in reg.errors:
        print("error:", e, file=sys.stderr)


def main():
    """Parses the command line, then opens the window (or only saves an image with --save)."""
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="*", metavar="FILE|FOLDER",
                    help="HDF5 files written by SaberHDF5Recorder and/or data folders; "
                         "the first file is shown")
    ap.add_argument("--live", nargs="?", const=True, metavar="HOST:PORT",
                    help="show events from a running DAQ (SaberGraphics module), "
                         "default localhost:6510")
    ap.add_argument("-e", "--event", type=int, default=0, help="event number to show first")
    ap.add_argument("-c", "--channel", help="channel to show first, as board:channel (e.g. 0:1)")
    ap.add_argument("--nsigma", type=float,
                    help="threshold finder: pulse threshold in units of baseline RMS")
    ap.add_argument("--log", action="store_true",
                    help="show the pulse height (signal above baseline) on a logarithmic y axis")
    ap.add_argument("--finder", metavar="NAME", help="pulse finder to use (see --list-modules)")
    ap.add_argument("--overlay", action="append", metavar="NAME",
                    help="switch an overlay module on (repeatable)")
    ap.add_argument("--no-overlay", action="append", metavar="NAME",
                    help="switch an overlay module off")
    ap.add_argument("--set", action="append", metavar="MODULE.PARAM=VALUE",
                    help="set a module parameter")
    ap.add_argument("--modules", action="append", metavar="PATH",
                    help="load analysis modules from a .py file or a folder (repeatable)")
    ap.add_argument("--list-modules", action="store_true",
                    help="list the analysis modules and exit")
    ap.add_argument("--fresh", action="store_true",
                    help="ignore the saved settings (open folders, module settings, "
                         "display options)")
    ap.add_argument("--spectra", action="store_true",
                    help="open the spectra window (and fill it from the file shown)")
    ap.add_argument("--save-spectra", metavar="FILE",
                    help="fill the spectra from the first file (or the live stream for "
                         "--duration seconds), save them as an image and exit")
    ap.add_argument("--max-events", type=int, metavar="N",
                    help="--save-spectra: use at most the first N events of the file")
    ap.add_argument("--duration", type=float, default=10.0, metavar="S",
                    help="--save-spectra --live: collect events for S seconds (default 10)")
    ap.add_argument("--rate-window", type=float, default=5.0, metavar="S",
                    help="live: average the trigger rate over the last S seconds (default 5)")
    ap.add_argument("--save", metavar="FILE", help="draw the event, save it as an image and exit")
    args = ap.parse_args()

    # saved settings are not used for --save and --list-modules, so that they are reproducible
    from saberview import settings as settings_file
    headless = args.save or args.save_spectra or args.list_modules
    settings = {} if (args.fresh or headless) else settings_file.load()
    reg = make_registry(args, settings)
    if args.list_modules:
        list_modules(reg)
        return

    # display options: saved ones (ignoring unknown keys), then --log
    display = Display(**{k: v for k, v in settings.get("display", {}).items()
                         if k in Display.__dataclass_fields__})
    if args.log:
        display.log = True

    # the paths given: files and folders
    files = [p for p in args.paths if not os.path.isdir(p)]
    folders = [p for p in args.paths if os.path.isdir(p)]
    for p in files:
        if not os.path.exists(p):
            ap.error(f"{p}: no such file or folder")
    channel = tuple(int(x) for x in args.channel.split(":")) if args.channel else None

    if args.save:
        save(args, reg, display, files, channel)
        return
    if args.save_spectra:
        save_spectra(args, reg, files, channel)
        return

    # the window: folders go to the data browser; the first file (or the live stream) is shown
    import tkinter as tk
    from saberview.gui import App

    root = tk.Tk()
    app = App(root, reg, display, settings, rate_window=args.rate_window)
    for d in folders:
        app.open_folder(d)
    if args.live:
        app.open_live(args.live if args.live is not True else "localhost:6510")
    elif files:
        for f in files[1:]:
            app.browser.add_single(os.path.abspath(f))
        app.open_file(files[0])
        if app.source is not None:
            app.load(args.event)
    if channel:
        app.select_channel(*channel)
    if args.spectra:
        app.open_spectra()
        if app.source is not None and not app.source.live:
            app.fill_spectra()
    root.mainloop()


def save(args, reg, display, files, channel):
    """--save: draws one event of the first file (or the newest live event) into an image."""
    import matplotlib
    matplotlib.use("Agg")       # no display needed
    from saberview.render import save_report

    if args.live:
        source = LiveSource(*parse_address(args.live), rate_window=args.rate_window)
        source.wait_first(timeout=10)
        k = len(source) - 1
    elif files:
        source = FileSource(files[0])
        k = args.event
    else:
        raise SystemExit("--save needs a file or --live")

    try:
        if len(source) == 0:
            raise SystemExit("no events")
        k = max(0, min(k, len(source) - 1))
        event = source.get(k)
        key = channel if channel in event.keys() else event.keys()[0]   # default: first channel
        r = save_report(args.save, source, k, event, key, reg, display)
        for name, err in r.errors.items():
            print(f"module {name}: {err}", file=sys.stderr)
        print(f"saved {args.save}")
    finally:
        source.close()


def save_spectra(args, reg, files, channel):
    """--save-spectra: fills the spectra from a file (or the live stream) and saves an image."""
    import time
    import matplotlib
    matplotlib.use("Agg")       # no display needed
    from matplotlib.figure import Figure
    from saberview.spectra import SpectrumData, SpectrumOptions, SpectrumPlot

    data = SpectrumData(keep=0)
    if args.live:
        source = LiveSource(*parse_address(args.live if args.live is not True else ""),
                            rate_window=args.rate_window)
        end = time.monotonic() + args.duration
        try:
            while time.monotonic() < end:
                source.refresh()
                for ev in source.last_batch:
                    data.add_event(reg, ev)
                time.sleep(0.2)
        finally:
            source.close()
    elif files:
        source = FileSource(files[0])
        try:
            n = len(source) if args.max_events is None else min(len(source), args.max_events)
            for k in range(n):
                data.add_event(reg, source.get(k))
        finally:
            source.close()
    else:
        raise SystemExit("--save-spectra needs a file or --live")

    keys = data.keys()
    if not keys:
        raise SystemExit("no events")
    key = channel if channel in keys else keys[0]
    fig = Figure(figsize=(11, 8), layout="constrained")
    SpectrumPlot(fig).draw(data, key, SpectrumOptions(), f"board {key[0]} ch {key[1]}:  ")
    fig.savefig(args.save_spectra, dpi=100)
    if data.errors:
        print(f"{data.errors} waveforms failed: {data.last_error}", file=sys.stderr)
    counts = ", ".join(f"{c} {n}" for c, n in data.counts(key).items())
    print(f"saved {args.save_spectra}  ({data.events} events; {counts})")


if __name__ == "__main__":
    main()
