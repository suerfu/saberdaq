"""Reader for HDF5 files written by SaberHDF5Recorder (format described in README.md).

Each ADC board is a group /adc_N with its configuration as attributes; its events are
datasets event_K holding a uint16 [channel][sample] matrix of the enabled channels, with
attributes index, counter, trigger_time_tag and timestamp.

Event number k of the file is the k-th event of every board (datasets sorted by K).
"""

import re

import numpy as np

from .event import Event, Waveform, polarity_from_trigger


def _text(v):
    """An HDF5 attribute value as str (bytes are decoded as UTF-8, 0-d arrays unwrapped)."""
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    if isinstance(v, np.ndarray) and v.shape == ():
        return _text(v[()])
    return str(v)


def _attr(attrs, key, default=None):
    """attrs[key] (a one-element array is unwrapped to its scalar), or default if missing."""
    if key not in attrs:
        return default
    v = attrs[key]
    if isinstance(v, np.ndarray) and v.size == 1:
        v = v.reshape(-1)[0]
    return v


class H5EventFile:
    """Random access to the events of a saberdaq HDF5 file.

    len(f) is the number of complete events (the smallest event count of all boards) and
    f[k] reads event k as an Event. The file stays open until close() is called.

    self.boards holds one dict per /adc_N group, sorted by N, with the keys:
        index        board number N
        group        the h5py group
        events       names of its event datasets, sorted by number
        channels     channel number of each row of the data matrix ([] if not recorded)
        labels       channel labels (may be empty)
        thresholds   local trigger thresholds in ADC counts (may be empty)
        sampling_ns  sample period
        pre_trigger  samples before the trigger, or None
        polarity     +1 / -1 from the trigger polarity setting, or None
    """

    def __init__(self, path):
        import h5py     # imported here so that live-only use does not need h5py

        self.path = path
        self.file = h5py.File(path, "r")
        self.boards = []

        # the /adc_N groups in the order of N (a plain sort would put adc_10 before adc_2)
        for name in sorted((k for k in self.file.keys() if re.fullmatch(r"adc_\d+", k)),
                           key=lambda k: int(k.split("_")[1])):
            g = self.file[name]
            events = sorted((k for k in g.keys() if re.fullmatch(r"event_\d+", k)),
                            key=lambda k: int(k.split("_")[1]))

            # per-channel configuration; each attribute is optional
            a = g.attrs
            channels = [
                int(c)
                for c in np.atleast_1d(_attr(a, "channel_index", [])
                                       if "channel_index" in a else [])
            ]
            labels = ([_text(s) for s in np.atleast_1d(a["channel_label"])]
                      if "channel_label" in a else [])
            thresholds = ([int(t) for t in np.atleast_1d(a["channel_threshold"])]
                          if "channel_threshold" in a else [])
            rate = float(_attr(a, "board_sampling_rate", 250e6))
            pol = _attr(a, "trigger_polarity")

            self.boards.append({
                "index": int(name.split("_")[1]),
                "group": g,
                "events": events,
                "channels": channels,
                "labels": labels,
                "thresholds": thresholds,
                "sampling_ns": 1e9 / rate if rate > 0 else 4.0,
                "pre_trigger": (int(_attr(a, "nb_pre_trigger_sample"))
                                if "nb_pre_trigger_sample" in a else None),
                "polarity": polarity_from_trigger(None if pol is None else int(pol)),
            })

        if not self.boards:
            raise ValueError(f"{path}: no /adc_N groups found - is this a saberdaq HDF5 file?")

    def __len__(self):
        return min(len(b["events"]) for b in self.boards)

    @property
    def attrs(self):
        """The file's root attributes (run information) as a dict, byte strings decoded."""
        return {
            k: _text(v) if isinstance(v, (bytes, np.bytes_)) else v
            for k, v in self.file.attrs.items()
        }

    def channel_keys(self):
        """(board, channel) of every recorded channel."""
        keys = []
        for b in self.boards:
            n = len(b["channels"])
            if n == 0 and b["events"]:
                # no channel_index attribute: number the rows of the first event 0, 1, ...
                n = b["group"][b["events"][0]].shape[0]
                b["channels"] = list(range(n))
            keys += [(b["index"], ch) for ch in b["channels"]]
        return keys

    def __getitem__(self, k):
        """Reads event k (0 <= k < len(self)) of every board as one Event."""
        if not 0 <= k < len(self):
            raise IndexError(f"event {k} out of range (file has {len(self)} events)")

        waveforms, boards, timestamp = [], {}, None
        for b in self.boards:
            ds = b["group"][b["events"][k]]

            # keep the 12 ADC bits only; int32 so that later arithmetic cannot overflow
            data = np.asarray(ds[()]).astype(np.int32) & 0x0FFF
            data = np.atleast_2d(data)

            # one Waveform per row of the [channel][sample] matrix
            channels = b["channels"] or list(range(data.shape[0]))
            for row, ch in enumerate(channels[:data.shape[0]]):
                label = b["labels"][row] if row < len(b["labels"]) else ""
                thr = b["thresholds"][row] if row < len(b["thresholds"]) else None
                waveforms.append(Waveform(board=b["index"], channel=ch, samples=data[row],
                                          label=label, sampling_ns=b["sampling_ns"],
                                          pre_trigger=b["pre_trigger"],
                                          polarity=b["polarity"], threshold=thr))

            # per-board event information
            a = ds.attrs
            boards[b["index"]] = {
                "dataset": ds.name,
                "index": _attr(a, "index"),
                "counter": _attr(a, "counter"),
                "trigger_time_tag": _attr(a, "trigger_time_tag"),
            }
            if timestamp is None and "timestamp" in a:
                timestamp = int(_attr(a, "timestamp"))

        return Event(index=k, waveforms=waveforms, timestamp=timestamp, boards=boards)

    def timing(self, k):
        """(counter, trigger_time_tag, timestamp) of event k of the first board.

        Reads only the attributes, not the samples, so it is fast enough to scan a whole file.
        """
        a = self.boards[0]["group"][self.boards[0]["events"][k]].attrs
        ts = _attr(a, "timestamp")
        return _attr(a, "counter"), _attr(a, "trigger_time_tag"), (None if ts is None else int(ts))

    def close(self):
        """Closes the HDF5 file; the object cannot be used afterwards."""
        self.file.close()
