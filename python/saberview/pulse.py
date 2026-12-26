"""Pulse analysis of single digitized waveforms.

Every quantity is computed on the baseline-subtracted signal, flipped so that the pulse is
positive ("signal" below):

    signal = polarity * (samples - baseline)

Times are in ns from the first sample; integrals are in ADC counts x ns.

The work is split in two steps so that different pulse finders (saberview.plugins.finders) can
share the second one:

    1. decide the baseline and the pulse region [start, end)   -> analyze() or a custom finder
    2. measure the pulse in that region                         -> build_pulse()

Baseline
--------
The baseline is normally the mean of the samples before the trigger (the "head" of the record).
With the robust estimate (robust_baseline(), the default) the head is first checked for a signal,
e.g. the tail of a pulse that came before the trigger, or a pulse that arrived early. If its rms
is too large or its mean is too far from the rest of the record, the mean of all samples close
to the median of the record is used instead. This method comes from the NaI analysis in
KamiokaGammaAnalysis (kamioka_nai.waveform.baseline), with the limits scaled to the noise so
that it also works for other detectors.
"""

from dataclasses import dataclass, field
from typing import NamedTuple, Optional

import numpy as np

ADC_MAX = 4095      # full scale of the 12-bit V1720 digitizer

# Limits of the robust baseline estimate, in ADC counts. Each one is raised to a multiple of the
# noise of the record if that is larger (see robust_baseline).
CORE_MIN = 4.0           # samples within this distance of the median count as baseline
HEAD_RMS_MAX = 2.0       # the head is used if its rms is below this ...
HEAD_OFFSET_MAX = 1.5    # ... and its mean differs from the full-record estimate by less than this


@dataclass
class PulseInfo:
    """Result of the analysis of one waveform: baseline, extremes and the pulse found."""

    # baseline
    baseline: float
    baseline_rms: float
    baseline_end: int               # head of the record: samples [0, baseline_end)
    polarity: int                   # -1 negative pulses, +1 positive

    # raw extremes (ADC counts)
    raw_max: int
    raw_max_time: float
    raw_min: int
    raw_min_time: float

    # pulse
    amplitude: float                # peak of the signal above the baseline
    peak_time: float
    found: bool                     # a pulse above the threshold was found
    threshold: float                # signal threshold used to find the pulse
    start: Optional[int]            # pulse region [start, end) in samples
    end: Optional[int]
    integral: float                 # integral of the signal over the pulse region
    total_integral: float           # integral of the signal after the head
    rise_time: Optional[float]      # 10% -> 90% of the amplitude on the leading edge
    fall_time: Optional[float]      # 90% -> 10% on the trailing edge
    mean_time: Optional[float]      # signal-weighted mean time in the region, from its start
    saturated: bool                 # a sample at 0 or at full scale

    # arrays for plotting
    signal: np.ndarray
    cumulative: np.ndarray          # running integral of the signal from sample 0

    # where the baseline comes from: "head" (the samples [0, baseline_end)) or "full record"
    # (the samples near the median of the record, because the head contains a signal)
    baseline_source: str = "head"

    # further quantities of a particular pulse finder, {name: value}; shown in the info panel
    extra: dict = field(default_factory=dict)

    def start_time(self, dt):
        """Start of the pulse region in ns (None if no pulse), for a sampling period dt in ns."""
        return None if self.start is None else self.start * dt

    def end_time(self, dt):
        """End of the pulse region in ns (None if no pulse), for a sampling period dt in ns."""
        return None if self.end is None else self.end * dt


class Baseline(NamedTuple):
    """Result of find_baseline() and robust_baseline()."""
    value: float          # baseline used [ADC]
    rms: float            # its noise [ADC]
    nb: int               # length of the head [samples]
    source: str           # "head" or "full record"


# ---------------------------------------------------------------------------------------
# Baseline and polarity
# ---------------------------------------------------------------------------------------

def baseline_window(n_samples: int, pre_trigger: Optional[int], margin: int = 12) -> int:
    """Number of leading samples (the head) used for the baseline.

    The samples before the trigger, minus a margin of `margin` samples so that the rising edge
    of the triggering pulse is not included. If the pre-trigger is unknown or too short, the
    first 10% of the record (at least 16 samples).
    """
    if pre_trigger is not None and pre_trigger - margin >= 16:
        return min(int(pre_trigger) - margin, n_samples)
    return max(16, min(n_samples, n_samples // 10))


def robust_baseline(samples, nb: int, polarity: Optional[int] = None, core: float = CORE_MIN,
                    rms_max: float = HEAD_RMS_MAX, offset_max: float = HEAD_OFFSET_MAX) -> Baseline:
    """Baseline from the head of the record, or from the whole record if the head contains a signal.

    Two estimates are made:

        head   mean and rms of the first nb samples
        full   mean and rms of all samples within `core` ADC of the median of the record

    The head is used unless its rms is above `rms_max`, or its mean is shifted from the full
    estimate by more than `offset_max` in the direction of the pulses (`polarity`; detected
    from the data if None). Only that direction counts: a pulse in the head shifts its mean
    that way, but the tail of a large pulse later in the record pulls the full estimate the
    same way, which makes the head look shifted in the other direction.

    The three limits are raised to 3, 1.5 and 1 times the noise of the record if that is
    larger, so that noisier detectors do not always fall back to the full estimate. The noise
    is estimated from the differences of neighbouring samples, which pulses hardly change.

    The full estimate assumes that most of the record is at the baseline.
    """
    x = np.asarray(samples, dtype=np.float64)
    nb = max(1, min(int(nb), len(x)))
    head, head_rms = float(np.mean(x[:nb])), float(np.std(x[:nb]))

    # noise from the differences of neighbouring samples, which slow pulse tails hardly change;
    # 1.4826 x median absolute deviation = sigma for Gaussian noise, and a difference has
    # sqrt(2) times the noise of a sample
    d = np.diff(x)
    noise = 1.4826 * float(np.median(np.abs(d - np.median(d)))) / np.sqrt(2) if len(d) else 0.0

    median = np.median(x)
    near = x[np.abs(x - median) <= max(core, 3 * noise)]
    full, full_rms = float(np.mean(near)), float(np.std(near))

    if polarity is None:
        polarity = detect_polarity(x, median)
    shift = (head - full) if polarity > 0 else (full - head)      # > 0: towards the pulses
    if head_rms <= max(rms_max, 1.5 * noise) and shift <= max(offset_max, noise):
        return Baseline(head, head_rms, nb, "head")
    return Baseline(full, full_rms, nb, "full record")


def find_baseline(samples, pre_trigger: Optional[int] = None, nb: Optional[int] = None,
                  robust: bool = True, polarity: Optional[int] = None) -> Baseline:
    """Baseline of a waveform as a Baseline (value, rms, nb, source).

    nb is the length of the head (default: baseline_window()). With `robust` see
    robust_baseline(), which uses the polarity of the pulses if known; without it the baseline
    is the mean and rms of the head.
    """
    x = np.asarray(samples, dtype=np.float64)
    if nb is None:
        nb = baseline_window(len(x), pre_trigger)
    nb = max(1, min(int(nb), len(x)))
    if robust:
        return robust_baseline(x, nb, polarity)
    return Baseline(float(np.mean(x[:nb])), float(np.std(x[:nb])), nb, "head")


def estimate_baseline(samples, pre_trigger: Optional[int] = None, nb: Optional[int] = None,
                      robust: bool = False):
    """(baseline, rms, nb): mean and rms of the first nb samples (default: baseline_window()).

    Kept for user modules written for earlier versions; find_baseline() also says which
    estimate was used. With `robust`, see robust_baseline().
    """
    b = find_baseline(samples, pre_trigger, nb, robust)
    return b.value, b.rms, b.nb


def detect_polarity(samples, baseline: float) -> int:
    """+1 if the waveform goes further above the baseline than below it, else -1."""
    x = np.asarray(samples, dtype=np.float64)
    return 1 if (x.max() - baseline) >= (baseline - x.min()) else -1


# ---------------------------------------------------------------------------------------
# Default analysis
# ---------------------------------------------------------------------------------------

def analyze(samples, sampling_ns: float = 4.0, pre_trigger: Optional[int] = None,
            polarity: Optional[int] = None, nsigma: float = 5.0, min_threshold: float = 3.0,
            smooth: int = 8, robust: bool = True) -> PulseInfo:
    """Analyzes one waveform with the default ("threshold") method.

    pre_trigger    samples before the trigger; the baseline uses the samples before it
                   (otherwise the first 10% of the waveform)
    polarity       -1 for negative pulses, +1 for positive; None detects it from the data
    nsigma         a pulse is found if its peak is above max(nsigma * rms, min_threshold)
    smooth         smoothing in samples used to find the ends of the pulse region
    robust         check the head for a signal before using it as the baseline
                   (see robust_baseline)

    The peak is the largest signal anywhere in the record. The pulse region extends from it in
    both directions until the signal, smoothed over `smooth` samples, is back at the noise level
    (1 rms), so that the slow tail of a scintillation pulse is included in the integral.
    """
    raw = np.asarray(samples)
    x = raw.astype(np.float64)
    n = len(x)
    if n == 0:
        raise ValueError("empty waveform")

    base = find_baseline(x, pre_trigger, robust=robust, polarity=polarity)
    if polarity is None:
        polarity = detect_polarity(x, base.value)
    polarity = 1 if polarity > 0 else -1

    signal = polarity * (x - base.value)
    ipeak = int(np.argmax(signal))
    threshold = max(nsigma * base.rms, min_threshold)

    start = end = None
    if signal[ipeak] > threshold:
        # walk out from the peak until the smoothed signal is back at the noise level
        k = max(1, int(smooth))
        smoothed = np.convolve(signal, np.ones(k) / k, mode="same") if k > 1 else signal
        below = smoothed < max(base.rms, 0.5)
        before = np.nonzero(below[:ipeak])[0]
        after = np.nonzero(below[ipeak:])[0]
        start = int(before[-1]) + 1 if len(before) else 0
        end = ipeak + int(after[0]) if len(after) else n

    return build_pulse(raw, sampling_ns, base.nb, base.value, base.rms, polarity, threshold,
                       start, end, baseline_source=base.source)


# ---------------------------------------------------------------------------------------
# Measurement of the pulse once the region is known
# ---------------------------------------------------------------------------------------

def _crossing(x, y0, y1, level):
    """Position where y crosses `level` between (x, y0) and (x + 1, y1), by linear interpolation."""
    if y1 == y0:
        return float(x)
    return x + (level - y0) / (y1 - y0)


def build_pulse(samples, sampling_ns: float, baseline_end: int, baseline: float,
                baseline_rms: float, polarity: int, threshold: float,
                start: Optional[int], end: Optional[int], found: Optional[bool] = None,
                baseline_source: str = "head", extra: Optional[dict] = None) -> PulseInfo:
    """Computes all pulse quantities once the baseline and the pulse region [start, end) are known.

    This is the common back end of the pulse finders: a finder (see saberview.plugin) only has
    to decide the baseline and the region.

    start=None means that no pulse was found; the amplitude and peak are then those of the whole
    waveform. `found` defaults to "start is not None". `baseline_source` and `extra` are stored
    in the PulseInfo as they are.
    """
    raw = np.asarray(samples)
    x = raw.astype(np.float64)
    n = len(x)
    dt = float(sampling_ns)
    polarity = 1 if polarity > 0 else -1
    imax, imin = int(np.argmax(x)), int(np.argmin(x))
    signal = polarity * (x - baseline)
    cumulative = np.cumsum(signal) * dt

    if start is not None:
        start = max(0, min(int(start), n - 1))
        end = n if end is None else max(start + 1, min(int(end), n))
    if found is None:
        found = start is not None

    # peak: inside the region if there is one, else anywhere
    if start is not None:
        seg = signal[start:end]
        ipeak = start + int(np.argmax(seg))
    else:
        seg = None
        ipeak = int(np.argmax(signal))
    amplitude = float(signal[ipeak])

    integral = 0.0
    rise = fall = mean_time = None
    if seg is not None:
        integral = float(np.sum(seg) * dt)

        # rise and fall times only for a pulse above the baseline (a region below it has no
        # crossings to look for)
        if amplitude > 0:
            # 10% and 90% crossings, interpolated: the last ones before the peak ...
            lo, hi = 0.1 * amplitude, 0.9 * amplitude
            lead = signal[:ipeak + 1]
            i10 = np.nonzero(lead < lo)[0]
            i90 = np.nonzero(lead < hi)[0]
            if len(i10) and len(i90):
                a, b = int(i10[-1]), int(i90[-1])
                t10 = _crossing(a, lead[a], lead[a + 1], lo)
                t90 = _crossing(b, lead[b], lead[b + 1], hi)
                rise = (t90 - t10) * dt

            # ... and the first ones after it
            trail = signal[ipeak:]
            j90 = np.nonzero(trail < hi)[0]
            j10 = np.nonzero(trail < lo)[0]
            if len(j10) and len(j90):
                a, b = int(j90[0]), int(j10[0])
                t90 = ipeak + _crossing(a - 1, trail[a - 1], trail[a], hi)
                t10 = ipeak + _crossing(b - 1, trail[b - 1], trail[b], lo)
                fall = (t10 - t90) * dt

        weights = np.clip(seg, 0, None)
        if weights.sum() > 0:
            mean_time = float(np.sum(weights * np.arange(len(seg))) / weights.sum() * dt)

    total_integral = float(np.sum(signal[baseline_end:]) * dt)

    return PulseInfo(
        baseline=baseline, baseline_rms=baseline_rms, baseline_end=int(baseline_end),
        polarity=polarity,
        raw_max=int(raw[imax]), raw_max_time=imax * dt,
        raw_min=int(raw[imin]), raw_min_time=imin * dt,
        amplitude=amplitude, peak_time=ipeak * dt, found=bool(found), threshold=float(threshold),
        start=start, end=end, integral=integral, total_integral=total_integral,
        rise_time=rise, fall_time=fall, mean_time=mean_time,
        saturated=bool(np.any(raw <= 0) or np.any(raw >= ADC_MAX)),
        signal=signal, cumulative=cumulative,
        baseline_source=baseline_source, extra=dict(extra or {}),
    )
