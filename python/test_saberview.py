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

from saberview.pulse import analyze, baseline_window, find_baseline    # noqa: E402
from saberview.stream import MAGIC, decode, read_message, LiveClient    # noqa: E402


def synthetic(n=2500, pre=250, base=3980.0, amp=500.0, tau=250.0, rise=20.0, noise=1.5, pol=-1,
              seed=1):
    """Integer waveform with one NaI-like pulse (rise and decay times in ns) starting at sample
    `pre`, plus Gaussian noise."""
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
        self.assertAlmostEqual(p.cumulative[-1],
                               p.total_integral + np.sum(p.signal[:p.baseline_end]) * 4,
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

    def test_region_below_baseline(self):
        # a region given by a finder with no signal above the baseline: no rise/fall time
        from saberview.pulse import build_pulse
        x = np.full(100, 4000)
        x[40:50] = 4010                     # undershoot of a negative pulse
        p = build_pulse(x, 4.0, 20, 4000.0, 1.0, -1, 5.0, 40, 50)
        self.assertIsNone(p.rise_time)
        self.assertIsNone(p.fall_time)
        self.assertEqual(p.amplitude, -10.0)

    def test_robust_baseline_pulse_in_head(self):
        # a pulse inside the pre-trigger samples pulls the plain head mean down
        w = synthetic() + synthetic(pre=60, amp=150, noise=0.0, base=0.0)
        plain = find_baseline(w, 250, robust=False)
        robust = find_baseline(w, 250, robust=True)
        self.assertLess(plain.value, 3975)
        self.assertEqual(robust.source, "full record")
        self.assertAlmostEqual(robust.value, 3980, delta=1.0)
        p = analyze(w, 4.0, pre_trigger=250, polarity=-1)
        self.assertEqual(p.baseline_source, "full record")
        self.assertAlmostEqual(p.amplitude, 500, delta=10)

    def test_robust_baseline_clean_head(self):
        # a clean head is used as it is, also when a large pulse follows
        for amp in (500, 3000):
            w = synthetic(amp=amp)
            robust = find_baseline(w, 250, robust=True, polarity=-1)
            plain = find_baseline(w, 250, robust=False)
            self.assertEqual(robust.source, "head", amp)
            self.assertEqual(robust.value, plain.value)
            self.assertEqual(robust.rms, plain.rms)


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
            out = subprocess.run([sys.executable, script, path], capture_output=True, text=True,
                                 check=True).stdout
            a = np.loadtxt(out.splitlines())
            f, sine, noise = a[:, 0], a[:, 1], a[:, 2]
            self.assertAlmostEqual(f[np.argmax(sine)], 5e6, delta=f[1])
            variance = 9 + 1 / 12                               # white noise + quantisation
            density = np.sqrt(variance / 125e6)
            self.assertAlmostEqual(np.median(noise[1:]), density, delta=0.05 * density)
            # Parseval
            self.assertAlmostEqual(np.sum(noise ** 2) * f[1], variance, delta=0.05 * variance)


class TestRate(unittest.TestCase):

    def test_wraps(self):
        from saberview.rate import TriggerRate
        r = TriggerRate(window=5.0)
        c0, t0 = 2 ** 24 - 120, 2 ** 31 - 10 ** 8        # both wrap during the run
        for k in range(0, 2000, 50):                      # 100/s, every 50th event seen
            sec = k / 100
            r.add((c0 + k) % 2 ** 24, int(t0 + sec * 125e6) % 2 ** 31, coarse_s=sec, index=k)
        self.assertAlmostEqual(r.rate(), 100.0, places=6)
        self.assertAlmostEqual(r.span(), 5.0, places=6)

    def test_long_gap_and_new_run(self):
        from saberview.rate import TriggerRate
        r = TriggerRate(window=float("inf"))
        for k in range(100):                              # 50/s, computer clock jumps by 148 s
            r.add(k, int(k * 2.5e6) % 2 ** 31, 1000 + k // 50 + (148 if k > 30 else 0), k)
        self.assertAlmostEqual(r.rate(), 50.0, places=6)
        r.add(0, 0, 2000, 0)                              # event numbers restart: reset
        self.assertIsNone(r.rate())

    def test_slow(self):
        from saberview.rate import TriggerRate
        r = TriggerRate(window=float("inf"))
        for k in range(10):                               # one trigger every 30 s
            r.add(k, int(k * 30 * 125e6) % 2 ** 31, 30.0 * k, k)
        self.assertAlmostEqual(r.rate(), 1 / 30, places=6)


class TestPlugins(unittest.TestCase):

    def setUp(self):
        from saberview.plugin import Registry
        self.reg = Registry()
        self.reg.load_builtin()
        self.reg.finder_name = "threshold"

    def ctx(self, samples=None, pol=-1):
        from saberview.event import Event, Waveform
        from saberview.plugin import Context
        w = Waveform(board=0, channel=0, samples=synthetic() if samples is None else samples,
                     pre_trigger=250, polarity=pol)
        return Context(waveform=w, event=Event(index=0, waveforms=[w]))

    def test_default_finder_is_analyze(self):
        from saberview.plugin import run
        c = self.ctx()
        run(self.reg, c)
        p = analyze(c.samples, 4.0, 250, -1)
        for f in ("baseline", "amplitude", "start", "end", "integral", "rise_time", "fall_time",
                  "mean_time"):
            self.assertEqual(getattr(c.pulse, f), getattr(p, f), f)

    def test_all_finders_and_overlays(self):
        from saberview.plugin import run
        for finder in self.reg.names("finder"):
            self.reg.set_finder(finder)
            for o in self.reg.names("overlay"):
                self.reg.enable(o)
            c = self.ctx()
            errors = run(self.reg, c)
            self.assertEqual(errors, {}, finder)
            self.assertTrue(c.pulse.found, finder)
            self.assertAlmostEqual(c.pulse.amplitude, 500, delta=15)
            for m in self.reg.overlays():
                self.assertIsInstance(m.info(c, c.results[m.name]), list)
        r = c.results
        self.assertAlmostEqual(r["decay time fit"]["tau"], 250, delta=25)
        self.assertEqual(len(r["multiple pulses"]["peaks"]), 1)
        self.assertLess(abs(r["CFD time"]["from_trigger"]), 20)
        self.assertTrue(0 < r["PSD prompt/total"]["ratio"] < 1)

    def test_noise_only(self):
        from saberview.plugin import run
        rng = np.random.default_rng(5)
        noise = np.round(2000 + rng.normal(0, 2, 2500)).astype(np.int32)
        for o in self.reg.names("overlay"):
            self.reg.enable(o)
        for finder in ("threshold", "leading edge"):
            self.reg.set_finder(finder)
            c = self.ctx(noise)
            self.assertEqual(run(self.reg, c), {})
            self.assertFalse(c.pulse.found, finder)

    def test_two_pulses(self):
        from saberview.plugin import run
        w = synthetic(noise=1.0)
        w2 = synthetic(pre=1200, amp=200, noise=0.0, base=0.0)
        self.reg.enable("multiple pulses")
        c = self.ctx(w + w2)
        run(self.reg, c)
        peaks = c.results["multiple pulses"]["peaks"]
        self.assertEqual(len(peaks), 2)
        self.assertTrue(1200 < peaks[1] < 1230)     # onset at 1200, peak ~14 samples later

    def test_onset_ignores_later_larger_pulse(self):
        from saberview.plugin import run
        w = synthetic(amp=200) + synthetic(pre=1500, amp=1000, noise=0.0, base=0.0)
        run(self.reg, c := self.ctx(w))
        self.assertGreater(c.pulse.peak_time, 1400 * 4)        # threshold: the larger pulse
        self.reg.set_finder("onset")
        run(self.reg, c := self.ctx(w))
        self.assertTrue(c.pulse.found)
        self.assertAlmostEqual(c.pulse.amplitude, 200, delta=10)
        self.assertLess(abs(c.pulse.extra["onset_from_trigger_ns"]), 20)
        self.assertNotIn("earlier_onset_ns", c.pulse.extra)
        self.assertEqual(c.pulse.end - c.pulse.start, 508)      # 32 ns lead + 2000 ns

    def test_onset_earlier_pulse(self):
        from saberview.plugin import run
        self.reg.set_finder("onset")
        # 40 ADC: above early_threshold (30), below 10% of the main pulse
        w = synthetic(pre=220, amp=40, noise=0.0, base=0.0) + synthetic(pre=260, amp=600)
        run(self.reg, c := self.ctx(w))
        e = c.pulse.extra
        self.assertLess(abs(e["onset_ns"] - 260 * 4), 20)
        self.assertLess(abs(e["earlier_onset_ns"] - 220 * 4), 30)      # crosses 30 of 40 ADC
        self.assertLess(c.pulse.start * 4, e["earlier_onset_ns"])

    def test_onset_noise_only(self):
        from saberview.plugin import run
        self.reg.set_finder("onset")
        rng = np.random.default_rng(5)
        run(self.reg, c := self.ctx(np.round(2000 + rng.normal(0, 2, 2500)).astype(np.int32)))
        self.assertFalse(c.pulse.found)

    def test_quality_classes(self):
        def run_quality(test, w):
            run(test.reg, c := test.ctx(w))
            return c.results["pulse quality"]

        from saberview.plugin import run
        self.reg.enable("pulse quality")
        n = np.arange(2500)
        rng = np.random.default_rng(3)
        ringing = np.round(2000 + 40 * np.sin(n / 7.0) * np.exp(-np.abs(n - 300) / 400.0)
                           + rng.normal(0, 1.5, 2500)).astype(np.int32)
        cases = {
            "good": synthetic(),
            "no pulse": synthetic(amp=0),
            "too small": synthetic(amp=5, noise=0.3),
            "spike": synthetic(tau=8.0, rise=2.0),
            "incomplete": np.clip(synthetic(amp=5000), 0, 4095),
            "noise": ringing,
        }
        for finder in ("threshold", "onset"):
            self.reg.set_finder(finder)
            for expected, w in cases.items():
                c = self.ctx(w)
                self.assertEqual(run(self.reg, c), {})
                r = c.results["pulse quality"]
                self.assertEqual(r["class"], expected, (finder, expected, r))
        self.assertIn("clipped", run_quality(self, cases["incomplete"])["flags"])

        # pulse that began before the record: signal at its start
        self.reg.set_finder("onset")
        w = synthetic(pre=-20, amp=300, noise=0.0, base=0.0) + synthetic()
        run(self.reg, c := self.ctx(w))
        self.assertEqual(c.results["pulse quality"]["class"], "incomplete")
        self.assertIn("baseline from full record", c.results["pulse quality"]["flags"])

    def test_params(self):
        from saberview.plugin import Param
        m = self.reg.get("threshold")
        m.set_value("nsigma", "7.5")
        self.assertEqual(m.p.nsigma, 7.5)
        with self.assertRaises(ValueError):
            m.set_value("nsigma", "x")
        with self.assertRaises(ValueError):
            m.set_value("polarity", "sideways")
        with self.assertRaises(ValueError):
            m.set_value("nsigma", -1)
        self.assertEqual(Param("b", True).convert("off"), False)
        self.assertEqual(Param("n", 3).convert("4"), 4)
        state = self.reg.state()
        from saberview.plugin import Registry
        other = Registry()
        other.load_builtin()
        other.restore(state)
        self.assertEqual(other.get("threshold").p.nsigma, 7.5)
        m.reset()
        self.assertEqual(m.p.nsigma, 5.0)

    def test_user_module_load_reload_error(self):
        from saberview.plugin import run
        code = """
from saberview.plugin import Overlay, Param
class Mine(Overlay):
    name = "mine"
    params = [Param("k", %s)]
    def compute(self, ctx):
        return self.p.k * ctx.pulse.amplitude
    def info(self, ctx, r):
        return [str(r)]
class _Helper(Overlay):
    pass
"""
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "mine.py")
            with open(path, "w") as f:
                f.write(code % "2.0")
            self.assertEqual(self.reg.load_path(d), 1)
            self.assertNotIn("_Helper", self.reg.classes)
            self.reg.enable("mine")
            c = self.ctx()
            run(self.reg, c)
            self.assertAlmostEqual(c.results["mine"], 2 * c.pulse.amplitude)
            self.reg.get("mine").set_value("k", 3.0)
            with open(path, "w") as f:      # edit and reload: the value set by the user is kept
                f.write((code % "2.0").replace("self.p.k *", "-self.p.k *"))
            self.reg.reload()
            run(self.reg, c)
            self.assertAlmostEqual(c.results["mine"], -3 * c.pulse.amplitude)
            # a broken file is reported, not raised
            with open(os.path.join(d, "broken.py"), "w") as f:
                f.write("this is not python\n")
            self.reg.reload()
            self.assertTrue(any("broken.py" in e for e in self.reg.errors))
            self.assertIn("mine", self.reg.classes)

    def test_failing_overlay(self):
        from saberview.plugin import Overlay, run

        class Bad(Overlay):
            name = "bad"

            def compute(self, ctx):
                raise RuntimeError("boom")
        self.reg.register(Bad, "test")
        self.reg.enable("bad")
        self.reg.enable("CFD time")
        c = self.ctx()
        errors = run(self.reg, c)
        self.assertIn("boom", errors["bad"])
        self.assertIn("CFD time", c.results)

    def test_template(self):
        from saberview.plugin import run
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples",
                            "viewer_module_template.py")
        self.assertEqual(self.reg.load_path(path), 2, self.reg.errors)
        self.reg.set_finder("median baseline")
        self.reg.enable("trapezoid filter")
        c = self.ctx()
        self.assertEqual(run(self.reg, c), {})
        self.assertTrue(c.pulse.found)


class TestRender(unittest.TestCase):

    def test_render_all(self):
        import matplotlib
        matplotlib.use("Agg")
        from matplotlib.figure import Figure
        from saberview.event import Event, Waveform
        from saberview.plugin import Overlay, Registry
        from saberview.render import Display, Renderer

        class Src:
            live = False

            def describe(self):
                return "test"

            def rate_lines(self, k):
                return []

        class BadDraw(Overlay):
            name = "bad draw"

            def draw(self, ax, ctx, r):
                raise ValueError("no")
        reg = Registry()
        reg.load_builtin()
        reg.finder_name = "threshold"
        reg.register(BadDraw)
        for o in reg.names("overlay"):
            reg.enable(o)
        w = Waveform(board=0, channel=0, samples=synthetic(), pre_trigger=250, polarity=-1,
                     threshold=3950)
        ev = Event(index=4, waveforms=[w], timestamp=1700000000, boards={0: {"counter": 4}})
        for disp in (Display(), Display(log=True, subtract=True, us=False, integral=False)):
            fig = Figure()
            r = Renderer(fig, reg, disp, report=True)
            info = r.render(Src(), 0, ev, (0, 0))
            fig.canvas.draw()
            self.assertIn("pulse [threshold]", info)
            self.assertIn("decay τ", info)
            self.assertIn("bad draw", r.errors)
            self.assertIn("ERROR draw", info)



class TestSources(unittest.TestCase):

    def test_parse_address(self):
        from saberview.sources import parse_address
        self.assertEqual(parse_address(":"), ("localhost", 6510))
        self.assertEqual(parse_address(":7"), ("localhost", 7))
        self.assertEqual(parse_address("h"), ("h", 6510))
        self.assertEqual(parse_address("h:7"), ("h", 7))

    def test_live_history_dropped(self):
        """Events pushed out of the full history are counted, so that the viewer can keep its
        position on the same event."""
        import collections
        from saberview.sources import LiveSource

        class Client:
            def __init__(self):
                self.queue = []

            def drain(self):
                q, self.queue = self.queue, []
                return q

        def event(i):
            a, b = socket.socketpair()
            a.sendall(message(TestStream.BOARDS, TestStream().matrices(), index=i))
            ev = decode(*read_message(b))
            a.close()
            b.close()
            ev.arrival = 0.0
            return ev

        src = LiveSource.__new__(LiveSource)        # without connecting
        from saberview.rate import TriggerRate
        src.client, src.rate, src.rate_window = Client(), TriggerRate(), 5.0
        src.history, src.arrivals, src.dropped = collections.deque(maxlen=5), collections.deque(), 0
        src.client.queue = [event(i) for i in range(4)]
        src.refresh()
        self.assertEqual(src.dropped, 0)
        self.assertEqual([e.index for e in src.last_batch], [0, 1, 2, 3])
        src.client.queue = [event(i) for i in range(4, 7)]
        src.refresh()
        self.assertEqual(src.dropped, 2)
        self.assertEqual([e.index for e in src.history], [2, 3, 4, 5, 6])


class TestDataBrowser(unittest.TestCase):

    def test_nested_folders_ids(self):
        """The same file under two opened folders (one inside the other) gets two items."""
        try:
            import tkinter as tk
            root = tk.Tk()
        except Exception as e:
            self.skipTest(f"no display: {e}")
        root.withdraw()
        from saberview.gui import DataBrowser

        class App:
            source = None
            ask_folder = ask_file = staticmethod(lambda: None)

        try:
            with tempfile.TemporaryDirectory() as d:
                os.makedirs(os.path.join(d, "a", "b", "c"))
                open(os.path.join(d, "a", "b", "c", "x.hdf5"), "w").close()
                b = DataBrowser(root, App())

                def expand(iid):
                    b.tree.focus(iid)
                    b.on_open_node()
                    return b.tree.get_children(iid)

                ra = b.add_folder(os.path.join(d, "a"))
                (c1,) = expand(expand(ra)[0])
                (x1,) = expand(c1)
                rb = b.add_folder(os.path.join(d, "a", "b"))
                (c2,) = expand(rb)
                (x2,) = expand(c2)
                self.assertNotEqual(x1, x2)
                self.assertEqual(b.nodes[x1], b.nodes[x2])
        finally:
            root.destroy()


class TestSpectra(unittest.TestCase):
    """Spectra of many events, split into the populations of the pulse quality module."""

    def setUp(self):
        from saberview.plugin import Registry
        self.reg = Registry()
        self.reg.load_builtin()
        self.reg.set_finder("onset")

    def events(self):
        """Ten good pulses of growing height, three spikes, two noise-only waveforms, with
        two channels each (board 0 channel 1 is a copy of channel 0)."""
        from saberview.event import Event, Waveform
        waves = [synthetic(amp=100.0 * (i + 1), seed=i) for i in range(10)]
        waves += [synthetic(tau=8.0, rise=2.0, seed=20 + i) for i in range(3)]
        waves += [synthetic(amp=0, seed=30 + i) for i in range(2)]
        out = []
        for i, w in enumerate(waves):
            ws = [Waveform(0, ch, w, pre_trigger=250, polarity=-1) for ch in (0, 1)]
            out.append(Event(index=i, waveforms=ws))
        return out

    def test_fill_and_counts(self):
        from saberview.spectra import SpectrumData
        d = SpectrumData(keep=100)
        for ev in self.events():
            d.add_event(self.reg, ev)
        self.assertEqual(d.events, 15)
        self.assertEqual(len(d), 30)
        self.assertEqual(d.keys(), [(0, 0), (0, 1)])
        c = d.counts((0, 0))
        self.assertEqual((c["good"], c["spike"], c["no pulse"]), (10, 3, 2))
        height, charge, cls = d.arrays((0, 0))
        np.testing.assert_allclose(height[:10], 100.0 * np.arange(1, 11), rtol=0.05)
        self.assertTrue(np.all(np.diff(charge[:10]) > 0))
        self.assertEqual(len(d.waveforms), 30)
        self.assertEqual(d.waveforms[0].samples.dtype, np.uint16)

    def test_recompute_with_new_parameters(self):
        from saberview.spectra import SpectrumData
        d = SpectrumData(keep=100)
        for ev in self.events():
            d.add_event(self.reg, ev)
        # a charge limit above the smaller pulses makes them "too small"
        self.reg.get("pulse quality").set_value("min_charge", 1.5e5)
        steps = list(d.recompute(self.reg, chunk=7))
        self.assertEqual(steps[-1], (30, 30))
        c = d.counts((0, 0))
        self.assertGreater(c["too small"], 0)
        # ("too small" is tested before "spike", so the small spikes move there too)
        self.assertEqual(c["good"] + c["too small"] + c["spike"], 13)
        self.assertLess(c["good"], 10)
        self.assertEqual(len(d), 30)

    def test_keep_limit_and_errors(self):
        from saberview.plugin import PulseFinder
        from saberview.spectra import SpectrumData
        d = SpectrumData(keep=4)
        for ev in self.events()[:5]:
            d.add_event(self.reg, ev)
        self.assertEqual((len(d), len(d.waveforms)), (10, 4))
        d.set_keep(2)
        self.assertEqual(len(d.waveforms), 2)

        class Broken(PulseFinder):
            name = "broken"

            def compute(self, ctx):
                raise RuntimeError("no")
        self.reg.register(Broken)
        self.reg.set_finder("broken")
        d.add_event(self.reg, self.events()[0])
        self.assertEqual(d.errors, 2)
        self.assertIn("RuntimeError", d.last_error)

    def test_options_round_trip(self):
        from saberview.spectra import SpectrumOptions
        o = SpectrumOptions(bins=50, height_range=(None, 900.0), log_2d=False)
        o.colors["good"] = "#00ff00"
        o.show["noise"] = False
        p = SpectrumOptions.from_dict(json.loads(json.dumps(o.to_dict())))
        self.assertEqual((p.bins, p.height_range, p.log_2d), (50, (None, 900.0), False))
        self.assertEqual((p.colors["good"], p.show["noise"]), ("#00ff00", False))
        # broken settings keep the defaults
        q = SpectrumOptions.from_dict({"bins": "x", "colors": {"nonsense": "red"}, "show": 3})
        self.assertEqual(q.bins, SpectrumOptions().bins)
        self.assertNotIn("nonsense", q.colors)

    def test_plot(self):
        import matplotlib
        matplotlib.use("Agg")
        from matplotlib.figure import Figure
        from saberview.spectra import SpectrumData, SpectrumOptions, SpectrumPlot
        d = SpectrumData()
        for ev in self.events():
            d.add_event(self.reg, ev)
        fig = Figure()
        plot = SpectrumPlot(fig)
        for opt in (SpectrumOptions(), SpectrumOptions(log_counts=False, log_2d=False,
                                                       height_range=(0.0, 500.0))):
            opt.colors["good"] = "#123456"
            opt.show["no pulse"] = False
            plot.draw(d, (0, 0), opt)
            fig.canvas.draw()
            labels = [t.get_text() for t in plot.ax_2d.get_legend().get_texts()]
            self.assertIn("good (10)", labels)
            self.assertFalse(any(t.startswith("no pulse") for t in labels))
            good = [l for l in plot.ax_2d.lines if l.get_label().startswith("good")][0]
            self.assertEqual(matplotlib.colors.to_hex(good.get_color()), "#123456")
        self.assertEqual(plot.ax_h.get_xlim(), (0.0, 500.0))
        plot.draw(SpectrumData(), None, SpectrumOptions())     # empty: no error
        fig.canvas.draw()


def write_h5(path, n_events=3):
    """A small saberdaq HDF5 file: board 0 with channels 0 (a pulse) and 2 (flat)."""
    import h5py
    with h5py.File(path, "w") as f:
        g = f.create_group("adc_0")
        g.attrs["channel_index"] = np.array([0, 2], dtype=np.int32)
        g.attrs["channel_label"] = np.array([b"NaI", b"noise"])
        g.attrs["channel_threshold"] = np.array([3950, 4030], dtype=np.int32)
        g.attrs["nb_pre_trigger_sample"] = 250
        g.attrs["board_sampling_rate"] = 250e6
        g.attrs["trigger_polarity"] = 0
        for k in range(n_events):
            data = np.full((2, 2500), 3980, dtype=np.uint16)
            data[0] = synthetic(amp=200.0 * (k + 1), seed=k)
            ds = g.create_dataset(f"event_{k}", data=data)
            ds.attrs["counter"] = k
            ds.attrs["timestamp"] = 1000 + k


class TestFigJSON(unittest.TestCase):
    """Matplotlib drawing converted into a Plotly figure for the web viewer."""

    def render(self, log=False, overlays=True):
        import matplotlib
        matplotlib.use("Agg")
        from matplotlib.figure import Figure
        from saberview.event import Event, Waveform
        from saberview.plugin import Registry
        from saberview.render import Display, Renderer

        class Src:
            live = False

            def describe(self):
                return "test"

            def rate_lines(self, k):
                return []

        reg = Registry()
        reg.load_builtin()
        reg.set_finder("onset")
        if overlays:
            for o in reg.names("overlay"):
                reg.enable(o)
        w = Waveform(board=0, channel=0, samples=synthetic(), pre_trigger=250, polarity=-1,
                     threshold=3950)
        r = Renderer(Figure(), reg, Display(log=log))
        r.render(Src(), 0, Event(index=0, waveforms=[w]), (0, 0))
        return r

    def test_linear(self):
        from saberview.figjson import convert
        r = self.render()
        fig = convert(r.ax, r.ax2)
        json.dumps(fig, allow_nan=False)        # valid JSON: NaN became null
        self.assertEqual(fig["skipped"], [])
        names = [t["name"] for t in fig["data"]]
        self.assertIn("waveform", names)
        self.assertIn("running integral", names)
        # the waveform axes is "y2" in front of the integral ("y", on the right)
        wave = fig["data"][names.index("waveform")]
        self.assertEqual(wave["yaxis"], "y2")
        self.assertEqual(len(wave["x"]), 2500)
        self.assertEqual(fig["data"][names.index("running integral")]["yaxis"], "y")
        lay = fig["layout"]
        self.assertEqual((lay["yaxis2"]["overlaying"], lay["yaxis"]["side"]), ("y", "right"))
        self.assertEqual(lay["yaxis2"]["title"]["text"], "ADC counts")
        # axvspan: x in data, y over the whole plot; axhline: y in data
        spans = [s for s in lay["shapes"] if s.get("name") == "pulse region"]
        self.assertEqual(len(spans), 1)
        self.assertEqual((spans[0]["xref"], spans[0]["yref"]), ("x", "y2 domain"))
        self.assertLess(spans[0]["x0"], spans[0]["x1"])
        trig = [s for s in lay["shapes"] if s.get("name") == "trigger threshold"][0]
        self.assertEqual((trig["type"], trig["yref"], trig["y0"]), ("line", "y2", 3950.0))
        self.assertEqual(trig["line"]["dash"], "dashdot")
        texts = [a["text"] for a in lay["annotations"]]
        self.assertTrue(any(t.startswith("max ") for t in texts))
        self.assertTrue(lay["showlegend"])

    def test_log_and_unknown_artists(self):
        from saberview.figjson import convert
        r = self.render(log=True, overlays=False)
        r.ax.imshow([[0, 1], [1, 0]])           # not convertible: reported
        fig = convert(r.ax, r.ax2)
        y = fig["layout"]["yaxis2"]
        self.assertEqual(y["type"], "log")
        lo, hi = r.ax.get_ylim()
        self.assertAlmostEqual(y["range"][0], np.log10(lo))
        self.assertAlmostEqual(y["range"][1], np.log10(hi))
        peak = [a for a in fig["layout"]["annotations"] if a["text"].startswith("peak")][0]
        self.assertGreater(peak["y"], 1.0)      # log10 of the amplitude (~500)
        self.assertLess(peak["y"], 3.0)
        self.assertEqual(fig["skipped"], ["AxesImage"])
        # pulse height below the baseline: gaps (null), not NaN
        h = [t for t in fig["data"] if t["name"] == "pulse height"][0]
        self.assertIn(None, h["y"])

    def test_without_twin(self):
        import matplotlib
        matplotlib.use("Agg")
        from matplotlib.figure import Figure
        from saberview.figjson import color, convert
        ax = Figure().add_subplot()
        ax.plot([0, 1, 2], [1, 2, 3], "o--", color="tab:red", label="data")
        ax.scatter([1, 2], [2, 3], label="points")
        ax.fill_between([0, 1], [0, 1], alpha=0.3)
        ax.text(0.5, 0.9, "note", transform=ax.transAxes)
        ax.legend(loc="lower left")
        fig = convert(ax)
        line = [t for t in fig["data"] if t["name"] == "data"][0]
        pts = [t for t in fig["data"] if t["name"] == "points"][0]
        filled = [t for t in fig["data"] if t.get("fill")][0]
        self.assertEqual((line["mode"], line["line"]["dash"], line["yaxis"]),
                         ("lines+markers", "dash", "y"))
        self.assertEqual(line["line"]["color"], color("tab:red"))
        self.assertEqual(pts["mode"], "markers")
        self.assertEqual(filled["fill"], "toself")
        note = fig["layout"]["annotations"][0]
        self.assertEqual((note["xref"], note["yref"], note["text"]),
                         ("x domain", "y domain", "note"))
        self.assertEqual((fig["layout"]["legend"]["xanchor"], fig["layout"]["legend"]["yanchor"]),
                         ("left", "bottom"))
        self.assertNotIn("yaxis2", fig["layout"])


class TestWebApp(unittest.TestCase):
    """The web viewer's HTTP server, run in this process."""

    def setUp(self):
        try:
            import h5py                         # noqa: F401
        except ImportError:
            self.skipTest("h5py not installed")
        import matplotlib
        matplotlib.use("Agg")
        from saberview.plugin import Registry
        from saberview.webapp import Server, Viewer

        self.tmp = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.tmp.name, "data")
        os.makedirs(os.path.join(self.data, "sub"))
        self.file = os.path.join(self.data, "sub", "run1.hdf5")
        write_h5(self.file)
        with open(os.path.join(self.data, "notes.txt"), "w") as f:
            f.write("not data")
        reg = Registry()
        reg.load_builtin()
        self.viewer = Viewer(reg, folders=[self.data],
                             settings_path=os.path.join(self.tmp.name, "web.json"))
        self.server = Server(("127.0.0.1", 0), self.viewer)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def request(self, path, body=None, headers=None, raw=False):
        """(status, answer) of a GET, or of a POST when body is given."""
        import urllib.error
        import urllib.request
        h = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode() if not isinstance(body, bytes) else body
            h.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data,
                                     headers=h)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                content = r.read()
                return r.status, content if raw else json.loads(content)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_browse_a_file(self):
        status, state = self.request("/api/state")
        self.assertEqual(status, 200)
        self.assertEqual([f["name"] for f in state["files"]], [os.path.join("sub", "run1.hdf5")])
        self.assertIsNone(state["news"]["source"])
        self.assertEqual(self.request("/api/event?k=0")[0], 409)       # nothing open

        status, news = self.request("/api/open", {"path": self.file})
        self.assertEqual(status, 200)
        self.assertEqual(news["source"]["n"], 3)
        status, ev = self.request("/api/event?k=1&board=0&channel=2&log=1")
        self.assertEqual(status, 200)
        self.assertEqual((ev["k"], ev["index"], ev["key"]), (1, 1, [0, 2]))
        self.assertEqual([(c["channel"], c["label"]) for c in ev["keys"]],
                         [(0, "NaI"), (2, "noise")])
        self.assertEqual(ev["figure"]["layout"]["yaxis2"]["type"], "log")
        self.assertIn("event      1", ev["info"])
        # past the end: the last event; an unknown channel: the first
        status, ev = self.request("/api/event?k=99&board=5&channel=5")
        self.assertEqual((ev["k"], ev["key"]), (2, [0, 0]))
        self.assertEqual(self.request("/api/event?k=x")[0], 400)

        status, png = self.request("/api/report.png?k=0", raw=True)
        self.assertEqual((status, png[:4]), (200, b"\x89PNG"))
        status, meta = self.request("/api/metadata")
        self.assertEqual(meta[0]["section"], "file")

        status, news = self.request("/api/close", {})
        self.assertIsNone(news["source"])

    def test_page_files(self):
        status, html = self.request("/", raw=True)
        self.assertEqual(status, 200)
        self.assertIn(b"viewer.js", html)
        for path in ("/viewer.js", "/viewer.css", "/vendor/plotly-2.35.2.min.js"):
            self.assertEqual(self.request(path, raw=True)[0], 200, path)
        for path in ("/../webapp.py", "/%2e%2e/webapp.py", "/nothing.js"):
            self.assertEqual(self.request(path)[0], 404, path)

    def test_protections(self):
        # a file outside the data folders, or not a data file
        self.assertEqual(self.request("/api/open", {"path": "/etc/passwd"})[0], 403)
        self.assertEqual(self.request("/api/open", {"path": os.path.join(self.data,
                                                                         "notes.txt")})[0], 403)
        self.assertEqual(self.request("/api/open", {"path": os.path.join(
            self.data, "..", "data", "sub", "..", "..", "x.hdf5")})[0], 403)
        # changes must be JSON; other host names are refused
        self.assertEqual(self.request("/api/close", b"path=x", headers={
            "Content-Type": "application/x-www-form-urlencoded"})[0], 415)
        self.assertEqual(self.request("/api/state", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.request("/api/state", headers={"Host": "localhost:1234"})[0], 200)

    def test_modules(self):
        status, m = self.request("/api/module", {"action": "finder", "name": "onset"})
        self.assertEqual((status, m["finder"]), (200, "onset"))
        status, m = self.request("/api/module", {"action": "param", "name": "onset",
                                                 "param": "nsigma", "value": "7.5"})
        self.assertEqual(status, 200)
        nsigma = [p for p in m["modules"]["onset"]["params"] if p["name"] == "nsigma"][0]
        self.assertEqual((nsigma["value"], nsigma["type"]), (7.5, "float"))
        status, err = self.request("/api/module", {"action": "param", "name": "onset",
                                                   "param": "nsigma", "value": "x"})
        self.assertEqual(status, 400)
        self.assertIn("nsigma", err["error"])
        self.assertEqual(self.request("/api/module", {"action": "finder",
                                                      "name": "nothing"})[0], 400)
        status, m = self.request("/api/module", {"action": "overlay", "name": "CFD time",
                                                 "on": True})
        self.assertIn("CFD time", [o["name"] for o in m["overlays"] if o["enabled"]])
        # kept for the next start
        with open(os.path.join(self.tmp.name, "web.json")) as f:
            saved = json.load(f)["registry"]
        self.assertEqual((saved["finder"], saved["values"]["onset"]["nsigma"]), ("onset", 7.5))
        self.assertIn("CFD time", saved["enabled"])
        self.assertEqual(self.viewer.news()["settings"], 3)     # three changes made

    def test_live_position(self):
        """A live position given with the browser's `dropped` still names the same event."""
        import collections
        from saberview.event import Event, Waveform

        class FakeLive:
            live = True
            name = "live test"

            def __init__(self):
                self.history = collections.deque(maxlen=5)
                self.dropped = 0

            def push(self, i):
                if len(self.history) == self.history.maxlen:
                    self.dropped += 1
                w = Waveform(0, 0, synthetic(seed=i), pre_trigger=250, polarity=-1)
                self.history.append(Event(index=i, waveforms=[w]))

            def __len__(self):
                return len(self.history)

            def get(self, k):
                return self.history[k]

            def refresh(self):
                return 0

            def describe(self):
                return "live test"

            def rate_lines(self, k=None):
                return []

            def close(self):
                pass

        src = FakeLive()
        for i in range(5):
            src.push(i)
        self.viewer.source = src
        status, ev = self.request("/api/event?k=2&dropped=0")
        self.assertEqual(ev["index"], 2)
        src.push(5)
        src.push(6)                             # two events dropped out
        status, ev = self.request("/api/event?k=2&dropped=0")
        self.assertEqual((ev["index"], ev["k"], ev["dropped"]), (2, 0, 2))
        status, ev = self.request("/api/event?k=-1&dropped=0")
        self.assertEqual(ev["index"], 6)

    def test_updates_stream(self):
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", "/api/updates")
        r = c.getresponse()
        self.assertEqual(r.getheader("Content-Type"), "text/event-stream")

        def next_news():
            while True:
                line = r.fp.readline().decode()
                if line.startswith("data: "):
                    return json.loads(line[6:])

        first = next_news()
        self.request("/api/open", {"path": self.file})
        news = next_news()
        self.assertGreater(news["version"], first["version"])
        self.assertEqual(news["source"]["n"], 3)
        c.close()


if __name__ == "__main__":
    unittest.main()
