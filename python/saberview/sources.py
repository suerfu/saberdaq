"""Event sources of the viewer: an HDF5 file or the live stream of a running DAQ."""

import collections
import os
import time

from .rate import TriggerRate, board_timing, format_rate


class FileSource:
    live = False

    def __init__(self, path):
        from .h5file import H5EventFile
        self.path = os.path.abspath(path)
        self.h5 = H5EventFile(path)
        self.name = os.path.basename(path)

    def __len__(self):
        return len(self.h5)

    def get(self, k):
        return self.h5[k]

    def describe(self):
        return f"{self.name} ({len(self)} events)"

    def refresh(self):
        pass

    def rate_lines(self, k, span=50):
        """Trigger rate around event k, from up to `span` events before and after it."""
        lo, hi = max(0, k - span), min(len(self) - 1, k + span)
        r = TriggerRate(window=float("inf"))
        try:
            for i in range(lo, hi + 1):
                counter, ttt, ts = self.h5.timing(i)
                r.add(counter, ttt, ts, i)
        except (KeyError, IndexError, TypeError, ValueError):
            return ["trig. rate —"]
        if r.rate() is None:
            return ["trig. rate —"]
        return [f"trig. rate {format_rate(r.rate())}  (events {lo}-{hi}, {r.span():.3g} s)"]

    def metadata(self):
        """[(section, [(key, value), ...]), ...]: file and board attributes, for display."""
        out = [("file", [("path", self.path), ("size", f"{os.path.getsize(self.path) / 1e6:.1f} MB"),
                         ("events", len(self))] + sorted(self.h5.attrs.items()))]
        for b in self.h5.boards:
            attrs = [(k, _short(v)) for k, v in sorted(b["group"].attrs.items())]
            out.append((f"adc_{b['index']}  ({len(b['events'])} events)", attrs))
        return out

    def close(self):
        self.h5.close()


def _short(v, n=80):
    import numpy as np
    if isinstance(v, bytes):
        v = v.decode("utf-8", "replace")
    elif isinstance(v, np.ndarray):
        v = v.reshape(-1)[0] if v.size == 1 else " ".join(
            x.decode("utf-8", "replace") if isinstance(x, bytes) else str(x) for x in v.reshape(-1))
    text = str(v)
    return text if len(text) <= n else text[:n - 3] + "..."


class LiveSource:
    """Keeps the last events received from SaberGraphics so they can be browsed."""
    live = True

    def __init__(self, host, port, history=500, rate_window=5.0):
        from .stream import LiveClient
        self.client = LiveClient(host, port, maxlen=history)
        self.client.start()
        self.history = collections.deque(maxlen=history)
        self.address = f"{host}:{port}"
        self.name = f"live {self.address}"
        self.path = None
        self.rate = TriggerRate(window=rate_window)
        self.rate_window = rate_window
        self.arrivals = collections.deque()     # (arrival time, event index) of recent events

    def refresh(self):
        events = self.client.drain()
        for ev in events:
            counter, ttt = board_timing(ev)
            self.rate.add(counter, ttt, ev.arrival, ev.index)
            self.arrivals.append((ev.arrival, ev.index))
        now = time.monotonic()
        while self.arrivals and now - self.arrivals[0][0] > self.rate_window:
            self.arrivals.popleft()
        self.history.extend(events)
        return len(events)

    def rate_lines(self, k=None):
        """Trigger rate (from the board) and the rate of events received by the viewer."""
        now = time.monotonic()
        last = self.history[-1].arrival if self.history else None
        idle = None if last is None else now - last
        r = self.rate.rate()
        if r is not None:
            text = f"trig. rate {format_rate(r)}  (last {self.rate.span():.2g} s)"
        elif len(self.arrivals) >= 2 and self.arrivals[-1][0] > self.arrivals[0][0]:
            # no counter / time tag in the stream: estimate from the event numbers
            (t0, i0), (t1, i1) = self.arrivals[0], self.arrivals[-1]
            text = f"trig. rate ~{format_rate((i1 - i0) / (t1 - t0))}  (from event numbers)"
        else:
            text = "trig. rate —"
        if idle is not None and idle > 3:
            text += f"  [no event for {idle:.0f} s]"
        shown = len(self.arrivals) / self.rate_window
        return [text, f"received   {format_rate(shown)}  (events sent to the viewer)"]

    def __len__(self):
        return len(self.history)

    def get(self, k):
        return self.history[k]

    def wait_first(self, timeout):
        self.client.wait_for_event(0, timeout)
        self.refresh()

    def describe(self):
        return f"live {self.address} ({self.client.status}, {self.client.received} received)"

    def metadata(self):
        return [("live stream", [("address", self.address), ("status", self.client.status),
                                 ("received", self.client.received), ("kept", len(self.history))])]

    def close(self):
        self.client.stop()


def parse_address(text):
    """'host:port', 'host', ':port' or 'port' -> (host, port); default localhost:6510."""
    if not text or text is True:
        return "localhost", 6510
    text = str(text).strip()
    host, _, port = text.rpartition(":")
    if not host:
        return (port, 6510) if not port.isdigit() else ("localhost", int(port))
    return host, int(port)
