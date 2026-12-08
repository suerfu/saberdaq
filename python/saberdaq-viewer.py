#!/usr/bin/env python3
"""Interactive event viewer for saberdaq.

Shows one waveform at a time with
  * baseline, pulse-finding threshold, trigger position and the pulse region,
  * maximum and minimum markers with their values,
  * the running integral of the pulse as a separate line on its own (right) y axis,
  * a panel with event information and pulse quantities (baseline and RMS, max/min,
    amplitude, integral, rise/fall time, mean time, saturation, ...),
  * the trigger rate, from the board's event counter and trigger time tag (so it counts
    every trigger, also those the live stream does not send), averaged over --rate-window s.

The pulse height (signal above the baseline, in the direction of the pulse) can be shown on a
logarithmic y axis, to see small pulses and the tail of large ones in the same plot.

Data come from an HDF5 file written by SaberHDF5Recorder, or live from the SaberGraphics
module of a running DAQ (--live).

Keys:  right / n   next event          left / p   previous event
       up / down   previous / next channel
       home / end  first / last event  (file)    f  follow new events (live)
       b  toggle baseline subtraction  i  toggle integral   t  µs / ns
       l  log pulse height             s  save PNG

usage:
    saberdaq-viewer.py run.hdf5
    saberdaq-viewer.py run.hdf5 --event 120 --channel 0:1
    saberdaq-viewer.py --live                    # localhost:6510
    saberdaq-viewer.py --live daqpc:6510
    saberdaq-viewer.py --live --log              # pulse height on a log scale
    saberdaq-viewer.py run.hdf5 --event 5 --save event5.png   # no window
"""

import argparse
import collections
import datetime
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np                                      # noqa: E402

from saberview.pulse import analyze                     # noqa: E402
from saberview.rate import TriggerRate, board_timing, format_rate   # noqa: E402


# ---------------------------------------------------------------------------------------
# Event sources
# ---------------------------------------------------------------------------------------

class FileSource:
    live = False

    def __init__(self, path):
        from saberview.h5file import H5EventFile
        self.h5 = H5EventFile(path)
        self.name = os.path.basename(path)

    def __len__(self):
        return len(self.h5)

    def get(self, k):
        return self.h5[k]

    def describe(self):
        return f"{self.name} ({len(self)} events)"

    def rate_lines(self, k, span=50):
        """Trigger rate around event k, from up to `span` events before and after it."""
        lo, hi = max(0, k - span), min(len(self) - 1, k + span)
        r = TriggerRate(window=float("inf"))
        try:
            for i in range(lo, hi + 1):
                counter, ttt, ts = self.h5.timing(i)
                r.add(counter, ttt, ts, i)
        except (KeyError, IndexError, TypeError, ValueError):
            return ["trig. rate —"]
        if r.rate() is None:
            return ["trig. rate —"]
        return [f"trig. rate {format_rate(r.rate())}  (events {lo}-{hi}, {r.span():.3g} s)"]


class LiveSource:
    """Keeps the last events received from SaberGraphics so they can be browsed."""
    live = True

    def __init__(self, host, port, history=500, rate_window=5.0):
        from saberview.stream import LiveClient
        self.client = LiveClient(host, port, maxlen=history)
        self.client.start()
        self.history = collections.deque(maxlen=history)
        self.address = f"{host}:{port}"
        self.rate = TriggerRate(window=rate_window)
        self.rate_window = rate_window
        self.arrivals = collections.deque()     # (arrival time, event index) of recent events

    def refresh(self):
        events = self.client.drain()
        for ev in events:
            counter, ttt = board_timing(ev)
            self.rate.add(counter, ttt, ev.arrival, ev.index)
            self.arrivals.append((ev.arrival, ev.index))
        now = time.monotonic()
        while self.arrivals and now - self.arrivals[0][0] > self.rate_window:
            self.arrivals.popleft()
        self.history.extend(events)

    def rate_lines(self, k=None):
        """Trigger rate (from the board) and the rate of events received by the viewer."""
        now = time.monotonic()
        last = self.history[-1].arrival if self.history else None
        idle = None if last is None else now - last
        r = self.rate.rate()
        if r is not None:
            text = f"trig. rate {format_rate(r)}  (last {self.rate.span():.2g} s)"
        elif len(self.arrivals) >= 2 and self.arrivals[-1][0] > self.arrivals[0][0]:
            # no counter / time tag in the stream: estimate from the event numbers
            (t0, i0), (t1, i1) = self.arrivals[0], self.arrivals[-1]
            text = f"trig. rate ~{format_rate((i1 - i0) / (t1 - t0))}  (from event numbers)"
        else:
            text = "trig. rate —"
        if idle is not None and idle > 3:
            text += f"  [no event for {idle:.0f} s]"
        shown = len(self.arrivals) / self.rate_window
        return [text, f"received   {format_rate(shown)}  (events sent to the viewer)"]

    def __len__(self):
        return len(self.history)

    def get(self, k):
        return self.history[k]

    def wait_first(self, timeout):
        self.client.wait_for_event(0, timeout)
        self.refresh()

    def describe(self):
        return f"live {self.address} ({self.client.status}, {self.client.received} received)"


# ---------------------------------------------------------------------------------------
# Viewer
# ---------------------------------------------------------------------------------------

def fmt(value, unit="", spec=".4g"):
    return "—" if value is None else f"{value:{spec}}{(' ' + unit) if unit else ''}"


class Viewer:

    def __init__(self, source, args):
        import matplotlib.pyplot as plt
        from matplotlib.widgets import Button, CheckButtons, RadioButtons, TextBox

        self.plt = plt
        self.src = source
        self.args = args
        self.k = 0
        self.event = None
        self.keys = []
        self.sel = 0
        self.subtract = False
        self.show_integral = True
        self.use_us = True
        self.follow = False
        self.shown = None
        self.log = bool(args.log)

        self.fig = plt.figure(figsize=(13.5, 8))
        self.fig.canvas.manager.set_window_title("saberdaq event viewer")

        self.ax = self.fig.add_axes([0.06, 0.17, 0.58, 0.75])
        self.ax2 = self.ax.twinx()
        self.ax2.set_zorder(self.ax.get_zorder() - 1)   # waveform on top of the integral
        self.ax.patch.set_visible(False)

        self.info = self.fig.text(0.715, 0.95, "", family="monospace", fontsize=8.2, va="top")

        # controls
        self.b_prev = Button(self.fig.add_axes([0.06, 0.04, 0.08, 0.055]), "◀ prev")
        self.b_next = Button(self.fig.add_axes([0.15, 0.04, 0.08, 0.055]), "next ▶")
        self.box = TextBox(self.fig.add_axes([0.31, 0.04, 0.08, 0.055]),
                           "recent " if source.live else "event ", initial="0")
        self.count = self.fig.text(0.40, 0.067, "", va="center", fontsize=9)
        self.b_prev.on_clicked(lambda _e: self.step(-1))
        self.b_next.on_clicked(lambda _e: self.step(+1))
        self.box.on_submit(self.goto)
        if source.live:
            self.b_latest = Button(self.fig.add_axes([0.50, 0.04, 0.08, 0.055]), "latest")
            self.b_latest.on_clicked(lambda _e: self.latest())

        options = ["subtract baseline", "show integral", "time in µs", "log pulse height"] + \
            (["follow live"] if source.live else [])
        states = [self.subtract, self.show_integral, self.use_us, self.log] + ([self.follow] if source.live else [])
        self.checks = CheckButtons(self.fig.add_axes([0.715, 0.205, 0.2, 0.025 * len(options) + 0.02]),
                                   options, states)
        self.checks.on_clicked(self.on_check)

        self.radio_ax = None
        self.radio = None
        self.RadioButtons = RadioButtons

        self.fig.canvas.mpl_connect("key_press_event", self.on_key)
        if source.live:
            self.timer = self.fig.canvas.new_timer(interval=500)
            self.timer.add_callback(self.poll_live)
            self.timer.start()

    # ---- navigation ---------------------------------------------------------------------

    def load(self, k):
        if self.src.live:
            self.src.refresh()
        n = len(self.src)
        if n == 0:
            self.info.set_text(f"{self.src.describe()}\n\nno events yet")
            self.fig.canvas.draw_idle()
            return
        self.k = max(0, min(k, n - 1))
        self.event = self.src.get(self.k)
        keys = self.event.keys()
        if keys != self.keys:
            current = self.keys[self.sel] if self.keys and self.sel < len(self.keys) else None
            self.keys = keys
            self.sel = keys.index(current) if current in keys else 0
            self.build_radio()
        self.draw()

    def step(self, d):
        if self.src.live and d > 0 and self.k >= len(self.src) - 1:
            # at the newest event: wait briefly for the next one
            self.src.client.wait_for_event(self.src.client.received, timeout=2.0)
        self.load(self.k + d)

    def latest(self):
        self.src.refresh()
        self.load(len(self.src) - 1)

    def goto(self, text):
        try:
            self.load(int(text))
        except ValueError:
            pass

    def poll_live(self):
        if self.follow:
            self.latest()
        else:
            self.src.refresh()
            self.update_count()
            if self.event is not None and self.keys:
                self.info.set_text(self.info_text())    # keep the trigger rate up to date
            self.fig.canvas.draw_idle()

    # ---- widgets ------------------------------------------------------------------------

    def build_radio(self):
        if self.radio_ax is not None:
            self.radio_ax.remove()
        labels = []
        for b, c in self.keys:
            w = self.event.get(b, c)
            labels.append(f"b{b} ch{c}" + (f"  {w.label}" if w.label else ""))
        h = min(0.03 * len(labels) + 0.02, 0.15)
        self.radio_ax = self.fig.add_axes([0.715, 0.03, 0.27, h])
        self.radio_ax.set_title("channel", fontsize=9, loc="left")
        self.radio = self.RadioButtons(self.radio_ax, labels, active=self.sel)
        self.radio.on_clicked(lambda label: self.select(labels.index(label)))

    def select(self, i):
        self.sel = i % len(self.keys)
        if self.radio is not None and self.radio.value_selected != self.radio.labels[self.sel].get_text():
            self.radio.set_active(self.sel)     # calls select again; harmless
        self.draw()

    def on_check(self, label):
        if label == "subtract baseline":
            self.subtract = not self.subtract
        elif label == "show integral":
            self.show_integral = not self.show_integral
        elif label == "time in µs":
            self.use_us = not self.use_us
        elif label == "log pulse height":
            self.log = not self.log
        elif label == "follow live":
            self.follow = not self.follow
        self.draw()

    def toggle(self, label):
        options = [t.get_text() for t in self.checks.labels]
        if label in options:
            self.checks.set_active(options.index(label))    # triggers on_check

    def on_key(self, e):
        if e.inaxes is self.box.ax:
            return
        k = e.key
        if k in ("right", "n"):
            self.step(+1)
        elif k in ("left", "p"):
            self.step(-1)
        elif k == "down" and self.keys:
            self.select(self.sel + 1)
        elif k == "up" and self.keys:
            self.select(self.sel - 1)
        elif k == "home":
            self.load(0)
        elif k == "end":
            self.latest() if self.src.live else self.load(len(self.src) - 1)
        elif k == "b":
            self.toggle("subtract baseline")
        elif k == "i":
            self.toggle("show integral")
        elif k == "t":
            self.toggle("time in µs")
        elif k == "l":
            self.toggle("log pulse height")
        elif k == "f" and self.src.live:
            self.toggle("follow live")
        elif k == "s":
            name = f"saberdaq-event-{self.event.index if self.event else 0}.png"
            self.fig.savefig(name, dpi=110)
            print("saved", name)

    def update_count(self):
        n = len(self.src)
        self.count.set_text(f"of {n - 1}" if n else "")

    # ---- drawing ------------------------------------------------------------------------

    def draw(self):
        if self.event is None or not self.keys:
            return
        b, c = self.keys[self.sel]
        w = self.event.get(b, c)
        p = analyze(w.samples, w.sampling_ns, w.pre_trigger, w.polarity, nsigma=self.args.nsigma)

        scale, tunit = (1e-3, "µs") if self.use_us else (1.0, "ns")
        t = w.times_ns() * scale

        ax, ax2 = self.ax, self.ax2
        ax.clear()                      # also resets the y scale to linear
        ax2.clear()
        ax.patch.set_visible(False)     # clear() restores it; it would hide the integral axis

        if self.log:
            self.draw_log(w, p, t, scale, tunit)
        else:
            self.draw_linear(w, p, t, scale, tunit)
        ax.set_xlim(t[0], t[-1])
        ax.set_xlabel(f"time [{tunit}]")
        ax.grid(alpha=0.3, which="both" if self.log else "major")

        # running integral on the right axis (always linear)
        handles, labels = ax.get_legend_handles_labels()
        if self.show_integral:
            line, = ax2.plot(t, p.cumulative, color="tab:orange", lw=1.6, label="running integral")
            if p.found:
                ax2.axhline(p.cumulative[p.end - 1], color="tab:orange", ls=":", lw=0.8)
            span = np.ptp(p.cumulative) or 1.0
            ax2.set_ylim(min(0, p.cumulative.min()) - 0.05 * span, max(0, p.cumulative.max()) + 0.08 * span)
            ax2.set_ylabel("running integral [ADC·ns]", color="tab:orange")
            ax2.tick_params(axis="y", colors="tab:orange")
            handles.append(line)
            labels.append(line.get_label())
            ax2.set_visible(True)
        else:
            ax2.set_visible(False)
        ax.legend(handles, labels, loc="upper right" if self.log else "lower right", fontsize=7.5,
                  framealpha=0.85)

        ax.set_title(f"event {self.event.index}  —  {w.name}", fontsize=11)
        self.shown = (w, p, scale, tunit)
        self.info.set_text(self.info_text())
        self.box.set_val(str(self.k)) if self.box.text != str(self.k) else None
        self.update_count()
        self.fig.canvas.draw_idle()

    def draw_common(self, w, p, scale):
        """Trigger position, baseline window and pulse region (vertical marks)."""
        ax, dt = self.ax, w.sampling_ns
        ax.axvspan(0, p.baseline_end * dt * scale, color="tab:green", alpha=0.06, lw=0, label="baseline window")
        if w.pre_trigger:
            ax.axvline(w.pre_trigger * dt * scale, color="tab:purple", ls=":", lw=1.2, label="trigger")
        if p.found:
            ax.axvspan(p.start * dt * scale, p.end * dt * scale, color="tab:orange", alpha=0.13, lw=0,
                       label="pulse region")

    def draw_linear(self, w, p, t, scale, tunit):
        ax = self.ax
        off = p.baseline if self.subtract else 0.0
        y = w.samples - off

        # pulse-finding threshold band and baseline
        ax.axhspan(p.baseline - p.threshold - off, p.baseline + p.threshold - off, color="0.85", alpha=0.6,
                   lw=0, label=f"baseline ± pulse threshold ({p.threshold:.1f})")
        ax.axhline(p.baseline - off, color="0.45", ls="--", lw=1)
        self.draw_common(w, p, scale)
        if w.threshold is not None and not self.subtract:
            ax.axhline(w.threshold, color="tab:purple", ls="-.", lw=0.8, alpha=0.6, label="trigger threshold")

        ax.plot(t, y, color="tab:blue", lw=1.0, label="waveform", zorder=3)

        # maximum and minimum
        for value, at, marker, color, va, text in (
                (p.raw_max, p.raw_max_time, "^", "tab:red", "bottom", "max"),
                (p.raw_min, p.raw_min_time, "v", "navy", "top", "min")):
            ax.plot(at * scale, value - off, marker=marker, color=color, ms=8, ls="none", zorder=4)
            ax.annotate(f"{text} {value} @ {at * scale:.4g} {tunit}", (at * scale, value - off),
                        textcoords="offset points", xytext=(8, 6 if va == "bottom" else -6),
                        va=va, fontsize=8, color=color)

        lo, hi = float(np.min(y)), float(np.max(y))
        pad = max(4.0, 0.12 * (hi - lo))
        ax.set_ylim(lo - pad, hi + pad)
        ax.set_ylabel("ADC counts" + (" − baseline" if self.subtract else ""))

    def draw_log(self, w, p, t, scale, tunit):
        """Pulse height = polarity x (samples - baseline) on a log axis; samples at or below the
        baseline (height <= 0) cannot be shown and leave gaps."""
        ax = self.ax
        height = p.polarity * (w.samples.astype(np.float64) - p.baseline)
        shown = np.where(height > 0, height, np.nan)

        self.draw_common(w, p, scale)
        ax.axhline(p.threshold, color="0.45", ls="--", lw=1, label=f"pulse threshold ({p.threshold:.1f})")
        ax.axhline(p.baseline_rms, color="0.6", ls=":", lw=1, label=f"baseline rms ({p.baseline_rms:.2f})")
        if w.threshold is not None:
            trig = p.polarity * (w.threshold - p.baseline)
            if trig > 0:
                ax.axhline(trig, color="tab:purple", ls="-.", lw=0.8, alpha=0.6,
                           label=f"trigger threshold ({trig:.1f})")

        ax.plot(t, shown, color="tab:blue", lw=1.0, label="pulse height", zorder=3)
        if p.amplitude > 0:
            at = p.peak_time * scale
            ax.plot(at, p.amplitude, marker="^", color="tab:red", ms=8, ls="none", zorder=4)
            ax.annotate(f"peak {p.amplitude:.1f} @ {at:.4g} {tunit}", (at, p.amplitude),
                        textcoords="offset points", xytext=(8, 6), va="bottom", fontsize=8, color="tab:red")

        ax.set_yscale("log")
        top = max(p.amplitude, p.threshold, 1.0)
        ax.set_ylim(0.5, top * 2.0)
        ax.set_ylabel("pulse height [ADC counts above baseline]")

    def info_text(self):
        w, p, scale, tunit = self.shown
        bd = self.event.boards.get(w.board, {})
        ttt = bd.get("trigger_time_tag")
        when = datetime.datetime.fromtimestamp(self.event.timestamp).strftime("%Y-%m-%d %H:%M:%S") \
            if self.event.timestamp else "—"
        T = lambda ns: fmt(None if ns is None else ns * scale, tunit)   # noqa: E731
        pol = ("negative" if p.polarity < 0 else "positive") + \
              (" (trigger setting)" if w.polarity is not None else " (detected)")
        lines = [
            self.src.describe(),
            "",
            f"event      {self.event.index}",
            f"counter    {fmt(bd.get('counter'), spec='')}",
            f"trig. tag  {fmt(ttt, spec='')}" + (f"  ({ttt * 8e-6:.3f} ms)" if ttt is not None else ""),
            f"time       {when}",
            *self.src.rate_lines(self.k),
            f"channel    board {w.board}, ch {w.channel}" + (f'  "{w.label}"' if w.label else ""),
            f"samples    {len(w.samples)} x {w.sampling_ns:g} ns" +
            (f", pre-trigger {w.pre_trigger}" if w.pre_trigger else ""),
            "",
            "baseline",
            f"  mean     {p.baseline:.2f}   rms {p.baseline_rms:.2f}",
            f"  window   0 - {T(p.baseline_end * w.sampling_ns)}",
            f"  polarity {pol}",
            "",
            "extremes (raw ADC)",
            f"  max      {p.raw_max} @ {T(p.raw_max_time)}",
            f"  min      {p.raw_min} @ {T(p.raw_min_time)}",
            f"  range    {p.raw_max - p.raw_min}",
            "",
            "pulse" + ("" if p.found else "  (none above threshold)"),
            f"  amplitude {p.amplitude:.1f} ADC  @ {T(p.peak_time)}",
            f"  region   {T(p.start_time(w.sampling_ns))} - {T(p.end_time(w.sampling_ns))}",
            f"  integral {p.integral:.5g} ADC·ns",
            f"  total    {p.total_integral:.5g} ADC·ns (after baseline)",
            f"  rise     {fmt(p.rise_time, 'ns', '.3g')} (10-90%)",
            f"  fall     {fmt(p.fall_time, 'ns', '.3g')} (90-10%)",
            f"  mean t   {fmt(p.mean_time, 'ns', '.3g')} (from start)",
            f"  saturated {'YES' if p.saturated else 'no'}",
        ]
        return "\n".join(lines)


def parse_live(text):
    if not text or text is True:
        return "localhost", 6510
    host, _, port = text.rpartition(":")
    if not host:
        return (port, 6510) if not port.isdigit() else ("localhost", int(port))
    return host, int(port)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", nargs="?", help="HDF5 file written by SaberHDF5Recorder")
    ap.add_argument("--live", nargs="?", const=True, metavar="HOST:PORT",
                    help="show events from a running DAQ (SaberGraphics module), default localhost:6510")
    ap.add_argument("-e", "--event", type=int, default=0, help="event number to show first")
    ap.add_argument("-c", "--channel", help="channel to show first, as board:channel (e.g. 0:1)")
    ap.add_argument("--nsigma", type=float, default=5.0, help="pulse threshold in units of baseline RMS")
    ap.add_argument("--log", action="store_true",
                    help="show the pulse height (signal above baseline) on a logarithmic y axis")
    ap.add_argument("--rate-window", type=float, default=5.0, metavar="S",
                    help="live: average the trigger rate over the last S seconds (default 5)")
    ap.add_argument("--save", metavar="FILE", help="draw the event, save it as PNG and exit")
    args = ap.parse_args()

    if not args.file and not args.live:
        ap.error("give an HDF5 file or --live")

    if args.save:
        import matplotlib
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    if args.live:
        source = LiveSource(*parse_live(args.live), rate_window=args.rate_window)
        source.wait_first(timeout=10 if args.save else 3)
    else:
        source = FileSource(args.file)

    viewer = Viewer(source, args)
    viewer.load(args.event if not source.live else len(source) - 1)
    if args.channel and viewer.keys:
        b, c = (int(x) for x in args.channel.split(":"))
        if (b, c) in viewer.keys:
            viewer.select(viewer.keys.index((b, c)))

    if args.save:
        viewer.fig.savefig(args.save, dpi=100)
        print(f"saved {args.save}")
        if source.live:
            source.client.stop()
        return
    plt.show()
    if source.live:
        source.client.stop()


if __name__ == "__main__":
    main()
