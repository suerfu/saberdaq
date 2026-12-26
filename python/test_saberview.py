#!/usr/bin/env python3
"""Unit tests for the saberview package:  python3 -m pytest python/  (or run this file)."""

import json
import os
import socket
import struct
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np                                      # noqa: E402

from saberview.pulse import analyze, baseline_window    # noqa: E402
from saberview.stream import MAGIC, decode, read_message, LiveClient    # noqa: E402


def synthetic(n=2500, pre=250, base=3980.0, amp=500.0, tau=250.0, rise=20.0, noise=1.5, pol=-1, seed=1):
    rng = np.random.default_rng(seed)
    t = (np.arange(n) - pre) * 4.0
    shape = np.where(t > 0, np.exp(-t / tau) - np.exp(-t / rise), 0.0)
    shape /= shape.max()
    return np.round(base + pol * amp * shape + rng.normal(0, noise, n)).astype(np.int32)


def message(boards, matrices, index=7):
    header = {"event_index": index, "timestamp": 123, "sampling_period_ns": 4.0, "boards": boards}
    h = json.dumps(header).encode()
    payload = b"".join(np.asarray(m, dtype="<u2").tobytes() for m in matrices)
    return MAGIC + struct.pack("<I", len(h)) + h + payload


class TestPulse(unittest.TestCase):

    def test_negative_pulse(self):
        w = synthetic()
        p = analyze(w, 4.0, pre_trigger=250, polarity=-1)
        self.assertTrue(p.found)
        self.assertAlmostEqual(p.baseline, 3980, delta=0.5)
        self.assertAlmostEqual(p.baseline_rms, 1.5, delta=0.3)
        self.assertAlmostEqual(p.amplitude, 500, delta=10)
        self.assertEqual(p.raw_min, w.min())
        self.assertEqual(p.raw_max, w.max())
        # integral of A*(exp(-t/tau) - exp(-t/rise))/norm over the full pulse
        t = np.arange(0, 20000, 0.1)
        shape = np.exp(-t / 250) - np.exp(-t / 20)
        expected = 500 * shape.sum() * 0.1 / shape.max()
        self.assertAlmostEqual(p.integral, expected, delta=0.05 * expected)
        self.assertLess(p.start, 255)
        self.assertGreater(p.end, 250 + 3 * 250 / 4)        # tail of at least 3 decay times
        self.assertAlmostEqual(p.fall_time, 250 * np.log(9), delta=40)
        self.assertGreater(p.rise_time, 10)
        self.assertLess(p.rise_time, 80)
        self.assertFalse(p.saturated)
        self.assertAlmostEqual(p.cumulative[-1], p.total_integral + np.sum(p.signal[:p.baseline_end]) * 4,
                               delta=1e-6 * abs(p.cumulative[-1]) + 1e-6)

    def test_polarity_detection(self):
        self.assertEqual(analyze(synthetic(pol=-1)).polarity, -1)
        self.assertEqual(analyze(synthetic(pol=+1, base=200)).polarity, 1)

    def test_noise_only(self):
        p = analyze(synthetic(amp=0), pre_trigger=250, polarity=-1)
        self.assertFalse(p.found)
        self.assertEqual(p.integral, 0)
        self.assertIsNone(p.start)

    def test_saturation(self):
        w = synthetic(amp=5000)
        w = np.clip(w, 0, 4095)
        self.assertTrue(analyze(w, polarity=-1).saturated)

    def test_baseline_window(self):
        self.assertEqual(baseline_window(2500, 250), 238)
        self.assertEqual(baseline_window(2500, 20), 250)
        self.assertEqual(baseline_window(2500, None), 250)
        self.assertEqual(baseline_window(50, None), 16)


class TestStream(unittest.TestCase):

    BOARDS = [
        {"index": 0, "channels": [0, 3], "samples": 5, "labels": ["a", "b"], "thresholds": [10, 20],
         "pre_trigger_samples": 2, "trigger_over_threshold": False, "counter": 4, "board_id": 0},
        {"index": 1, "channels": [1], "samples": 3, "trigger_over_threshold": True},
    ]

    def matrices(self):
        return [np.arange(10).reshape(2, 5) | 0xF000, np.array([[7, 8, 9]])]

    def check(self, ev):
        self.assertEqual(ev.index, 7)
        self.assertEqual(ev.keys(), [(0, 0), (0, 3), (1, 1)])
        w = ev.get(0, 3)
        np.testing.assert_array_equal(w.samples, [5, 6, 7, 8, 9])     # upper 4 bits masked
        self.assertEqual((w.label, w.threshold, w.pre_trigger, w.polarity), ("b", 20, 2, -1))
        self.assertEqual(ev.get(1, 1).polarity, 1)
        np.testing.assert_array_equal(ev.get(1, 1).samples, [7, 8, 9])
        self.assertEqual(ev.boards[0]["counter"], 4)

    def test_decode_from_socket(self):
        a, b = socket.socketpair()
        try:
            a.sendall(message(self.BOARDS, self.matrices()))
            self.check(decode(*read_message(b)))
        finally:
            a.close()
            b.close()

    def test_cosmoz_board(self):
        boards = [{"index": 0, "channels": [0, 1], "samples": 4, "adc_bits": 14, "sampling_period_ns": 8.0,
                   "thresholds": [8000, None], "recorded_mask": 2, "valid_samples": [0, 3], "time_tag_ns": 10}]
        a, b = socket.socketpair()
        try:
            a.sendall(message(boards, [np.array([[0, 0, 0, 0], [16383, 8192, 5000, 0]])]))
            ev = decode(*read_message(b))
        finally:
            a.close()
            b.close()
        self.assertEqual(ev.keys(), [(0, 1)])               # channel 0 did not fire
        w = ev.get(0, 1)
        np.testing.assert_array_equal(w.samples, [16383, 8192, 5000])
        self.assertEqual((w.sampling_ns, w.adc_bits, w.threshold), (8.0, 14, None))

    def test_live_client(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def serve():
            c, _ = srv.accept()
            for k in range(3):
                c.sendall(message(self.BOARDS, self.matrices(), index=7))
            c.close()

        threading.Thread(target=serve, daemon=True).start()
        client = LiveClient("127.0.0.1", port)
        client.start()
        try:
            ev = client.wait_for_event(0, timeout=5)
            self.assertIsNotNone(ev)
            self.check(ev)
        finally:
            client.stop()
            srv.close()


class TestH5(unittest.TestCase):

    def test_read(self):
        try:
            import h5py
        except ImportError:
            self.skipTest("h5py not installed")
        from saberview.h5file import H5EventFile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.hdf5")
            with h5py.File(path, "w") as f:
                g = f.create_group("adc_0")
                g.attrs["channel_index"] = np.array([0, 2], dtype=np.int32)
                g.attrs["channel_label"] = np.array([b"NaI", b"noise"])
                g.attrs["channel_threshold"] = np.array([3950, 4030], dtype=np.int32)
                g.attrs["nb_pre_trigger_sample"] = 250
                g.attrs["board_sampling_rate"] = 250e6
                g.attrs["trigger_polarity"] = 0
                for k in (10, 2):       # sorted numerically, not by name
                    data = np.full((2, 2500), 3980 + k, dtype=np.uint16)
                    data[0] = synthetic() + k
                    ds = g.create_dataset(f"event_{k}", data=data)
                    ds.attrs["counter"] = k
                    ds.attrs["timestamp"] = 1000 + k
            h = H5EventFile(path)
            self.assertEqual(len(h), 2)
            self.assertEqual(h.channel_keys(), [(0, 0), (0, 2)])
            ev = h[0]
            self.assertEqual(ev.boards[0]["counter"], 2)
            self.assertEqual(ev.timestamp, 1002)
            w = ev.get(0, 0)
            self.assertEqual((w.label, w.threshold, w.pre_trigger, w.polarity, w.sampling_ns),
                             ("NaI", 3950, 250, -1, 4.0))
            self.assertTrue(analyze(w.samples, w.sampling_ns, w.pre_trigger, w.polarity).found)
            self.assertEqual(h[1].get(0, 2).samples[0], 3990)
            with self.assertRaises(IndexError):
                h[2]
            h.close()


    def test_read_cosmoz(self):
        try:
            import h5py
        except ImportError:
            self.skipTest("h5py not installed")
        from saberview.h5file import H5EventFile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "c.hdf5")
            with h5py.File(path, "w") as f:
                g = f.create_group("adc_0")
                g.attrs["channel_index"] = np.array([0, 3], dtype=np.uint32)
                g.attrs["channel_threshold"] = np.array([8000, 150], dtype=np.uint32)
                g.attrs["channel_trigger_type"] = np.array([b"fall", b"discri"])
                g.attrs["board_sampling_rate"] = 125e6
                g.attrs["board_adc_bits"] = 14
                g.attrs["board_time_tag_rate"] = 100e6
                for k, mask in enumerate((0b1001, 0b1000)):
                    ds = g.create_dataset(f"event_{k}", data=np.array([[8192, 16383, 0], [9000, 9001, 9002]], np.uint16))
                    ds.attrs["channel_mask"] = np.uint32(mask)
                    ds.attrs["valid_samples"] = np.array([2, 3], dtype=np.uint32)
                    ds.attrs["trigger_time_tag"] = np.uint32(5)
                    ds.attrs["trigger_time"] = np.uint64((1 << 40) + 5)
            h = H5EventFile(path)
            w = h[0].get(0, 0)
            np.testing.assert_array_equal(w.samples, [8192, 16383])
            self.assertEqual((w.sampling_ns, w.adc_bits, w.threshold), (8.0, 14, 8000))
            self.assertIsNone(h[0].get(0, 3).threshold)     # relative to the pedestal
            self.assertEqual(h[0].boards[0]["trigger_time_tag"], (1 << 40) + 5)
            self.assertEqual(h[0].boards[0]["time_tag_ns"], 10)
            self.assertEqual(h[1].keys(), [(0, 3)])
            h.close()


class TestFFT(unittest.TestCase):

    def test_noise_level_and_peak(self):
        try:
            import h5py
        except ImportError:
            self.skipTest("h5py not installed")
        import subprocess
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "saberdaq-fft.py")
        rng = np.random.default_rng(3)
        t = np.arange(4096) * 4e-9
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "n.hdf5")
            with h5py.File(path, "w") as f:
                g = f.create_group("adc_0")
                g.attrs["channel_index"] = np.array([0, 1], dtype=np.int32)
                g.attrs["board_sampling_rate"] = 250e6
                for k in range(20):
                    sine = 2000 + 20 * np.sin(2 * np.pi * 5e6 * t + k)
                    noise = 2000 + 3.0 * rng.normal(size=t.size)
                    g.create_dataset(f"event_{k}", data=np.round([sine, noise]).astype(np.uint16))
            out = subprocess.run([sys.executable, script, path], capture_output=True, text=True, check=True).stdout
            a = np.loadtxt(out.splitlines())
            f, sine, noise = a[:, 0], a[:, 1], a[:, 2]
            self.assertAlmostEqual(f[np.argmax(sine)], 5e6, delta=f[1])
            variance = 9 + 1 / 12                               # white noise + quantisation
            self.assertAlmostEqual(np.median(noise[1:]), np.sqrt(variance / 125e6), delta=0.05 * np.sqrt(variance / 125e6))
            self.assertAlmostEqual(np.sum(noise ** 2) * f[1], variance, delta=0.05 * variance)   # Parseval


if __name__ == "__main__":
    unittest.main()
