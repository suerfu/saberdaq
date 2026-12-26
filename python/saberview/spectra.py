"""Pulse-height and charge spectra of many events, split into populations.

Toolkit independent: SpectrumData collects the quantities, SpectrumPlot draws them on a
matplotlib figure; the Tk window around them is in saberview.gui (SpectraWindow).

For every waveform added, the active pulse finder of the viewer's module registry measures
the pulse, and the "pulse quality" overlay (saberview.plugins.quality) gives its class. The
classes are the populations: good, no pulse, noise, too small, spike, incomplete. So the
spectra use exactly the pulse finding and quality parameters set in the viewer, and are
recomputed when those change (from the waveforms kept, see SpectrumData.keep).

    height   PulseInfo.amplitude: peak of the signal above the baseline [ADC]
    charge   PulseInfo.integral: integral over the pulse region [ADC x ns]
"""

import collections
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

import numpy as np

from .event import Event, Waveform
from .plugin import Context
from .plugins.quality import CLASSES

QUALITY = "pulse quality"       # name of the overlay that classifies the waveforms

# default colour of each population (any matplotlib colour)
DEFAULT_COLORS = {
    "good": "#1f77b4",          # blue
    "no pulse": "#b0b0b0",      # light grey
    "noise": "#d62728",         # red
    "too small": "#7f7f7f",     # grey
    "spike": "#ff7f0e",         # orange
    "incomplete": "#9467bd",    # purple
}


def analyze_waveform(registry, waveform, event=None):
    """(height, charge, class name) of one waveform with the registry's active finder and the
    pulse quality module. Raises what the modules raise."""
    ctx = Context(waveform=waveform, event=event if event is not None else Event(0, [waveform]))
    pulse = registry.finder.compute(ctx)
    ctx.pulse = pulse
    quality = registry.get(QUALITY).compute(ctx)
    charge = pulse.integral if pulse.found else 0.0
    return float(pulse.amplitude), float(charge), quality["class"]


class SpectrumData:
    """Height, charge and class of every waveform added, per channel (board, channel).

    The last `keep` waveforms (all channels together) are also kept, so that everything can
    be recomputed when the analysis parameters change. Events beyond that are counted in the
    spectra until the next recompute, which then starts from the waveforms kept.
    """

    def __init__(self, keep=20000):
        self.keep = int(keep)
        self.clear()

    def clear(self):
        """Forgets all entries and waveforms."""
        self.height = collections.defaultdict(list)       # key -> [height]
        self.charge = collections.defaultdict(list)       # key -> [charge]
        self.cls = collections.defaultdict(list)          # key -> [index in CLASSES]
        self.waveforms = collections.deque(maxlen=max(0, self.keep))
        self.errors = 0             # waveforms the modules failed on (not in the spectra)
        self.last_error = ""
        self.events = 0             # events added since the last clear

    def set_keep(self, keep):
        """Changes how many waveforms are kept (the newest ones stay)."""
        self.keep = max(0, int(keep))
        self.waveforms = collections.deque(self.waveforms, maxlen=self.keep)

    def keys(self):
        """Channels with entries, sorted."""
        return sorted(k for k, v in self.height.items() if v)

    def __len__(self):
        return sum(len(v) for v in self.height.values())

    def add_waveform(self, registry, w, event=None, store=True):
        """Analyses one waveform and adds it. Returns its class, or None if a module failed."""
        try:
            h, q, c = analyze_waveform(registry, w, event)
        except Exception as e:      # a broken user module must not stop the filling
            self.errors += 1
            self.last_error = f"{type(e).__name__}: {e}"
            return None
        key = (w.board, w.channel)
        self.height[key].append(h)
        self.charge[key].append(q)
        self.cls[key].append(CLASSES.index(c) if c in CLASSES else -1)
        if store and self.keep:
            # a compact copy: the samples fit in 16 bits
            self.waveforms.append(Waveform(
                board=w.board, channel=w.channel, samples=np.asarray(w.samples, dtype=np.uint16),
                label=w.label, sampling_ns=w.sampling_ns, pre_trigger=w.pre_trigger,
                polarity=w.polarity, threshold=w.threshold))
        return c

    def add_event(self, registry, event):
        """Adds every waveform of an event."""
        self.events += 1
        for w in event.waveforms:
            self.add_waveform(registry, w, event)

    def recompute(self, registry, chunk=500):
        """Generator: recomputes everything from the waveforms kept, `chunk` waveforms per
        step; yields (done, total) after each step. The entries of events whose waveforms
        were not kept are dropped."""
        kept = list(self.waveforms)
        keep = self.keep
        self.clear()
        self.keep = keep
        self.waveforms = collections.deque(kept, maxlen=keep)
        for i in range(0, len(kept), chunk):
            for w in kept[i:i + chunk]:
                self.add_waveform(registry, w, store=False)
            yield min(i + chunk, len(kept)), len(kept)

    def arrays(self, key) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(height, charge, class index) arrays of one channel."""
        return (np.asarray(self.height.get(key, []), dtype=np.float64),
                np.asarray(self.charge.get(key, []), dtype=np.float64),
                np.asarray(self.cls.get(key, []), dtype=np.int64))

    def counts(self, key) -> Dict[str, int]:
        """Number of entries of each population for one channel."""
        c = np.bincount(np.asarray(self.cls.get(key, []), dtype=np.int64) + 1,
                        minlength=len(CLASSES) + 1)
        return {name: int(c[i + 1]) for i, name in enumerate(CLASSES)}


@dataclass
class SpectrumOptions:
    """What SpectrumPlot draws. Ranges are (low, high); None or a None end means automatic."""
    bins: int = 200
    height_range: Optional[Tuple[Optional[float], Optional[float]]] = None
    charge_range: Optional[Tuple[Optional[float], Optional[float]]] = None
    log_counts: bool = True         # logarithmic count axis of the two spectra
    log_2d: bool = True             # logarithmic axes of the height vs charge plot
    marker_size: float = 2.0        # of the points in the height vs charge plot
    max_points: int = 50000         # per population in that plot (a random sample beyond)
    show: Dict[str, bool] = field(default_factory=lambda: {c: True for c in CLASSES})
    colors: Dict[str, str] = field(default_factory=lambda: dict(DEFAULT_COLORS))

    def to_dict(self):
        """Plain dict for the settings file."""
        return {"bins": self.bins, "height_range": self.height_range,
                "charge_range": self.charge_range, "log_counts": self.log_counts,
                "log_2d": self.log_2d, "marker_size": self.marker_size,
                "max_points": self.max_points, "show": dict(self.show),
                "colors": dict(self.colors)}

    @classmethod
    def from_dict(cls, d):
        """Options from a settings dict; unknown or broken entries keep their defaults."""
        o = cls()
        if not isinstance(d, dict):
            return o
        for name in ("bins", "max_points"):
            try:
                o.__dict__[name] = max(1, int(d.get(name, o.__dict__[name])))
            except (TypeError, ValueError):
                pass
        try:
            o.marker_size = max(0.1, float(d.get("marker_size", o.marker_size)))
        except (TypeError, ValueError):
            pass
        for name in ("log_counts", "log_2d"):
            if isinstance(d.get(name), bool):
                o.__dict__[name] = d[name]
        for name in ("height_range", "charge_range"):
            r = d.get(name)
            if isinstance(r, (list, tuple)) and len(r) == 2:
                o.__dict__[name] = tuple(None if v is None else float(v) for v in r)
        if isinstance(d.get("show"), dict):
            o.show.update({k: bool(v) for k, v in d["show"].items() if k in o.show})
        if isinstance(d.get("colors"), dict):
            o.colors.update({k: str(v) for k, v in d["colors"].items() if k in o.colors})
        return o


def _range(values, wanted, log):
    """Axis range: the user's ends where given, else that of the data (5% margin at the top;
    a logarithmic axis starts at the smallest positive value)."""
    lo, hi = (wanted or (None, None))
    v = values[np.isfinite(values)]
    if log:
        v = v[v > 0]
    if lo is None:
        lo = float(v.min()) if len(v) else (1.0 if log else 0.0)
        if not log:
            lo = min(lo, 0.0)
    if hi is None:
        hi = float(v.max()) * (1.5 if log else 1.05) if len(v) else lo + 1.0
    if log:
        lo = max(lo, 1e-3)
    if hi <= lo:
        hi = lo * 10 if log and lo > 0 else lo + 1.0
    return lo, hi


class SpectrumPlot:
    """Draws the height spectrum, the charge spectrum and height vs charge of one channel on a
    matplotlib figure, one colour per population."""

    def __init__(self, fig):
        self.fig = fig
        fig.clear()
        gs = fig.add_gridspec(2, 2, height_ratios=[1, 1.25])
        self.ax_h = fig.add_subplot(gs[0, 0])
        self.ax_q = fig.add_subplot(gs[0, 1])
        self.ax_2d = fig.add_subplot(gs[1, :])

    def draw(self, data: SpectrumData, key, opt: SpectrumOptions, title=""):
        """Redraws everything for channel `key` with the options `opt`."""
        height, charge, cls = data.arrays(key)
        counts = data.counts(key)
        shown = [i for i, c in enumerate(CLASSES) if opt.show.get(c, True)]
        sel = np.isin(cls, shown)

        for ax in (self.ax_h, self.ax_q, self.ax_2d):
            ax.clear()

        # the two spectra: one step histogram per population, on common bins
        for ax, values, wanted, xlabel in (
                (self.ax_h, height, opt.height_range, "pulse height [ADC]"),
                (self.ax_q, charge, opt.charge_range, "charge [ADC·ns]")):
            lo, hi = _range(values[sel], wanted, False)
            edges = np.linspace(lo, hi, max(1, opt.bins) + 1)
            for i in shown:
                v = values[cls == i]
                if not len(v):
                    continue
                n, _ = np.histogram(v, edges)
                name = CLASSES[i]
                ax.stairs(n, edges, color=opt.colors.get(name, "k"), lw=1.2,
                          label=f"{name} ({counts[name]})")
            if opt.log_counts:
                ax.set_yscale("log")
            ax.set_xlim(lo, hi)
            ax.set_xlabel(xlabel)
            ax.set_ylabel(f"events / {(hi - lo) / max(1, opt.bins):.3g}")
            ax.grid(alpha=0.3)

        # height vs charge: points coloured by population
        rng = np.random.default_rng(0)
        ax = self.ax_2d
        for i in shown:
            idx = np.nonzero(cls == i)[0]
            if not len(idx):
                continue
            if len(idx) > opt.max_points:
                idx = rng.choice(idx, opt.max_points, replace=False)
            name = CLASSES[i]
            ax.plot(height[idx], charge[idx], ".", ms=opt.marker_size, alpha=0.6,
                    color=opt.colors.get(name, "k"), label=f"{name} ({counts[name]})",
                    rasterized=True)
        hlo, hhi = _range(height[sel], opt.height_range, opt.log_2d)
        qlo, qhi = _range(charge[sel], opt.charge_range, opt.log_2d)
        if opt.log_2d:
            ax.set_xscale("log")
            ax.set_yscale("log")
        ax.set_xlim(hlo, hhi)
        ax.set_ylim(qlo, qhi)
        ax.set_xlabel("pulse height [ADC]")
        ax.set_ylabel("charge [ADC·ns]")
        ax.grid(alpha=0.3)

        handles, labels = ax.get_legend_handles_labels()
        if handles:
            ax.legend(handles, labels, loc="upper left", fontsize=8, markerscale=4,
                      framealpha=0.85)
        n = int(sel.sum())
        extra = f", {data.errors} failed" if data.errors else ""
        self.ax_h.set_title(f"{title}{n} of {len(height)} waveforms shown{extra}",
                            fontsize=10, loc="left")
