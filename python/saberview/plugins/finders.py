"""Pulse finders: decide the baseline and the pulse region of a waveform.

Each finder returns a PulseInfo made by saberview.pulse.build_pulse (or analyze), which measures
the pulse once the baseline and the region are known. See saberview.plugin for how to write one.

All finders share two choices:

    baseline   "robust" (default): the samples before the trigger, unless they contain a signal;
               then the samples near the median of the record (saberview.pulse.robust_baseline).
               "pre-trigger": always the samples before the trigger.
    polarity   "from trigger": as the board's trigger is set (falls back to "detect");
               "detect": from the data; or fixed "negative" / "positive".
"""

import numpy as np

from saberview.plugin import Param, PulseFinder
from saberview.pulse import analyze, build_pulse, detect_polarity, find_baseline

POLARITY = ["from trigger", "detect", "negative", "positive"]
BASELINE = ["robust", "pre-trigger"]


def polarity_of(choice, waveform, baseline):
    """Polarity (+1 or -1) for the user's choice (one of POLARITY)."""
    if choice == "negative":
        return -1
    if choice == "positive":
        return 1
    if choice == "from trigger" and waveform.polarity is not None:
        return waveform.polarity
    return detect_polarity(waveform.samples, baseline)


def known_polarity(choice, waveform):
    """Polarity if known before the baseline is (fixed, or the trigger setting), else None."""
    if choice == "negative":
        return -1
    if choice == "positive":
        return 1
    if choice == "from trigger":
        return waveform.polarity
    return None


def ns_to_samples(ns, dt):
    """Time in ns -> number of samples, for a sampling period dt in ns."""
    return int(round(ns / dt))


def baseline_param():
    return Param("baseline", "robust", "robust: use the whole record if the samples before the "
                 "trigger contain a signal", choices=BASELINE)


def polarity_param():
    return Param("polarity", "from trigger", "pulse direction", choices=POLARITY)


class ThresholdFinder(PulseFinder):
    name = "threshold"
    description = ("Baseline from the samples before the trigger. A pulse is found if the peak is "
                   "above nsigma x baseline rms; the region extends from the peak until the "
                   "smoothed signal is back at the noise level, so it includes slow tails.")
    params = [
        Param("nsigma", 5.0, "threshold in units of the baseline rms", min=0),
        Param("min_threshold", 3.0, "minimum threshold in ADC counts", min=0),
        Param("smooth", 8, "smoothing (samples) used to find the end of the region", min=1),
        polarity_param(),
        baseline_param(),
    ]

    def compute(self, ctx):
        w = ctx.waveform
        robust = self.p.baseline == "robust"

        # with "from trigger" and a known trigger polarity, analyze() is given it directly;
        # otherwise it would detect the polarity itself, so decide here
        pol = None
        if self.p.polarity != "from trigger" or w.polarity is not None:
            base = find_baseline(w.samples, w.pre_trigger, robust=robust,
                                 polarity=known_polarity(self.p.polarity, w))
            pol = polarity_of(self.p.polarity, w, base.value)

        return analyze(w.samples, w.sampling_ns, w.pre_trigger, pol, nsigma=self.p.nsigma,
                       min_threshold=self.p.min_threshold, smooth=self.p.smooth, robust=robust)


class FixedWindowFinder(PulseFinder):
    name = "fixed window"
    description = ("Integrates over a fixed window relative to the trigger (or to the start of "
                   "the waveform if the pre-trigger is unknown), whatever the signal looks like. "
                   "Robust for small pulses and for comparing events.")
    params = [
        Param("start_ns", -40.0, "window start, ns from the trigger"),
        Param("length_ns", 2000.0, "window length in ns", min=1),
        Param("baseline_ns", 0.0,
              "baseline length in ns from the first sample (0: up to the trigger)", min=0),
        Param("nsigma", 5.0,
              "the pulse counts as found if its peak in the window exceeds this many rms", min=0),
        polarity_param(),
        baseline_param(),
    ]

    def compute(self, ctx):
        w, dt = ctx.waveform, ctx.dt
        nb = ns_to_samples(self.p.baseline_ns, dt) if self.p.baseline_ns > 0 else None
        base = find_baseline(w.samples, w.pre_trigger, nb, robust=self.p.baseline == "robust",
                             polarity=known_polarity(self.p.polarity, w))
        pol = polarity_of(self.p.polarity, w, base.value)

        trig = w.pre_trigger or 0
        start = max(0, trig + ns_to_samples(self.p.start_ns, dt))
        end = min(ctx.n, start + max(1, ns_to_samples(self.p.length_ns, dt)))

        threshold = self.p.nsigma * base.rms
        signal = pol * (w.samples[start:end].astype(np.float64) - base.value)
        peak = np.max(signal) if end > start else 0.0
        return build_pulse(w.samples, dt, base.nb, base.value, base.rms, pol, threshold, start, end,
                           found=peak > threshold, baseline_source=base.source)


class LeadingEdgeFinder(PulseFinder):
    name = "leading edge"
    description = ("The pulse starts where the signal first crosses the threshold after the "
                   "baseline window (minus a lead time) and has a fixed length: a gate opened "
                   "by the first pulse, as in a hardware charge integrator.")
    params = [
        Param("threshold", 20.0, "threshold in ADC counts above the baseline", min=0),
        Param("lead_ns", 40.0, "start the gate this long before the crossing", min=0),
        Param("length_ns", 2000.0, "gate length in ns", min=1),
        polarity_param(),
        baseline_param(),
    ]

    def compute(self, ctx):
        w, dt = ctx.waveform, ctx.dt
        base = find_baseline(w.samples, w.pre_trigger, robust=self.p.baseline == "robust",
                             polarity=known_polarity(self.p.polarity, w))
        pol = polarity_of(self.p.polarity, w, base.value)
        signal = pol * (w.samples.astype(np.float64) - base.value)

        above = np.nonzero(signal[base.nb:] > self.p.threshold)[0]
        if not len(above):
            return build_pulse(w.samples, dt, base.nb, base.value, base.rms, pol, self.p.threshold,
                               None, None, baseline_source=base.source)

        cross = base.nb + int(above[0])
        start = max(0, cross - ns_to_samples(self.p.lead_ns, dt))
        end = min(ctx.n, start + max(1, ns_to_samples(self.p.length_ns, dt)))
        return build_pulse(w.samples, dt, base.nb, base.value, base.rms, pol, self.p.threshold,
                           start, end, baseline_source=base.source)


class OnsetFinder(PulseFinder):
    name = "onset"
    description = (
        "Looks for the pulse that caused the trigger: the peak is searched only in a window "
        "around the trigger, so a larger pulse later in the record is ignored. The onset is where "
        "the average of a few samples first exceeds a fraction of the peak height. If a smaller "
        "pulse came shortly before (it crosses early_threshold well before the onset), the region "
        "starts at that one. The region is a fixed length from the onset. "
        "From the NaI analysis of KamiokaGammaAnalysis (kamioka_nai.waveform.find_onset); the "
        "defaults are those of the NaI(Tl) detector there."
    )
    params = [
        Param("search_from_ns", -250.0, "peak search window: start, ns from the trigger"),
        Param("search_to_ns", 450.0, "peak search window: end, ns from the trigger"),
        Param("nsigma", 5.0, "a pulse is found if its height exceeds this many baseline rms",
              min=0),
        Param("min_threshold", 4.0, "... and this many ADC counts; also the lowest onset level",
              min=0),
        Param("fraction", 0.1, "onset: fraction of the peak height", min=0.01, max=0.99),
        Param("average_ns", 16.0, "onset: average the signal over this time", min=0),
        Param("early_threshold", 30.0,
              "a crossing of this level (ADC) before the onset means an earlier pulse", min=0),
        Param("early_ns", 40.0, "... if it is more than this before the onset", min=0),
        Param("lead_ns", 32.0, "start the region this long before the onset", min=0),
        Param("length_ns", 2000.0, "region length in ns from the onset", min=1),
        polarity_param(),
        baseline_param(),
    ]

    def compute(self, ctx):
        w, dt, n = ctx.waveform, ctx.dt, ctx.n
        base = find_baseline(w.samples, w.pre_trigger, robust=self.p.baseline == "robust",
                             polarity=known_polarity(self.p.polarity, w))
        pol = polarity_of(self.p.polarity, w, base.value)
        signal = pol * (w.samples.astype(np.float64) - base.value)
        threshold = max(self.p.nsigma * base.rms, self.p.min_threshold)

        def no_pulse():
            return build_pulse(w.samples, dt, base.nb, base.value, base.rms, pol, threshold,
                               None, None, baseline_source=base.source)

        # peak of the triggered pulse: the largest signal in the search window
        trig = w.pre_trigger if w.pre_trigger is not None else base.nb
        a = max(0, trig + ns_to_samples(self.p.search_from_ns, dt))
        b = min(n, trig + ns_to_samples(self.p.search_to_ns, dt))
        if b <= a:
            return no_pulse()
        ipeak = a + int(np.argmax(signal[a:b]))
        height = signal[ipeak]
        if height <= threshold:
            return no_pulse()

        # running mean over k samples; mean[i] is the mean of the samples i to i + k - 1, and is
        # assigned to sample i + (k - 1) // 2
        k = max(1, ns_to_samples(self.p.average_ns, dt))
        mean = np.convolve(signal, np.ones(k) / k, mode="valid")
        shift = (k - 1) // 2

        def first_above(level):
            """First sample from the start of the search window up to the peak above level."""
            lo, hi = max(0, a - shift), min(len(mean), ipeak - shift + 1)
            i = np.nonzero(mean[lo:hi] > level)[0]
            return lo + int(i[0]) + shift if len(i) else None

        level = max(self.p.fraction * height, self.p.min_threshold)
        onset = first_above(level)
        if onset is None:          # rises within the averaging time: take the peak
            onset = ipeak

        # a smaller pulse shortly before the main one?
        early = first_above(max(min(level, self.p.early_threshold), self.p.min_threshold))
        first = onset
        if early is not None and onset - early > ns_to_samples(self.p.early_ns, dt):
            first = early

        start = max(0, first - ns_to_samples(self.p.lead_ns, dt))
        end = min(n, first + max(1, ns_to_samples(self.p.length_ns, dt)))
        extra = {"onset_ns": onset * dt, "onset_from_trigger_ns": (onset - trig) * dt}
        if first != onset:
            extra["earlier_onset_ns"] = first * dt         # onset of the smaller, earlier pulse
        return build_pulse(w.samples, dt, base.nb, base.value, base.rms, pol, threshold, start, end,
                           baseline_source=base.source, extra=extra)
