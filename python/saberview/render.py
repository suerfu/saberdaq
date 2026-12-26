"""Draws one waveform with the pulse analysis and the enabled overlays on a matplotlib figure.

Independent of the window toolkit: the Tk viewer draws on its embedded figure, and --save /
"Save plot" draw on a plain figure with the info panel next to the plot ("report" layout).

Renderer.render() runs the analysis (plugin.run: active pulse finder, then the enabled
overlays), draws the waveform in linear or log mode, lets the overlays draw on top, adds the
running integral on a second y axis and returns the text of the info panel.
"""

import datetime
from dataclasses import dataclass

import numpy as np

from .plugin import Context, run


@dataclass
class Display:
    """Display options chosen in the viewer (View menu / command line)."""

    subtract: bool = False      # subtract the baseline (linear plot)
    integral: bool = True       # running integral on the right axis
    us: bool = True             # time in µs (else ns)
    log: bool = False           # pulse height on a log axis
    legend: bool = True


def fmt(value, unit="", spec=".4g"):
    """value formatted with spec, followed by the unit if given; "—" for None."""
    return "—" if value is None else f"{value:{spec}}{(' ' + unit) if unit else ''}"


class Renderer:
    """Draws waveforms on a matplotlib figure and builds the info panel text.

    fig is any matplotlib Figure (embedded in Tk or off-screen). With report=True the figure
    also holds the info text to the right of the plot (for saved images).
    """

    def __init__(self, fig, registry, display=None, report=False):
        self.fig = fig
        self.registry = registry
        self.display = display or Display()

        if report:      # plot on the left, info text on the right
            self.ax = fig.add_axes([0.06, 0.08, 0.58, 0.84])
            self.text = fig.text(0.70, 0.95, "", family="monospace", fontsize=7.6, va="top")
        else:
            self.ax = fig.add_subplot(111)
            self.text = None

        # second y axis for the running integral, drawn behind the waveform axis
        self.ax2 = self.ax.twinx()
        self.ax2.set_zorder(self.ax.get_zorder() - 1)   # waveform on top of the integral
        self.ax.patch.set_visible(False)

        self.ctx = None         # Context of the waveform shown, None if nothing is shown
        self.errors = {}        # {overlay name: error text} of the last render()

    def clear(self, message=""):
        """Empties the plot, optionally showing a message in its middle."""
        self.ax.clear()
        self.ax2.clear()
        self.ax2.set_visible(False)
        self.ax.patch.set_visible(False)
        self.ax.set_xticks([])
        self.ax.set_yticks([])
        if message:
            self.ax.text(0.5, 0.5, message, transform=self.ax.transAxes,
                         ha="center", va="center", color="0.4", fontsize=12)
        if self.text is not None:
            self.text.set_text("")
        self.ctx = None

    # ---- drawing ------------------------------------------------------------------------

    def render(self, source, k, event, key):
        """Draws channel `key` = (board, channel) of event k of source. Returns the info text."""
        d = self.display
        w = event.get(*key)
        ctx = Context(waveform=w, event=event, scale=1e-3 if d.us else 1.0,
                      tunit="µs" if d.us else "ns", log=d.log)

        ax, ax2 = self.ax, self.ax2
        ax.clear()                      # also resets the y scale to linear
        ax2.clear()
        ax.patch.set_visible(False)     # clear() restores it; it would hide the integral axis

        # analysis: an error of the finder leaves nothing to draw
        try:
            self.errors = run(self.registry, ctx)
        except Exception as e:
            self.errors = {}
            self.clear(f"pulse finder '{self.registry.finder_name}' failed:\n"
                       f"{type(e).__name__}: {e}")
            self.ctx = None
            return f"pulse finder '{self.registry.finder_name}' failed:\n{type(e).__name__}: {e}"

        p = ctx.pulse
        ctx.offset = p.baseline if d.subtract else 0.0
        self.ctx = ctx
        t = ctx.t()

        # the waveform and the finder's results
        if d.log:
            self.draw_log(ctx, t)
        else:
            self.draw_linear(ctx, t)

        # the overlays; n_lines marks where their lines start in ax.lines
        n_lines = len(ax.lines)
        for m in self.registry.overlays():
            if m.name in ctx.results:
                try:
                    m.draw(ax, ctx, ctx.results[m.name])
                except Exception as e:
                    self.errors[m.name] = f"draw: {type(e).__name__}: {e}"

        # y limits
        if d.log:   # overlays may have changed the limits
            ax.set_ylim(0.5, max(p.amplitude, p.threshold, 1.0) * 2.0)
        else:       # make room for lines drawn by the overlays
            ys = [np.asarray(line.get_ydata(), dtype=np.float64)
                  for line in ax.lines[n_lines:]
                  if line.get_transform() is ax.transData]      # not axvline etc.
            ys = np.concatenate([y[np.isfinite(y)] for y in ys]) if ys else np.array([])
            if len(ys):
                lo, hi = ax.get_ylim()
                if ys.min() < lo or ys.max() > hi:
                    lo, hi = min(lo, ys.min()), max(hi, ys.max())
                    pad = 0.05 * (hi - lo)
                    ax.set_ylim(lo - pad, hi + pad)

        ax.set_xlim(t[0], t[-1])
        ax.set_xlabel(f"time [{ctx.tunit}]")
        ax.grid(alpha=0.3, which="both" if d.log else "major")

        # running integral on the right axis; its line joins the legend of the main axis
        handles, labels = ax.get_legend_handles_labels()
        if d.integral:
            line, = ax2.plot(t, p.cumulative, color="tab:orange", lw=1.6,
                             label="running integral")
            if p.found:
                # the integral at the end of the pulse region
                ax2.axhline(p.cumulative[p.end - 1], color="tab:orange", ls=":", lw=0.8)
            span = np.ptp(p.cumulative) or 1.0
            ax2.set_ylim(min(0, p.cumulative.min()) - 0.05 * span,
                         max(0, p.cumulative.max()) + 0.08 * span)
            ax2.set_ylabel("running integral [ADC·ns]", color="tab:orange")
            ax2.yaxis.set_label_position("right")       # clear() moves it to the left
            ax2.tick_params(axis="y", colors="tab:orange")
            handles.append(line)
            labels.append(line.get_label())
            ax2.set_visible(True)
        else:
            ax2.set_visible(False)

        if d.legend:
            ax.legend(handles, labels, loc="upper right" if d.log else "lower right",
                      fontsize=7.5, framealpha=0.85)

        ax.set_title(f"event {event.index}  —  {w.name}", fontsize=11)
        info = self.info_text(source, k)
        if self.text is not None:
            self.text.set_text(info)
        return info

    def draw_common(self, ctx):
        """Trigger position, baseline window and pulse region (vertical marks)."""
        ax, p, w = self.ax, ctx.pulse, ctx.waveform
        x = lambda i: ctx.time(i * ctx.dt)    # noqa: E731   sample index -> x coordinate

        ax.axvspan(0, x(p.baseline_end), color="tab:green", alpha=0.06, lw=0,
                   label="baseline window")
        if w.pre_trigger:
            ax.axvline(x(w.pre_trigger), color="tab:purple", ls=":", lw=1.2, label="trigger")
        if p.start is not None:
            ax.axvspan(x(p.start), x(p.end), color="tab:orange",
                       alpha=0.13 if p.found else 0.06, lw=0,
                       label="pulse region" + ("" if p.found else " (below threshold)"))

    def draw_linear(self, ctx, t):
        """ADC counts (minus ctx.offset) with baseline, thresholds and the raw max / min."""
        ax, p, w = self.ax, ctx.pulse, ctx.waveform
        off = ctx.offset
        y = w.samples - off

        # baseline band and line, then the vertical marks
        ax.axhspan(p.baseline - p.threshold - off, p.baseline + p.threshold - off,
                   color="0.85", alpha=0.6, lw=0,
                   label=f"baseline ± pulse threshold ({p.threshold:.1f})")
        ax.axhline(p.baseline - off, color="0.45", ls="--", lw=1)
        self.draw_common(ctx)
        if w.threshold is not None and not self.display.subtract:
            ax.axhline(w.threshold, color="tab:purple", ls="-.", lw=0.8, alpha=0.6,
                       label="trigger threshold")

        ax.plot(t, y, color="tab:blue", lw=1.0, label="waveform", zorder=3)

        # mark and label the largest and the smallest sample
        for value, at, marker, color, va, text in (
                (p.raw_max, p.raw_max_time, "^", "tab:red", "bottom", "max"),
                (p.raw_min, p.raw_min_time, "v", "navy", "top", "min")):
            ax.plot(ctx.time(at), value - off, marker=marker, color=color, ms=8, ls="none",
                    zorder=4)
            ax.annotate(f"{text} {value} @ {ctx.time(at):.4g} {ctx.tunit}",
                        (ctx.time(at), value - off),
                        textcoords="offset points", xytext=(8, 6 if va == "bottom" else -6),
                        va=va, fontsize=8, color=color)

        lo, hi = float(np.min(y)), float(np.max(y))
        pad = max(4.0, 0.12 * (hi - lo))
        ax.set_ylim(lo - pad, hi + pad)
        ax.set_ylabel("ADC counts" + (" − baseline" if self.display.subtract else ""))

    def draw_log(self, ctx, t):
        """Pulse height = polarity x (samples - baseline) on a log axis.

        Samples at or below the baseline (height <= 0) cannot be shown and leave gaps.
        """
        ax, p, w = self.ax, ctx.pulse, ctx.waveform
        shown = np.where(p.signal > 0, p.signal, np.nan)

        # vertical marks, then thresholds as horizontal lines in pulse height units
        self.draw_common(ctx)
        ax.axhline(p.threshold, color="0.45", ls="--", lw=1,
                   label=f"pulse threshold ({p.threshold:.1f})")
        ax.axhline(p.baseline_rms, color="0.6", ls=":", lw=1,
                   label=f"baseline rms ({p.baseline_rms:.2f})")
        if w.threshold is not None:
            trig = p.polarity * (w.threshold - p.baseline)
            if trig > 0:
                ax.axhline(trig, color="tab:purple", ls="-.", lw=0.8, alpha=0.6,
                           label=f"trigger threshold ({trig:.1f})")

        ax.plot(t, shown, color="tab:blue", lw=1.0, label="pulse height", zorder=3)
        if p.amplitude > 0:
            at = ctx.time(p.peak_time)
            ax.plot(at, p.amplitude, marker="^", color="tab:red", ms=8, ls="none", zorder=4)
            ax.annotate(f"peak {p.amplitude:.1f} @ {at:.4g} {ctx.tunit}", (at, p.amplitude),
                        textcoords="offset points", xytext=(8, 6), va="bottom", fontsize=8,
                        color="tab:red")

        ax.set_yscale("log")
        ax.set_ylabel("pulse height [ADC counts above baseline]")

    # ---- info panel ---------------------------------------------------------------------

    def info_text(self, source, k):
        """Text of the info panel for the waveform last rendered ("" if there is none).

        Event and channel information, the results of the pulse finder, then a section for
        every enabled overlay (with its errors, if any).
        """
        ctx = self.ctx
        if ctx is None:
            return ""

        w, p, e = ctx.waveform, ctx.pulse, ctx.event
        bd = e.boards.get(w.board, {})
        ttt = bd.get("trigger_time_tag")
        when = datetime.datetime.fromtimestamp(e.timestamp).strftime("%Y-%m-%d %H:%M:%S") \
            if e.timestamp else "—"

        # T: a time in ns as text in the display unit
        T = lambda ns: fmt(None if ns is None else ctx.time(ns), ctx.tunit)   # noqa: E731
        pol = ("negative" if p.polarity < 0 else "positive") + (
            " (detected)" if w.polarity is None else
            " (trigger setting)" if w.polarity == p.polarity else
            " (differs from trigger setting)")

        lines = [
            source.describe(),
            "",
            f"event      {e.index}",
            f"counter    {fmt(bd.get('counter'), spec='')}",
            # the trigger time tag counts 8 ns ticks
            f"trig. tag  {fmt(ttt, spec='')}"
            + (f"  ({ttt * 8e-6:.3f} ms)" if ttt is not None else ""),
            f"time       {when}",
            *source.rate_lines(k),
            f"channel    board {w.board}, ch {w.channel}"
            + (f'  "{w.label}"' if w.label else ""),
            f"samples    {len(w.samples)} x {w.sampling_ns:g} ns" +
            (f", pre-trigger {w.pre_trigger}" if w.pre_trigger else ""),
            "",
            "baseline",
            f"  mean     {p.baseline:.2f}   rms {p.baseline_rms:.2f}",
            f"  window   0 - {T(p.baseline_end * w.sampling_ns)}"
            + ("" if p.baseline_source == "head" else
               f"  (signal in it: used the {p.baseline_source})"),
            f"  polarity {pol}",
            "",
            "extremes (raw ADC)",
            f"  max      {p.raw_max} @ {T(p.raw_max_time)}",
            f"  min      {p.raw_min} @ {T(p.raw_min_time)}",
            f"  range    {p.raw_max - p.raw_min}",
            "",
            f"pulse [{self.registry.finder_name}]"
            + ("" if p.found else "  (none above threshold)"),
            f"  amplitude {p.amplitude:.1f} ADC  @ {T(p.peak_time)}",
            f"  region   {T(p.start_time(w.sampling_ns))} - {T(p.end_time(w.sampling_ns))}",
            f"  integral {p.integral:.5g} ADC·ns",
            f"  total    {p.total_integral:.5g} ADC·ns (after baseline)",
            f"  rise     {fmt(p.rise_time, 'ns', '.3g')} (10-90%)",
            f"  fall     {fmt(p.fall_time, 'ns', '.3g')} (90-10%)",
            f"  mean t   {fmt(p.mean_time, 'ns', '.3g')} (from start)",
            f"  saturated {'YES' if p.saturated else 'no'}",
        ]

        # quantities particular to the pulse finder (PulseInfo.extra)
        for name, value in p.extra.items():
            text = f"{value:.5g}" if isinstance(value, (int, float)) else str(value)
            lines.append(f"  {name} {text}")

        # one section per enabled overlay
        for m in self.registry.overlays():
            lines += ["", m.name]
            if m.name in self.errors:
                lines.append(f"  ERROR {self.errors[m.name]}")
            if m.name in ctx.results:
                try:
                    lines += ["  " + s for s in m.info(ctx, ctx.results[m.name])]
                except Exception as ex:
                    lines.append(f"  ERROR info: {type(ex).__name__}: {ex}")

        return "\n".join(lines)


def save_report(path, source, k, event, key, registry, display, dpi=100):
    """Saves the plot and the info panel side by side as an image, without a window.

    Returns the Renderer used (its ctx holds the analysis of the waveform).
    """
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    fig = Figure(figsize=(13.5, 8))
    FigureCanvasAgg(fig)
    r = Renderer(fig, registry, display, report=True)
    r.render(source, k, event, key)
    fig.savefig(path, dpi=dpi)
    return r
