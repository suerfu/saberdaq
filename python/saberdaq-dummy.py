#!/usr/bin/env python3
"""Dummy DAQ: replays the events of an HDF5 file as a live SaberGraphics stream.

Use it to try the live viewers without polaris or any hardware. It listens on the port
that SaberGraphics uses and sends the events of a recorded file in the same wire format
(see saberview/stream.py), at a fixed rate, looping over the file. The viewers cannot tell
the difference from a running DAQ.

Like SaberGraphics, it sends every viewer the newest event: a viewer that cannot keep up
simply gets fewer events and never slows the others down.

For simulated pulses from the C++ side instead, see SaberSimDAQ and cfg/sim_gui.toml.

usage:
    saberdaq-dummy.py run.hdf5                   # 10 events/s on localhost:6510
    saberdaq-dummy.py run.hdf5 --rate 50 --port 6511
    saberdaq-dummy.py run.hdf5 --once            # stop after the last event

then, in another terminal:
    saberdaq-web.py --live data/                 # or saberdaq-viewer.py --live
"""

import argparse
import json
import os
import socket
import struct
import sys
import threading
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from saberview.h5file import H5EventFile    # noqa: E402
from saberview.stream import MAGIC          # noqa: E402


def plain(value):
    """JSON fallback for the numpy numbers read from the HDF5 attributes."""
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(f"cannot send {type(value).__name__} in the header")


def encode(event, index):
    """Builds the wire message of one event: magic, header length, JSON header, samples.

    index is the event number sent to the viewers; it keeps counting when the file loops.
    """
    # the waveforms grouped by board, in board order
    boards = {}
    for w in event.waveforms:
        boards.setdefault(w.board, []).append(w)

    header_boards, payload = [], []
    for b in sorted(boards):
        wfs = boards[b]
        info = event.boards.get(b, {})
        nsamp = min(len(w.samples) for w in wfs)
        entry = {
            "index": b,
            "counter": info.get("counter"),
            "trigger_time_tag": info.get("trigger_time_tag"),
            "channel_mask": sum(1 << w.channel for w in wfs),
            "samples": nsamp,
            "channels": [w.channel for w in wfs],
            "labels": [w.label for w in wfs],
            "thresholds": [w.threshold for w in wfs],
        }
        if wfs[0].pre_trigger is not None:
            entry["pre_trigger_samples"] = wfs[0].pre_trigger
        if wfs[0].polarity is not None:
            # SaberGraphics sends the trigger setting; positive pulses trigger over threshold
            entry["trigger_over_threshold"] = wfs[0].polarity > 0
        header_boards.append(entry)

        # this board's [channel][sample] matrix as little-endian uint16
        matrix = np.array([w.samples[:nsamp] for w in wfs], dtype="<u2")
        payload.append(matrix.tobytes())

    header = {
        "version": 1,
        "event_index": index,
        "timestamp": int(time.time()),
        "sampling_period_ns": event.waveforms[0].sampling_ns,
        "boards": header_boards,
    }
    h = json.dumps(header, default=plain).encode("utf-8")
    return MAGIC + struct.pack("<I", len(h)) + h + b"".join(payload)


class Broadcaster:
    """Holds the newest message and wakes the viewer threads when a new one arrives."""

    def __init__(self):
        self.cond = threading.Condition()
        self.message = None
        self.count = 0          # number of messages so far
        self.finished = False   # set after the last event with --once

    def publish(self, message):
        with self.cond:
            self.message = message
            self.count += 1
            self.cond.notify_all()

    def finish(self):
        with self.cond:
            self.finished = True
            self.cond.notify_all()

    def wait(self, seen):
        """Waits for a message newer than number `seen`; returns (count, message), or
        (seen, None) once finished."""
        with self.cond:
            self.cond.wait_for(lambda: self.count > seen or self.finished)
            if self.count > seen:
                return self.count, self.message
            return seen, None


def produce(f, rate, once, start, hub, verbose):
    """Reads the file and publishes one event every 1/rate seconds."""
    n = len(f)
    period = 1.0 / rate
    index = 0
    next_time = time.monotonic()
    while True:
        k = (start + index) % n
        if once and start + index >= n:
            hub.finish()
            print(f"all {n - start} events sent", flush=True)
            return
        hub.publish(encode(f[k], index))
        if verbose and index % max(1, int(rate * 10)) == 0:
            print(f"event {index} (file event {k})", flush=True)
        index += 1

        # fixed pacing; if reading fell behind, carry on without trying to catch up
        next_time += period
        delay = next_time - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        else:
            next_time = time.monotonic()


def serve_viewer(conn, addr, hub, verbose):
    """Sends the newest event to one viewer until it disconnects."""
    if verbose:
        print(f"viewer connected: {addr[0]}:{addr[1]}", flush=True)
    seen = hub.count
    try:
        with conn:
            while True:
                seen, message = hub.wait(seen)
                if message is None:
                    break
                conn.sendall(message)
    except OSError:
        pass
    if verbose:
        print(f"viewer left: {addr[0]}:{addr[1]}", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", help="saberdaq HDF5 file whose events are replayed")
    ap.add_argument("--rate", type=float, default=10.0,
                    help="events per second (default 10)")
    ap.add_argument("--port", type=int, default=6510,
                    help="TCP port to listen on (default 6510, as SaberGraphics)")
    ap.add_argument("--bind", default="127.0.0.1",
                    help="address to listen on (default 127.0.0.1; 0.0.0.0 for viewers "
                         "on other computers)")
    ap.add_argument("--start", type=int, default=0,
                    help="first event of the file to send (default 0)")
    ap.add_argument("--once", action="store_true",
                    help="stop after the last event instead of starting over")
    ap.add_argument("-v", "--verbose", action="store_true",
                    help="report viewers and progress")
    args = ap.parse_args()

    if args.rate <= 0:
        ap.error("--rate must be positive")

    try:
        f = H5EventFile(args.file)
    except (OSError, ValueError) as e:
        sys.exit(f"saberdaq-dummy: {e}")
    if len(f) == 0:
        sys.exit(f"saberdaq-dummy: {args.file} has no events")
    if not 0 <= args.start < len(f):
        sys.exit(f"saberdaq-dummy: --start must be between 0 and {len(f) - 1}")

    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        server.bind((args.bind, args.port))
    except OSError as e:
        sys.exit(f"saberdaq-dummy: cannot listen on {args.bind}:{args.port}: {e}")
    server.listen(8)

    print(f"replaying {len(f)} events of {args.file} at {args.rate:g}/s "
          f"on {args.bind}:{args.port} (Ctrl+C to stop)", flush=True)

    hub = Broadcaster()
    producer = threading.Thread(target=produce, daemon=True,
                                args=(f, args.rate, args.once, args.start, hub, args.verbose))
    producer.start()

    # accept viewers until interrupted, or until the last event with --once
    server.settimeout(0.5)
    try:
        while producer.is_alive():
            try:
                conn, addr = server.accept()
            except socket.timeout:
                continue
            conn.settimeout(None)
            threading.Thread(target=serve_viewer, args=(conn, addr, hub, args.verbose),
                             daemon=True).start()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()


if __name__ == "__main__":
    main()
