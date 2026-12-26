#!/usr/bin/env python3
"""Real-time monitor for saberdaq (replaces the ROOT window of SaberGraphics).

Connects to the SaberGraphics module of a running polaris/saberdaq and shows
  * the latest waveform of the selected board/channel, with baseline and pulse region,
  * running histograms of pulse amplitude and integral for that channel,
  * the rate of events received.

The module sends events at most every update_interval seconds ([module.graphics]), so the
histograms are filled from a sample of the events, not from all of them.

Keys:  c / C  next / previous channel      b / B  next / previous board
       space  pause / resume display       r      reset histograms
       l      log scale for histograms     s      save a PNG snapshot
       q      quit

usage:
    saberdaq-monitor.py                       # localhost:6510
    saberdaq-monitor.py --config cfg/NaI_gui.toml   # host/port from [module.graphics]
    saberdaq-monitor.py --host daqpc --port 6510
    saberdaq-monitor.py --save monitor.png --duration 10   # headless snapshot
"""

import argparse
import collections
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np                                          # noqa: E402

from saberview.pulse import analyze                         # noqa: E402
from saberview.stream import LiveClient                     # noqa: E402


def stream_address(args):
    """Host and port from the commandline, or from [module.graphics] of a TOML config."""
    host, port = args.host, args.port
    if args.config:
        try:
            import tomllib
        except ModuleNotFoundError:     # Python < 3.11
            import tomli as tomllib
        with open(args.config, "rb") as f:
            cfg = tomllib.load(f)

        # the module named --module, else the first module with fcn = "SaberGraphics"
        mods = cfg.get("module", {})
        g = mods.get(args.module) or next(
            (m for m in mods.values()
             if isinstance(m, dict) and m.get("fcn") == "SaberGraphics"),
            {})

        # command line values take precedence; with a wildcard bind address the module
        # listens on all interfaces, so localhost is used
        port = port or g.get("port")
        bind = g.get("bind")
        if host is None and bind and bind not in ("0.0.0.0", ""):
            host = bind
    return host or "localhost", int(port or 6510)


class Monitor:
    """The matplotlib window: latest waveform on top, amplitude and integral histograms below.

    consume() takes the events received by the LiveClient and fills the histograms (every
    event is analyzed with saberview.pulse.analyze); draw() updates the plots.
    """

    MAX_VALUES = 200000     # per channel, for the histograms

    def __init__(self, client, args):
        import matplotlib.pyplot as plt
        from matplotlib.ticker import MaxNLocator

        self.plt = plt
        self.MaxNLocator = MaxNLocator
        self.client = client
        self.args = args
        self.keys = []                  # (board, channel) seen so far
        self.sel = 0                    # index in self.keys of the channel shown
        self.paused = False
        self.log = False
        self.amplitudes = collections.defaultdict(list)     # (board, channel) -> values
        self.integrals = collections.defaultdict(list)
        self.rate_hist = collections.deque()    # receive times of the events of the last 10 s
        self.last_event = None                  # event shown (not updated while paused)
        self.last_info = None

        # layout: waveform across the top, two histograms below
        self.fig = plt.figure(figsize=(11, 7.5))
        self.fig.canvas.manager.set_window_title("saberdaq monitor")
        grid = self.fig.add_gridspec(2, 2, height_ratios=[1.6, 1], hspace=0.35, wspace=0.25,
                                     left=0.07, right=0.97, top=0.92, bottom=0.12)
        self.ax_wf = self.fig.add_subplot(grid[0, :])
        self.ax_amp = self.fig.add_subplot(grid[1, 0])
        self.ax_int = self.fig.add_subplot(grid[1, 1])

        # waveform plot: the line and the baseline are updated in place, the region re-created
        self.line, = self.ax_wf.plot([], [], lw=1, color="tab:blue", label="waveform")
        self.base_line = self.ax_wf.axhline(np.nan, color="gray", ls="--", lw=1,
                                            label="baseline")
        self.region = None
        self.ax_wf.set_xlabel("time [µs]")
        self.ax_wf.set_ylabel("ADC counts")
        self.ax_wf.grid(alpha=0.3)
        self.ax_wf.legend(loc="upper right", fontsize=8)

        self.status = self.fig.text(0.07, 0.965, "", fontsize=10, va="center")
        self.fig.text(0.07, 0.03,
                      "keys: c/C channel   b/B board   space pause   r reset   l log   "
                      "s save   q quit",
                      fontsize=8, color="gray")
        self.fig.canvas.mpl_connect("key_press_event", self.on_key)

    # ---- data -------------------------------------------------------------------------

    def consume(self):
        """Takes in the events received since the last call and fills the histograms."""
        events = self.client.drain()
        now = time.monotonic()
        for ev in events:
            self.rate_hist.append(now)
            for w in ev.waveforms:
                key = (w.board, w.channel)
                if key not in self.keys:
                    shown = self.current_key()
                    self.keys.append(key)
                    self.keys.sort()
                    if shown is not None:
                        self.sel = self.keys.index(shown)   # keep showing the same channel

                # only waveforms with a pulse go into the histograms
                info = analyze(w.samples, w.sampling_ns, w.pre_trigger, w.polarity)
                if info.found:
                    for store, value in ((self.amplitudes, info.amplitude),
                                         (self.integrals, info.integral)):
                        values = store[key]
                        values.append(value)
                        if len(values) > self.MAX_VALUES:
                            del values[:len(values) // 2]       # forget the older half

        while self.rate_hist and now - self.rate_hist[0] > 10:
            self.rate_hist.popleft()
        if events and not self.paused:
            self.last_event = events[-1]

    # ---- drawing ----------------------------------------------------------------------

    def current_key(self):
        """(board, channel) of the channel shown, or None before the first event."""
        if not self.keys:
            return None
        self.sel %= len(self.keys)
        return self.keys[self.sel]

    def draw(self):
        """Updates the status line, the waveform plot and the histograms."""
        key = self.current_key()

        # status line: rate of events received over (at most) the last 10 s
        span = min(10.0, time.monotonic() - self.rate_hist[0]) if len(self.rate_hist) > 1 else 0
        rate = (len(self.rate_hist) - 1) / span if span > 0 else 0.0
        state = "PAUSED  " if self.paused else ""
        self.status.set_text(f"{state}{self.client.status}   |   "
                             f"{self.client.received} events received, "
                             f"{rate:.1f} /s shown")
        if key is None or self.last_event is None:
            return

        # waveform of the selected channel in the last event, with baseline and pulse region
        w = self.last_event.get(*key)
        if w is not None:
            info = analyze(w.samples, w.sampling_ns, w.pre_trigger, w.polarity)
            t = w.times_ns() / 1000.0
            self.line.set_data(t, w.samples)
            self.base_line.set_ydata([info.baseline, info.baseline])
            if self.region is not None:
                self.region.remove()
                self.region = None
            if info.found:
                dt = w.sampling_ns / 1000.0
                self.region = self.ax_wf.axvspan(info.start * dt, info.end * dt,
                                                 color="tab:orange", alpha=0.15)

            self.ax_wf.set_xlim(t[0], t[-1])
            lo, hi = int(w.samples.min()), int(w.samples.max())
            pad = max(5, 0.08 * (hi - lo))
            self.ax_wf.set_ylim(lo - pad, hi + pad)
            pulse = f"amplitude {info.amplitude:.0f}, integral {info.integral:.4g} ADC·ns" \
                if info.found else "no pulse above threshold"
            self.ax_wf.set_title(f"{w.name} - event {self.last_event.index}   ({pulse})",
                                 fontsize=10)

        # histograms of the selected channel
        for ax, values, xlabel in ((self.ax_amp, self.amplitudes[key], "amplitude [ADC counts]"),
                                   (self.ax_int, self.integrals[key], "integral [ADC·ns]")):
            ax.clear()
            if values:
                v = np.asarray(values)
                # x range up to the 99.5th percentile, so that a few outliers do not squash it
                hi = np.percentile(v, 99.5) * 1.1 if len(v) > 20 else v.max() * 1.1
                ax.hist(v, bins=100, range=(0, max(hi, 1)), histtype="stepfilled", alpha=0.7,
                        color="tab:blue")
            ax.set_xlabel(xlabel)
            ax.set_ylabel("events")
            ax.set_yscale("log" if self.log else "linear")
            if not self.log:
                ax.yaxis.set_major_locator(self.MaxNLocator(integer=True))
            ax.set_title(f"{len(values)} pulses", fontsize=9)
            ax.grid(alpha=0.3)

    def update(self, _frame=None):
        """FuncAnimation callback: consume and draw (returns no artists: no blitting)."""
        self.consume()
        self.draw()
        return []

    # ---- interaction ------------------------------------------------------------------

    def on_key(self, event):
        """Key presses in the window (see the module docstring)."""
        k = event.key
        if k in ("c", "C") and self.keys:
            self.sel += 1 if k == "c" else -1
        elif k in ("b", "B") and self.keys:
            # first channel of the next / previous board
            boards = sorted({b for b, _ in self.keys})
            cur = self.keys[self.sel % len(self.keys)][0]
            nb = boards[(boards.index(cur) + (1 if k == "b" else -1)) % len(boards)]
            self.sel = next(i for i, key in enumerate(self.keys) if key[0] == nb)
        elif k == " ":
            self.paused = not self.paused
        elif k == "r":
            self.amplitudes.clear()
            self.integrals.clear()
        elif k == "l":
            self.log = not self.log
        elif k == "s":
            name = time.strftime("saberdaq-monitor-%Y%m%d-%H%M%S.png")
            self.fig.savefig(name, dpi=110)
            print("saved", name)
        else:
            return

        self.draw()
        self.fig.canvas.draw_idle()


def main():
    """Parses the command line and runs the monitor window (or a headless --save)."""
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config",
                    help="polaris TOML config; host/port are taken from the SaberGraphics module")
    ap.add_argument("--module", default="graphics",
                    help="name of the SaberGraphics module in the config")
    ap.add_argument("--host", help="host running polaris (default: localhost)")
    ap.add_argument("--port", type=int, help="port of the SaberGraphics module (default: 6510)")
    ap.add_argument("--interval", type=int, default=200, help="redraw period in ms")
    ap.add_argument("--channel", help="initial channel as board:channel, e.g. 0:1")
    ap.add_argument("--save", metavar="FILE",
                    help="collect for --duration seconds, save a PNG and exit")
    ap.add_argument("--duration", type=float, default=10.0,
                    help="seconds to collect before --save")
    args = ap.parse_args()

    if args.save:
        import matplotlib
        matplotlib.use("Agg")       # headless: no window
    import matplotlib.pyplot as plt
    from matplotlib.animation import FuncAnimation

    host, port = stream_address(args)
    client = LiveClient(host, port)
    client.start()
    mon = Monitor(client, args)

    # initial channel: wait up to 5 s for an event that has it
    if args.channel:
        b, c = (int(x) for x in args.channel.split(":"))
        deadline = time.monotonic() + 5
        while (b, c) not in mon.keys and time.monotonic() < deadline:
            mon.consume()
            time.sleep(0.1)
        if (b, c) in mon.keys:
            mon.sel = mon.keys.index((b, c))

    try:
        if args.save:
            # headless: collect for args.duration seconds, then draw once and save
            end = time.monotonic() + args.duration
            while time.monotonic() < end:
                mon.consume()
                time.sleep(0.05)
            mon.draw()
            mon.fig.savefig(args.save, dpi=100)
            print(f"saved {args.save}: {client.received} events received ({client.status})")
        else:
            # keep a reference to the animation, or it is garbage collected and stops
            _anim = FuncAnimation(mon.fig, mon.update, interval=args.interval,
                                  cache_frame_data=False)
            plt.show()
    except KeyboardInterrupt:
        pass
    finally:
        client.stop()


if __name__ == "__main__":
    main()
