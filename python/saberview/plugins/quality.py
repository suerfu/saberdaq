"""Event quality: is the waveform one clean pulse?

From the NaI event classification of KamiokaGammaAnalysis (kamioka_nai.classify). It measures a
few numbers on the baseline-subtracted signal of the pulse finder and gives the waveform a
class. The tests are applied in this order, and the first one that applies wins:

    no pulse     the pulse finder found none
    noise        oscillation instead of a pulse: few samples at the baseline (famr), or about as
                 many samples on the wrong side of the baseline as on the pulse side (asymmetry)
    too small    charge below min_charge
    spike        too much of the charge right at the peak (prompt fraction), or a negative charge
    incomplete   the record starts inside a pulse, or the pulse is clipped
    good         none of the above

The default limits are those of the NaI(Tl) detector in that analysis (4 ns samples, pulses of a
few hundred ADC counts, about 420 ADC·ns per keV); other detectors need others. The pile-up search
and the reference-pulse shape fit of that analysis need a reference pulse of the detector and
are not part of this module.
"""

import numpy as np

from saberview.plugin import Overlay, Param

CLASSES = ["good", "no pulse", "noise", "too small", "spike", "incomplete"]


class PulseQuality(Overlay):
    name = "pulse quality"
    description = (
        "Classifies the waveform as good, no pulse, noise (ringing), too small, spike or "
        "incomplete (started before the record, or clipped), as in the NaI analysis of "
        "KamiokaGammaAnalysis. Defaults are for NaI(Tl); see the module file for the tests."
    )
    params = [
        Param("band", 5.0, "half width of the band around the baseline, ADC", min=0),
        Param("famr_min", 0.9, "noise if the fraction of samples on the baseline side of the "
              "middle between the extremes is at most this", min=0, max=1),
        Param("asym_min", 0.5, "noise if (pulse side - other side)/(sum) of the samples outside "
              "the band is below this ...", min=-1, max=1),
        Param("opposite_min", 5, "... and at least this many samples are on the other side", min=0),
        Param("total_ns", 832.0, "charge window, ns from the start of the pulse region", min=1),
        Param("min_charge", 1600.0, "too small if the charge is at most this, ADC·ns", min=0),
        Param("prompt_before_ns", 32.0, "prompt window: from this long before the peak ...", min=0),
        Param("prompt_after_ns", 48.0, "... to this long after it", min=0),
        Param("prompt_max", 0.45, "spike if the prompt fraction is at least this", min=0, max=1),
        Param("head_ns", 80.0, "signal at the start of the record: mean over this time", min=0),
        Param("start_max", 3.0, "incomplete if that mean exceeds this, ADC", min=0),
        Param("clip_level", 0.0, "incomplete if the raw waveform goes beyond this ADC value in the "
              "pulse direction (amplifier clipping; 0: off, digitizer saturation always counts)",
              min=0),
        Param("tail_ns", 200.0, "signal at the end of the record: median over this time", min=0),
        Param("end_max", 5.0, "flag 'pulse at end' if that median exceeds this, ADC", min=0),
    ]

    def compute(self, ctx):
        p, dt, n = ctx.pulse, ctx.dt, ctx.n
        s = p.signal
        raw = ctx.samples
        steps = lambda ns: max(1, int(round(ns / dt)))      # noqa: E731

        # oscillation: light only goes one way, noise both ways
        mid = (s.max() + s.min()) / 2
        famr = float(np.mean(s < mid))                        # fraction on the baseline side
        n_pulse = int(np.sum(s > self.p.band))
        n_opposite = int(np.sum(s < -self.p.band))
        asymmetry = (n_pulse - n_opposite) / max(n_pulse + n_opposite, 1)

        # charge, and the part of it at the peak
        charge = prompt = None
        if p.found:
            a = p.start
            charge = float(np.sum(s[a:min(n, a + steps(self.p.total_ns))]) * dt)
            ipeak = int(round(p.peak_time / dt))
            i0 = max(0, ipeak - steps(self.p.prompt_before_ns))
            i1 = min(n, ipeak + steps(self.p.prompt_after_ns))
            prompt = float(np.sum(s[i0:i1]) * dt) / charge if charge > 0 else 0.0

        # incomplete pulses: signal at the ends of the record, clipping
        start_level = float(np.mean(s[:steps(self.p.head_ns)]))
        end_level = float(np.median(s[-steps(self.p.tail_ns):]))
        clipped = p.saturated
        if self.p.clip_level > 0:
            clipped |= bool(raw.min() < self.p.clip_level if p.polarity < 0
                            else raw.max() > self.p.clip_level)

        # first test that applies
        if not p.found:
            cls = "no pulse"
        elif famr <= self.p.famr_min or (asymmetry < self.p.asym_min
                                         and n_opposite >= self.p.opposite_min):
            cls = "noise"
        elif charge <= self.p.min_charge:
            cls = "too small"
        elif not 0 < prompt < self.p.prompt_max:
            cls = "spike"
        elif start_level > self.p.start_max or clipped:
            cls = "incomplete"
        else:
            cls = "good"

        flags = []
        if end_level > self.p.end_max:
            flags.append("pulse at end of record")
        if clipped:
            flags.append("clipped")
        if p.baseline_source != "head":
            flags.append("baseline from full record")

        return {"class": cls, "flags": flags, "famr": famr, "n_pulse": n_pulse,
                "n_opposite": n_opposite, "asymmetry": asymmetry, "charge": charge,
                "prompt": prompt, "start_level": start_level, "end_level": end_level,
                "clipped": clipped}

    def draw(self, ax, ctx, r):
        if ctx.log:
            ax.axhline(self.p.band, color="tab:red", lw=0.8, ls=":", alpha=0.7,
                       label=f"quality: {r['class']}")
        else:
            y0, y1 = sorted(ctx.y_signal([-self.p.band, self.p.band]))
            ax.axhspan(y0, y1, color="tab:red", alpha=0.07, lw=0, label=f"quality: {r['class']}")
        ax.text(0.01, 0.98, r["class"], transform=ax.transAxes, ha="left", va="top", fontsize=9,
                color="tab:green" if r["class"] == "good" else "tab:red",
                bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none", alpha=0.8))

    def info(self, ctx, r):
        fmt = lambda v, spec: "—" if v is None else format(v, spec)     # noqa: E731
        return [
            f"class    {r['class']}",
            f"famr     {r['famr']:.3f}",
            f"outside band  {r['n_pulse']} pulse side, {r['n_opposite']} other side "
            f"(asymmetry {r['asymmetry']:+.2f})",
            f"charge   {fmt(r['charge'], '.5g')} ADC·ns",
            f"prompt   {fmt(r['prompt'], '.3f')}",
            f"start    {r['start_level']:.2f} ADC   end {r['end_level']:.2f} ADC",
            "flags    " + (", ".join(r["flags"]) or "none"),
        ]
