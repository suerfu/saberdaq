"""Timing and pulse shape."""

import numpy as np

from saberview.plugin import Overlay, Param


class ConstantFraction(Overlay):
    name = "CFD time"
    description = ("Time at which the leading edge crosses a fraction of the amplitude "
                   "(interpolated): a time independent of the pulse height.")
    params = [Param("fraction", 0.2, "fraction of the amplitude", min=0.01, max=0.99)]

    def compute(self, ctx):
        p = ctx.pulse
        if not p.found:
            return None
        ipeak = int(round(p.peak_time / ctx.dt))
        level = self.p.fraction * p.amplitude
        lead = p.signal[:ipeak + 1]
        below = np.nonzero(lead < level)[0]
        if not len(below):
            return None
        i = int(below[-1])
        y0, y1 = lead[i], lead[i + 1]
        t = (i + (level - y0) / (y1 - y0 if y1 != y0 else 1.0)) * ctx.dt
        trig = (ctx.pre_trigger or 0) * ctx.dt
        return {"time": t, "level": level, "from_trigger": t - trig if ctx.pre_trigger else None}

    def draw(self, ax, ctx, r):
        if r is None:
            return
        ax.axvline(ctx.time(r["time"]), color="tab:cyan", lw=1.2, ls="--",
                   label=f"CFD {self.p.fraction:.0%}")
        ax.plot(ctx.time(r["time"]), ctx.y_signal(r["level"]), "o", color="tab:cyan", ms=5, zorder=5)

    def info(self, ctx, r):
        if r is None:
            return ["CFD time —"]
        line = f"CFD {self.p.fraction:.0%}  {r['time'] * ctx.scale:.5g} {ctx.tunit}"
        if r["from_trigger"] is not None:
            line += f"  ({r['from_trigger']:+.1f} ns from trigger)"
        return [line]


class TailFit(Overlay):
    name = "decay time fit"
    description = ("Fits an exponential A exp(-t/tau) to the tail of the pulse, from a given "
                   "fraction of the amplitude down to a few baseline rms (straight-line fit of log).")
    params = [
        Param("start_fraction", 0.6, "start the fit where the tail falls below this fraction", min=0.05, max=1),
        Param("stop_nsigma", 3.0, "stop where the smoothed signal falls below this many rms", min=0),
        Param("smooth_ns", 20.0, "smoothing for finding the fit range", min=0),
    ]

    def compute(self, ctx):
        p = ctx.pulse
        if not p.found:
            return None
        s = p.signal
        ipeak = int(round(p.peak_time / ctx.dt))
        k = max(1, int(round(self.p.smooth_ns / ctx.dt)))
        sm = np.convolve(s, np.ones(k) / k, mode="same") if k > 1 else s
        tail = sm[ipeak:]
        a = np.nonzero(tail < self.p.start_fraction * p.amplitude)[0]
        if not len(a):
            return None
        i0 = ipeak + int(a[0])
        b = np.nonzero(sm[i0:] < max(self.p.stop_nsigma * p.baseline_rms, 1.0))[0]
        i1 = i0 + int(b[0]) if len(b) else len(s)
        sel = np.arange(i0, i1)
        sel = sel[s[sel] > 0]
        if len(sel) < 5:
            return None
        slope, icpt = np.polyfit(sel * ctx.dt, np.log(s[sel]), 1, w=np.sqrt(s[sel]))
        if slope >= 0:
            return None
        return {"tau": -1.0 / slope, "A": float(np.exp(icpt)), "range": (i0, i1)}

    def draw(self, ax, ctx, r):
        if r is None:
            return
        i0, i1 = r["range"]
        tns = np.arange(i0, i1) * ctx.dt
        ax.plot(ctx.time(tns), ctx.y_signal(r["A"] * np.exp(-tns / r["tau"])), color="crimson", lw=1.8,
                ls="--", zorder=4, label=f"exp. fit, τ = {r['tau']:.4g} ns")

    def info(self, ctx, r):
        if r is None:
            return ["decay τ  — (no fit)"]
        i0, i1 = r["range"]
        return [f"decay τ  {r['tau']:.4g} ns  (fit {i0 * ctx.dt * ctx.scale:.4g}-"
                f"{i1 * ctx.dt * ctx.scale:.4g} {ctx.tunit})"]
