"""Pulse finders: decide the baseline and the pulse region."""

import numpy as np

from saberview.plugin import Param, PulseFinder
from saberview.pulse import analyze, build_pulse, detect_polarity, estimate_baseline

POLARITY = ["from trigger", "detect", "negative", "positive"]


def polarity_of(choice, waveform, baseline):
    if choice == "negative":
        return -1
    if choice == "positive":
        return 1
    if choice == "from trigger" and waveform.polarity is not None:
        return waveform.polarity
    return detect_polarity(waveform.samples, baseline)


def ns_to_samples(ns, dt):
    return int(round(ns / dt))


class ThresholdFinder(PulseFinder):
    name = "threshold"
    description = ("Baseline from the samples before the trigger. A pulse is found if the peak is "
                   "above nsigma x baseline rms; the region extends from the peak until the "
                   "smoothed signal is back at the noise level, so it includes slow tails.")
    params = [
        Param("nsigma", 5.0, "threshold in units of the baseline rms", min=0),
        Param("min_threshold", 3.0, "minimum threshold in ADC counts", min=0),
        Param("smooth", 8, "smoothing (samples) used to find the end of the region", min=1),
        Param("polarity", "from trigger", "pulse direction", choices=POLARITY),
    ]

    def compute(self, ctx):
        w = ctx.waveform
        pol = None
        if self.p.polarity != "from trigger" or w.polarity is not None:
            base, _, _ = estimate_baseline(w.samples, w.pre_trigger)
            pol = polarity_of(self.p.polarity, w, base)
        return analyze(w.samples, w.sampling_ns, w.pre_trigger, pol, nsigma=self.p.nsigma,
                       min_threshold=self.p.min_threshold, smooth=self.p.smooth)


class FixedWindowFinder(PulseFinder):
    name = "fixed window"
    description = ("Integrates over a fixed window relative to the trigger (or to the start of "
                   "the waveform if the pre-trigger is unknown), whatever the signal looks like. "
                   "Robust for small pulses and for comparing events.")
    params = [
        Param("start_ns", -40.0, "window start, ns from the trigger"),
        Param("length_ns", 2000.0, "window length in ns", min=1),
        Param("baseline_ns", 0.0, "baseline length in ns from the first sample (0: up to the trigger)", min=0),
        Param("nsigma", 5.0, "the pulse counts as found if its peak in the window exceeds this many rms", min=0),
        Param("polarity", "from trigger", "pulse direction", choices=POLARITY),
    ]

    def compute(self, ctx):
        w, dt = ctx.waveform, ctx.dt
        nb = ns_to_samples(self.p.baseline_ns, dt) if self.p.baseline_ns > 0 else None
        base, rms, nb = estimate_baseline(w.samples, w.pre_trigger, nb)
        pol = polarity_of(self.p.polarity, w, base)
        trig = w.pre_trigger or 0
        start = max(0, trig + ns_to_samples(self.p.start_ns, dt))
        end = min(ctx.n, start + max(1, ns_to_samples(self.p.length_ns, dt)))
        threshold = self.p.nsigma * rms
        peak = np.max(pol * (w.samples[start:end].astype(np.float64) - base)) if end > start else 0.0
        return build_pulse(w.samples, dt, nb, base, rms, pol, threshold, start, end, found=peak > threshold)


class LeadingEdgeFinder(PulseFinder):
    name = "leading edge"
    description = ("The pulse starts where the signal first crosses the threshold after the "
                   "baseline window (minus a lead time) and has a fixed length: a gate opened "
                   "by the first pulse, as in a hardware charge integrator.")
    params = [
        Param("threshold", 20.0, "threshold in ADC counts above the baseline", min=0),
        Param("lead_ns", 40.0, "start the gate this long before the crossing", min=0),
        Param("length_ns", 2000.0, "gate length in ns", min=1),
        Param("polarity", "from trigger", "pulse direction", choices=POLARITY),
    ]

    def compute(self, ctx):
        w, dt = ctx.waveform, ctx.dt
        base, rms, nb = estimate_baseline(w.samples, w.pre_trigger)
        pol = polarity_of(self.p.polarity, w, base)
        signal = pol * (w.samples.astype(np.float64) - base)
        above = np.nonzero(signal[nb:] > self.p.threshold)[0]
        if not len(above):
            return build_pulse(w.samples, dt, nb, base, rms, pol, self.p.threshold, None, None)
        cross = nb + int(above[0])
        start = max(0, cross - ns_to_samples(self.p.lead_ns, dt))
        end = min(ctx.n, start + max(1, ns_to_samples(self.p.length_ns, dt)))
        return build_pulse(w.samples, dt, nb, base, rms, pol, self.p.threshold, start, end)
