"""Filters drawn over the waveform: a moving average, and a search for several pulses."""

import numpy as np

from saberview.plugin import Overlay, Param


class MovingAverage(Overlay):
    name = "moving average"
    description = "Draws the waveform averaged over a sliding window."
    params = [Param("width_ns", 40.0, "window width in ns", min=0)]

    def compute(self, ctx):
        k = max(1, int(round(self.p.width_ns / ctx.dt)))
        s = ctx.pulse.signal

        # 'valid' convolution, padded with the edge values, keeps the ends unbiased
        padded = np.pad(s, (k // 2, k - 1 - k // 2), mode="edge")
        sm = np.convolve(padded, np.ones(k) / k, mode="valid")

        return {"k": k, "smoothed": sm, "peak": float(sm.max()),
                "peak_time": float(np.argmax(sm) * ctx.dt)}

    def draw(self, ax, ctx, r):
        y = ctx.y_signal(r["smoothed"])
        if ctx.log:
            y = np.where(y > 0, y, np.nan)      # a log axis cannot show values <= 0
        ax.plot(ctx.t(), y, color="tab:green", lw=1.3, alpha=0.9, zorder=3.5,
                label=f"moving average ({r['k']} samples)")

    def info(self, ctx, r):
        return [f"smoothed peak {r['peak']:.1f} ADC @ {r['peak_time'] * ctx.scale:.4g} {ctx.tunit}"]


class MultiplePulses(Overlay):
    name = "multiple pulses"
    description = ("Finds the peaks of the smoothed signal that rise by more than a threshold "
                   "above the lowest point in the preceding separation time: pile-up, "
                   "afterpulses, single photoelectrons. The decaying tail of a pulse does not "
                   "count as new peaks.")
    params = [
        Param("nsigma", 8.0, "minimum rise of a peak, in baseline rms", min=0),
        Param("smooth_ns", 20.0, "smoothing before searching, ns", min=0),
        Param("separation_ns", 100.0,
              "minimum time between two peaks, also the time over which the rise is measured",
              min=0),
    ]

    def compute(self, ctx):
        p = ctx.pulse
        k = max(1, int(round(self.p.smooth_ns / ctx.dt)))
        s = np.convolve(p.signal, np.ones(k) / k, mode="same") if k > 1 else p.signal
        thr = max(self.p.nsigma * p.baseline_rms, 1.0)
        sep = max(1, int(round(self.p.separation_ns / ctx.dt)))

        # candidates: local maxima above the threshold
        inner = s[1:-1]
        cand = np.nonzero((inner > thr) & (inner >= s[:-2]) & (inner > s[2:]))[0] + 1

        # keep those that rise by more than the threshold above the lowest point before them
        # (within one separation time), so that wiggles on a decaying tail do not count
        if len(cand):
            rise = np.array([s[i] - s[max(0, i - sep):i].min() for i in cand])
        else:
            rise = np.array([])
        cand = cand[rise > thr] if len(cand) else cand

        # highest first; drop peaks closer than the separation to one already taken
        peaks = []
        for i in cand[np.argsort(-s[cand])]:
            if all(abs(i - j) >= sep for j in peaks):
                peaks.append(int(i))
        peaks.sort()

        return {"peaks": np.array(peaks, dtype=int), "heights": s[peaks] if peaks else np.array([]),
                "threshold": thr}

    def draw(self, ax, ctx, r):
        if len(r["peaks"]):
            ax.plot(ctx.time(r["peaks"] * ctx.dt), ctx.y_signal(r["heights"]), "D", ms=5,
                    mfc="none", color="tab:brown", zorder=5, label=f"peaks ({len(r['peaks'])})")

    def info(self, ctx, r):
        lines = [f"peaks    {len(r['peaks'])} rising > {r['threshold']:.1f} ADC (smoothed)"]
        for i, h in list(zip(r["peaks"], r["heights"]))[:6]:
            lines.append(f"  {i * ctx.dt * ctx.scale:8.4g} {ctx.tunit}  {h:7.1f} ADC")
        if len(r["peaks"]) > 6:
            lines.append(f"  ... {len(r['peaks']) - 6} more")
        return lines
