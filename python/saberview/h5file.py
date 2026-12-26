"""Reader for HDF5 files written by SaberHDF5Recorder (format described in README.md).

Each ADC board is a group /adc_N with its configuration as attributes; its events are
datasets event_K holding a uint16 [channel][sample] matrix of the enabled channels, with
attributes index, counter, trigger_time_tag and timestamp. Cosmo-Z events also have channel_mask:
channels that did not fire in event mode are left out of the Event.

Event number k of the file is the k-th event of every board (datasets sorted by K).
"""

import re

import numpy as np

from .event import Event, Waveform, polarity_from_trigger


def _text(v):
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    if isinstance(v, np.ndarray) and v.shape == ():
        return _text(v[()])
    return str(v)


def _attr(attrs, key, default=None):
    if key not in attrs:
        return default
    v = attrs[key]
    if isinstance(v, np.ndarray) and v.size == 1:
        v = v.reshape(-1)[0]
    return v


class H5EventFile:

    def __init__(self, path):
        import h5py     # imported here so that live-only use does not need h5py
        self.path = path
        self.file = h5py.File(path, "r")
        self.boards = []
        for name in sorted((k for k in self.file.keys() if re.fullmatch(r"adc_\d+", k)),
                           key=lambda k: int(k.split("_")[1])):
            g = self.file[name]
            events = sorted((k for k in g.keys() if re.fullmatch(r"event_\d+", k)),
                            key=lambda k: int(k.split("_")[1]))
            a = g.attrs
            channels = [int(c) for c in np.atleast_1d(_attr(a, "channel_index", []) if "channel_index" in a else [])]
            labels = [_text(s) for s in np.atleast_1d(a["channel_label"])] if "channel_label" in a else []
            thresholds = [int(t) for t in np.atleast_1d(a["channel_threshold"])] if "channel_threshold" in a else []
            rate = float(_attr(a, "board_sampling_rate", 250e6))
            pol = _attr(a, "trigger_polarity")
            if "channel_trigger_type" in a:     # these thresholds are not absolute ADC values
                types = [_text(t) for t in np.atleast_1d(a["channel_trigger_type"])]
                thresholds = [None if t in ("off", "linkage", "discri") else v for t, v in zip(types, thresholds)]
            self.boards.append({
                "index": int(name.split("_")[1]),
                "group": g,
                "events": events,
                "channels": channels,
                "labels": labels,
                "thresholds": thresholds,
                "sampling_ns": 1e9 / rate if rate > 0 else 4.0,
                "pre_trigger": int(_attr(a, "nb_pre_trigger_sample")) if "nb_pre_trigger_sample" in a else None,
                "time_tag_ns": 1e9 / float(_attr(a, "board_time_tag_rate", 125e6)),
                "adc_bits": int(_attr(a, "board_adc_bits", 12)),
                "polarity": polarity_from_trigger(None if pol is None else int(pol)),
            })
        if not self.boards:
            raise ValueError(f"{path}: no /adc_N groups found - is this a saberdaq HDF5 file?")

    def __len__(self):
        return min(len(b["events"]) for b in self.boards)

    @property
    def attrs(self):
        return {k: _text(v) if isinstance(v, (bytes, np.bytes_)) else v for k, v in self.file.attrs.items()}

    def channel_keys(self):
        """(board, channel) of every recorded channel."""
        keys = []
        for b in self.boards:
            n = len(b["channels"])
            if n == 0 and b["events"]:
                n = b["group"][b["events"][0]].shape[0]
                b["channels"] = list(range(n))
            keys += [(b["index"], ch) for ch in b["channels"]]
        return keys

    def __getitem__(self, k):
        if not 0 <= k < len(self):
            raise IndexError(f"event {k} out of range (file has {len(self)} events)")
        waveforms, boards, timestamp = [], {}, None
        for b in self.boards:
            ds = b["group"][b["events"][k]]
            data = np.asarray(ds[()]).astype(np.int32) & ((1 << b["adc_bits"]) - 1)
            data = np.atleast_2d(data)
            channels = b["channels"] or list(range(data.shape[0]))
            recorded = _attr(ds.attrs, "channel_mask")
            valid = np.atleast_1d(ds.attrs["valid_samples"]) if "valid_samples" in ds.attrs else None
            for row, ch in enumerate(channels[:data.shape[0]]):
                if recorded is not None and not int(recorded) >> ch & 1:
                    continue
                label = b["labels"][row] if row < len(b["labels"]) else ""
                thr = b["thresholds"][row] if row < len(b["thresholds"]) else None
                waveforms.append(Waveform(board=b["index"], channel=ch,
                                          samples=data[row] if valid is None else data[row][:int(valid[row])], label=label,
                                          sampling_ns=b["sampling_ns"], pre_trigger=b["pre_trigger"],
                                          polarity=b["polarity"], threshold=thr, adc_bits=b["adc_bits"]))
            a = ds.attrs
            boards[b["index"]] = {
                "dataset": ds.name,
                "index": _attr(a, "index"),
                "counter": _attr(a, "counter"),
                "trigger_time_tag": _attr(a, "trigger_time_tag"),
                "time_tag_ns": b["time_tag_ns"],
            }
            if recorded is not None:        # Cosmo-Z: 48-bit time, absent if the board gave none
                boards[b["index"]]["trigger_time_tag"] = _attr(a, "trigger_time")
            if timestamp is None and "timestamp" in a:
                timestamp = int(_attr(a, "timestamp"))
        return Event(index=k, waveforms=waveforms, timestamp=timestamp, boards=boards)

    def close(self):
        self.file.close()
