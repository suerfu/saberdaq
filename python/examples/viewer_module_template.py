"""Template for your own analysis modules of saberdaq-viewer.py.

Copy this file to ~/.config/saberdaq/viewer-modules/ (loaded at every start), or load it with
    saberdaq-viewer.py --modules path/to/this_file.py
or from the viewer's Analysis > Load Module File... menu. After editing, Analysis > Reload
Modules (Ctrl+R) re-reads it without restarting. Every class derived from PulseFinder or
Overlay is a module; classes whose name starts with "_" are skipped (use that for helpers).

What a module gets (ctx, a saberview.plugin.Context):
    ctx.samples        ADC counts (numpy array)        ctx.dt           sampling period [ns]
    ctx.n              number of samples                ctx.pre_trigger  samples before the trigger (or None)
    ctx.waveform       the Waveform (board, channel, label, polarity, threshold, ...)
    ctx.event          the Event (index, timestamp, boards: counter, trigger time tag)
    ctx.pulse          PulseInfo of the active pulse finder: baseline, baseline_rms, polarity,
                       start/end (pulse region, samples), amplitude, peak_time [ns], integral,
                       signal (= polarity * (samples - baseline), pulse positive), cumulative ...
    ctx.results        {overlay name: result} of the overlays that ran before this one
For drawing, convert to plot coordinates (they depend on the display options: µs/ns, baseline
subtracted, log pulse height):
    ctx.time(ns)       x coordinate             ctx.t()          x of every sample
    ctx.y_raw(adc)     y of an ADC value        ctx.y_signal(s)  y of a value in "signal" units
Parameters: list them in `params`; read them as self.p.<name>. They appear in the Analysis tab,
are kept between sessions, and can be set from the command line:
    --set "trapezoid filter.tau_ns=230"
"""

import numpy as np

from saberview.plugin import Overlay, Param, PulseFinder
from saberview.pulse import build_pulse, estimate_baseline


class TrapezoidFilter(Overlay):
    """Example overlay: trapezoidal shaping filter with pole-zero correction (energy measurement)."""
    name = "trapezoid filter"
    description = ("Trapezoidal filter of the signal after correcting for the exponential decay "
                   "(tau): an exponential pulse of height A becomes a trapezoid of height A.")
    params = [
        Param("tau_ns", 250.0, "decay time of the pulse (0: no correction)", min=0),
        Param("rise_ns", 200.0, "rise time of the trapezoid", min=4),
        Param("flat_ns", 100.0, "flat top", min=0),
    ]

    def compute(self, ctx):
        s = ctx.pulse.signal
        if self.p.tau_ns > 0:       # exponential -> step
            s = s + np.cumsum(s) * ctx.dt / self.p.tau_ns
        k = max(1, int(round(self.p.rise_ns / ctx.dt)))
        m = int(round(self.p.flat_ns / ctx.dt))
        c = np.concatenate([[0.0], np.cumsum(s)])
        n = len(s)
        i = np.arange(n)

        def msum(end):              # sum of the k samples before `end`
            e = np.clip(end, 0, n)
            return c[e] - c[np.clip(end - k, 0, n)]
        trap = (msum(i + 1) - msum(i + 1 - k - m)) / k
        return {"trap": trap, "max": float(trap.max()), "at": float(np.argmax(trap) * ctx.dt)}

    def draw(self, ax, ctx, r):
        y = ctx.y_signal(r["trap"])
        if ctx.log:
            y = np.where(y > 0, y, np.nan)
        ax.plot(ctx.t(), y, color="purple", lw=1.4, label=f"trapezoid (max {r['max']:.1f})")

    def info(self, ctx, r):
        return [f"max      {r['max']:.1f} ADC @ {ctx.time(r['at']):.4g} {ctx.tunit}"]


class MedianBaselineFinder(PulseFinder):
    """Example pulse finder: decide the baseline and the region, build_pulse does the rest."""
    name = "median baseline"
    description = ("Baseline = median of the pre-trigger samples (robust against a pulse in the baseline "
                   "window); the region is where the signal stays above a threshold, extended by a margin.")
    params = [
        Param("threshold", 10.0, "ADC counts above the baseline", min=0),
        Param("margin_ns", 100.0, "extend the region by this much on each side", min=0),
    ]

    def compute(self, ctx):
        w = ctx.waveform
        _, rms, nb = estimate_baseline(w.samples, w.pre_trigger)
        base = float(np.median(w.samples[:nb]))
        pol = w.polarity or (1 if w.samples.max() - base >= base - w.samples.min() else -1)
        signal = pol * (w.samples - base)
        above = np.nonzero(signal > self.p.threshold)[0]
        if not len(above):
            return build_pulse(w.samples, ctx.dt, nb, base, rms, pol, self.p.threshold, None, None)
        margin = int(round(self.p.margin_ns / ctx.dt))
        return build_pulse(w.samples, ctx.dt, nb, base, rms, pol, self.p.threshold,
                           above[0] - margin, above[-1] + 1 + margin)
