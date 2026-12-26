"""Pulse analysis for single digitized waveforms.

All quantities are computed on the baseline-subtracted signal, flipped so that the pulse is
positive ("signal" below):

    signal = polarity * (samples - baseline)

Times are in ns from the first sample. Integrals are in ADC counts x ns.
"""

from dataclasses import dataclass
from typing import Optional

import numpy as np

ADC_MAX = 4095      # 12-bit digitizer (default)


@dataclass
class PulseInfo:
    # baseline
    baseline: float
    baseline_rms: float
    baseline_end: int               # baseline computed from samples [0, baseline_end)
    polarity: int                   # -1 negative pulses, +1 positive
    # raw extremes (ADC counts)
    raw_max: int
    raw_max_time: float
    raw_min: int
    raw_min_time: float
    # pulse
    amplitude: float                # peak of the signal above baseline
    peak_time: float
    found: bool                     # a pulse above the threshold was found
    threshold: float                # signal threshold used to find the pulse region
    start: Optional[int]            # pulse region [start, end) in samples
    end: Optional[int]
    integral: float                 # integral of the signal over the pulse region
    total_integral: float           # integral of the signal after the baseline window
    rise_time: Optional[float]      # 10% -> 90% of the amplitude on the leading edge
    fall_time: Optional[float]      # 90% -> 10% on the trailing edge
    mean_time: Optional[float]      # signal-weighted mean time in the region, from its start
    saturated: bool                 # any sample at 0 or full scale
    # arrays for plotting
    signal: np.ndarray
    cumulative: np.ndarray          # running integral of the signal from sample 0

    def start_time(self, dt):
        return None if self.start is None else self.start * dt

    def end_time(self, dt):
        return None if self.end is None else self.end * dt


def baseline_window(n_samples: int, pre_trigger: Optional[int], margin: int = 12) -> int:
    """Number of leading samples used for the baseline."""
    if pre_trigger is not None and pre_trigger - margin >= 16:
        return min(int(pre_trigger) - margin, n_samples)
    return max(16, min(n_samples, n_samples // 10))


def _crossing(x, y0, y1, level):
    """Linear interpolation of the position where y goes from y0 (at x) to y1 (at x+1) through level."""
    if y1 == y0:
        return float(x)
    return x + (level - y0) / (y1 - y0)


def analyze(samples, sampling_ns: float = 4.0, pre_trigger: Optional[int] = None,
            polarity: Optional[int] = None, nsigma: float = 5.0, min_threshold: float = 3.0,
            smooth: int = 8, adc_max: int = ADC_MAX) -> PulseInfo:
    """Analyzes one waveform.

    pre_trigger:  samples before the trigger; the baseline uses the samples before it
                  (otherwise the first 10% of the waveform).
    polarity:     -1 for negative pulses, +1 for positive; None detects it from the data.
    adc_max:      full scale of the ADC, for the saturation flag.
    nsigma:       a pulse is found if its peak is above max(nsigma*rms, min_threshold).
    The pulse region extends from the peak in both directions until the signal, smoothed over
    `smooth` samples, is back at the baseline noise level (1 rms), so that the slow tail of a
    scintillation pulse is included in the integral.
    """
    raw = np.asarray(samples)
    x = raw.astype(np.float64)
    n = len(x)
    dt = float(sampling_ns)
    if n == 0:
        raise ValueError("empty waveform")

    nb = baseline_window(n, pre_trigger)
    base = x[:nb]
    baseline = float(np.mean(base))
    rms = float(np.std(base))

    imax, imin = int(np.argmax(x)), int(np.argmin(x))
    if polarity is None:
        polarity = 1 if (x[imax] - baseline) >= (baseline - x[imin]) else -1
    polarity = 1 if polarity > 0 else -1

    signal = polarity * (x - baseline)
    cumulative = np.cumsum(signal) * dt

    ipeak = int(np.argmax(signal))
    amplitude = float(signal[ipeak])
    threshold = max(nsigma * rms, min_threshold)

    start = end = None
    integral = 0.0
    rise = fall = mean_time = None
    found = amplitude > threshold

    if found:
        # walk out from the peak until the smoothed signal is back at the noise level
        k = max(1, int(smooth))
        smoothed = np.convolve(signal, np.ones(k) / k, mode="same") if k > 1 else signal
        below = smoothed < max(rms, 0.5)
        before = np.nonzero(below[:ipeak])[0]
        after = np.nonzero(below[ipeak:])[0]
        start = int(before[-1]) + 1 if len(before) else 0
        end = ipeak + int(after[0]) if len(after) else n
        seg = signal[start:end]
        integral = float(np.sum(seg) * dt)

        # 10% / 90% crossings by linear interpolation
        lo, hi = 0.1 * amplitude, 0.9 * amplitude
        lead = signal[:ipeak + 1]
        i10 = np.nonzero(lead < lo)[0]
        i90 = np.nonzero(lead < hi)[0]
        if len(i10) and len(i90):
            a, b = int(i10[-1]), int(i90[-1])
            t10 = _crossing(a, lead[a], lead[a + 1], lo)
            t90 = _crossing(b, lead[b], lead[b + 1], hi)
            rise = (t90 - t10) * dt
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

    total_integral = float(np.sum(signal[nb:]) * dt)

    return PulseInfo(
        baseline=baseline, baseline_rms=rms, baseline_end=nb, polarity=polarity,
        raw_max=int(raw[imax]), raw_max_time=imax * dt,
        raw_min=int(raw[imin]), raw_min_time=imin * dt,
        amplitude=amplitude, peak_time=ipeak * dt, found=found, threshold=threshold,
        start=start, end=end, integral=integral, total_integral=total_integral,
        rise_time=rise, fall_time=fall, mean_time=mean_time,
        saturated=bool(np.any(raw <= 0) or np.any(raw >= adc_max)),
        signal=signal, cumulative=cumulative,
    )
