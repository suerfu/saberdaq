"""Client for the live event stream served by the SaberGraphics polaris module.

Wire format of one event (integers little-endian):

    b"SBEV" | uint32 header length | JSON header | samples

The JSON header lists the boards in order. For each board the samples follow as a uint16
matrix [channel][sample] of its enabled channels (12-bit ADC values in the low bits, the
same bytes SaberHDF5Recorder writes to the HDF5 files).

read_message() and decode() turn one message into an Event; LiveClient runs them in a
background thread and keeps the events for the program (see sources.LiveSource).
"""

import collections
import json
import socket
import struct
import threading
import time

import numpy as np

from .event import Event, Waveform, polarity_from_trigger

MAGIC = b"SBEV"


class StreamError(Exception):
    """The stream does not follow the wire format (wrong magic, absurd header length)."""

    pass


def _recv_exact(sock, n):
    """Receives exactly n bytes; raises ConnectionError if the peer closes first."""
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("connection closed by polaris")
        buf += chunk
    return bytes(buf)


def read_message(sock):
    """Reads one event message; returns (header dict, payload bytes)."""
    magic = _recv_exact(sock, 4)
    if magic != MAGIC:
        raise StreamError(f"unexpected data in stream (got {magic!r})")

    (hlen,) = struct.unpack("<I", _recv_exact(sock, 4))
    if hlen > 1 << 24:
        raise StreamError("header too large")
    header = json.loads(_recv_exact(sock, hlen).decode("utf-8"))

    # payload size: 2 bytes per sample, for every channel of every board
    nbytes = sum(
        2 * len(b.get("channels", [])) * int(b.get("samples", 0))
        for b in header["boards"]
    )
    return header, _recv_exact(sock, nbytes)


def decode(header, payload):
    """Converts one message into an Event."""
    dt = float(header.get("sampling_period_ns", 4.0))
    data = np.frombuffer(payload, dtype="<u2")

    waveforms, boards, offset = [], {}, 0
    for b in header["boards"]:
        # chans: channel numbers of this board, ns: samples per channel
        chans, ns = b.get("channels", []), int(b.get("samples", 0))
        labels = b.get("labels") or [""] * len(chans)
        thresholds = b.get("thresholds") or [None] * len(chans)

        # this board's block of the payload, 12 ADC bits only
        matrix = data[offset:offset + len(chans) * ns].reshape(len(chans), ns) & 0x0FFF
        offset += len(chans) * ns

        pol = polarity_from_trigger(b.get("trigger_over_threshold"))
        for k, ch in enumerate(chans):
            waveforms.append(Waveform(board=b["index"], channel=int(ch),
                                      samples=matrix[k].astype(np.int32),
                                      label=labels[k], sampling_ns=dt,
                                      pre_trigger=b.get("pre_trigger_samples"),
                                      polarity=pol, threshold=thresholds[k]))

        boards[b["index"]] = {
            key: b.get(key)
            for key in ("board_id", "counter", "trigger_time_tag", "channel_mask")
        }

    return Event(index=int(header.get("event_index", 0)), waveforms=waveforms,
                 timestamp=header.get("timestamp"), boards=boards)


class LiveClient(threading.Thread):
    """Connects to SaberGraphics and keeps receiving events in the background.

    latest      most recent Event (or None)
    pending     deque of events not yet consumed with drain()
    received    total number of events received
    status      human-readable connection status

    With retry=True the client reconnects every second after an error (e.g. polaris not
    started yet); otherwise the thread ends at the first error. stop() ends it.
    """

    def __init__(self, host="localhost", port=6510, maxlen=1000, retry=True):
        super().__init__(daemon=True)
        self.address = (host, int(port))
        self.retry = retry
        self.lock = threading.Lock()
        self.pending = collections.deque(maxlen=maxlen)     # oldest events dropped when full
        self.latest = None
        self.received = 0
        self.status = f"connecting to {host}:{port}..."
        self.stopped = threading.Event()
        self.new_event = threading.Condition(self.lock)     # notified for every event

    def run(self):
        """Thread body: connect, receive events until stopped, reconnect after errors."""
        while not self.stopped.is_set():
            try:
                with socket.create_connection(self.address, timeout=2.0) as sock:
                    sock.settimeout(None)       # the timeout was only for connecting
                    self.status = "connected, waiting for events (is the run started?)"

                    while not self.stopped.is_set():
                        event = decode(*read_message(sock))
                        event.arrival = time.monotonic()
                        with self.lock:
                            self.latest = event
                            self.pending.append(event)
                            self.received += 1
                            self.status = "connected"
                            self.new_event.notify_all()

            except (OSError, StreamError, ValueError) as e:
                self.status = (f"not connected ({e.__class__.__name__}: {e}); retrying"
                               if self.retry else f"disconnected: {e}")
                if not self.retry:
                    return
                time.sleep(1.0)

    def drain(self):
        """Returns and clears the events received since the last call."""
        with self.lock:
            events = list(self.pending)
            self.pending.clear()
            return events

    def wait_for_event(self, after_count, timeout=None):
        """Blocks until more than after_count events were received; returns the latest event.

        Also returns (possibly None) after timeout seconds or when the client is stopped.
        """
        with self.lock:
            self.new_event.wait_for(
                lambda: self.received > after_count or self.stopped.is_set(), timeout)
            return self.latest

    def stop(self):
        """Asks the thread to end and wakes up any wait_for_event().

        A thread blocked in recv() ends only when the next data or the connection end arrives
        (it is a daemon thread, so it does not keep the program alive).
        """
        self.stopped.set()
        with self.lock:
            self.new_event.notify_all()
