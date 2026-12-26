"""Integrals over windows: pulse shape discrimination.

Two overlays working on the baseline-subtracted signal of the pulse finder (ctx.pulse.signal,
positive pulses): PromptTotal (prompt / total ratio, with windows relative to the pulse
start) and ChargeWindows (integrals over fixed windows relative to the trigger).
"""

import numpy as np

from saberview.plugin import Overlay, Param


class PromptTotal(Overlay):
    """Prompt / total integral ratio, a simple pulse shape discrimination."""

    name = "PSD prompt/total"
    description = ("Integral of the first part of the pulse divided by the integral of the "
                   "whole pulse, both from the pulse start (tail-to-total style pulse shape "
                   "discrimination).")
    params = [
        Param("prompt_ns", 100.0, "prompt window length, ns from the pulse start", min=0),
        Param("total_ns", 2000.0, "total window length, ns from the pulse start", min=0),
        Param("lead_ns", 0.0, "start the windows this long before the pulse start", min=0),
    ]

    def compute(self, ctx):
        """Returns {prompt, total, ratio, windows} or None if no pulse was found.

        windows = (s0, sp, st): sample indices of the start, the end of the prompt window
        and the end of the total window.
        """
        p = ctx.pulse
        if not p.found:
            return None

        dt = ctx.dt
        s0 = max(0, p.start - int(round(self.p.lead_ns / dt)))
        sp = min(ctx.n, s0 + int(round(self.p.prompt_ns / dt)))
        st = min(ctx.n, s0 + int(round(self.p.total_ns / dt)))

        # integrals in ADC·ns
        prompt = float(np.sum(p.signal[s0:sp]) * dt)
        total = float(np.sum(p.signal[s0:st]) * dt)
        return {"prompt": prompt, "total": total, "ratio": prompt / total if total else None,
                "windows": (s0, sp, st)}

    def draw(self, ax, ctx, r):
        """Shades the prompt window and marks the end of the total window."""
        if r is None:
            return
        s0, sp, st = r["windows"]
        x = lambda i: ctx.time(i * ctx.dt)   # noqa: E731   sample index -> x coordinate
        ax.axvspan(x(s0), x(sp), color="tab:pink", alpha=0.18, lw=0, label="PSD prompt window")
        ax.axvline(x(st), color="tab:pink", lw=1, ls=":")

    def info(self, ctx, r):
        """Prompt and total integrals and their ratio."""
        if r is None:
            return ["PSD      — (no pulse)"]
        ratio = "—" if r["ratio"] is None else f"{r['ratio']:.4f}"
        return [f"prompt   {r['prompt']:.5g} ADC·ns",
                f"total    {r['total']:.5g} ADC·ns",
                f"prompt/total {ratio}"]


class ChargeWindows(Overlay):
    """Integrals over up to three fixed windows, given in ns from the trigger."""

    name = "window integrals"
    description = ("Integrals of the baseline-subtracted signal over up to three windows, "
                   "in ns from the trigger.")
    params = [
        Param("w1", "0:200", "window 1, start:stop in ns from the trigger (empty: off)"),
        Param("w2", "200:2000", "window 2"),
        Param("w3", "", "window 3"),
    ]

    def windows(self, ctx):
        """[(name, start_ns, stop_ns), ...] of the windows set, in ns from the first sample."""
        trig = (ctx.pre_trigger or 0) * ctx.dt      # trigger time; 0 if unknown
        out = []
        for name in ("w1", "w2", "w3"):
            text = getattr(self.p, name).strip()
            if not text:
                continue
            a, sep, b = text.partition(":")
            if not sep:
                raise ValueError(f"{name} = {text!r}: expected start:stop in ns")
            out.append((name, trig + float(a), trig + float(b)))
        return out

    def compute(self, ctx):
        """[(name, first sample, end sample, integral in ADC·ns), ...] for each window."""
        res = []
        for name, a, b in self.windows(ctx):
            # window limits as sample indices, clipped to the record
            i, j = max(0, int(round(a / ctx.dt))), min(ctx.n, int(round(b / ctx.dt)))
            res.append((name, i, j,
                        float(np.sum(ctx.pulse.signal[i:j]) * ctx.dt) if j > i else 0.0))
        return res

    def draw(self, ax, ctx, r):
        """Shades each window in its own color."""
        colors = ["tab:olive", "tab:gray", "gold"]
        for (name, i, j, _), c in zip(r, colors):
            ax.axvspan(ctx.time(i * ctx.dt), ctx.time(j * ctx.dt), color=c, alpha=0.12, lw=0,
                       label=f"window {name[1]}")

    def info(self, ctx, r):
        """One line per window with its integral."""
        return [f"{name}       {q:.5g} ADC·ns" for name, _, _, q in r] or ["(no window set)"]
