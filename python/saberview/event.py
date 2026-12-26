"""Data model shared by the live stream and the HDF5 reader.

Both event sources (saberview.stream for the live TCP stream, saberview.h5file for recorded
files) produce Event objects, each holding one Waveform per recorded channel. Everything
downstream (pulse analysis, plugins, rendering, the GUI) works only with these two classes.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np


@dataclass
class Waveform:
    """One digitized channel of one event."""

    board: int
    channel: int
    samples: np.ndarray                 # ADC counts (12 bit for the V1720)
    label: str = ""
    sampling_ns: float = 4.0            # 250 MS/s
    pre_trigger: Optional[int] = None   # samples before the trigger
    polarity: Optional[int] = None      # -1 negative pulses, +1 positive, None: detect from data
    threshold: Optional[int] = None     # local trigger threshold in ADC counts, if known

    @property
    def name(self) -> str:
        """Human readable name, e.g. "board 0 ch 3 (NaI)"; the label is added if there is one."""
        text = f"board {self.board} ch {self.channel}"
        return f"{text} ({self.label})" if self.label else text

    def times_ns(self) -> np.ndarray:
        """Time of each sample in ns, counted from the first sample of the record."""
        return np.arange(len(self.samples)) * self.sampling_ns


@dataclass
class Event:
    """One trigger: the waveforms of all enabled channels plus per-board information."""

    index: int
    waveforms: List[Waveform]
    timestamp: Optional[int] = None                         # Unix time of readout
    # board -> {counter, trigger_time_tag, ...}
    boards: Dict[int, dict] = field(default_factory=dict)
    arrival: Optional[float] = None                         # live: time.monotonic() when received

    def keys(self) -> List[Tuple[int, int]]:
        """(board, channel) of every waveform, in the order of self.waveforms."""
        return [(w.board, w.channel) for w in self.waveforms]

    def get(self, board: int, channel: int) -> Optional[Waveform]:
        """The waveform of the given board and channel, or None if the event does not have it."""
        for w in self.waveforms:
            if w.board == board and w.channel == channel:
                return w
        return None


def polarity_from_trigger(trigger_over_threshold) -> Optional[int]:
    """Pulse polarity (+1 / -1) from the board's trigger_polarity setting, None if unknown.

    The V1720 triggers above threshold for positive pulses and below it for negative ones.
    """
    if trigger_over_threshold is None:
        return None
    return 1 if bool(trigger_over_threshold) else -1
