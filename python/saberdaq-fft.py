#!/usr/bin/env python3
"""Frequency spectrum (FFT) of the waveforms in saberdaq HDF5 files.

For every channel the spectrum of each event is computed and averaged over the events,
which gives the noise spectrum of the channel (use data without pulses, e.g. Baseline.toml
runs with the periodic trigger, for a pure noise spectrum).

The result is the one-sided amplitude spectral density in ADC counts / sqrt(Hz) (--psd for
the power spectral density in ADC counts^2 / Hz). It is normalised so that the integral of
the PSD over frequency equals the variance of the waveform: the ASD of white noise with an
RMS of sigma counts sampled at fs is sigma / sqrt(fs/2).

By default the spectra are printed as a table (frequency, then one column per file and
channel). With --plot they are drawn on screen; several files are drawn on the same canvas.

usage:
    saberdaq-fft.py run.hdf5                          # table on stdout
    saberdaq-fft.py run.hdf5 > spectrum.txt
    saberdaq-fft.py run.hdf5 --plot                   # plot all channels
    saberdaq-fft.py a.hdf5 b.hdf5 --plot -c 0:0       # compare channel 0 of two runs
    saberdaq-fft.py run.hdf5 -c NaI-anode -n 500 --plot --logx
    saberdaq-fft.py run.hdf5 --segment 4096 --plot    # Welch: average 4096-sample segments
    saberdaq-fft.py a.hdf5 b.hdf5 --save fft.png      # write a PNG instead of a window
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np                                      # noqa: E402

from saberview.h5file import H5EventFile                # noqa: E402


class Spectrum:
    """Average spectrum of one channel of one file."""

    def __init__(self, path, board, channel, label):
        self.path, self.board, self.channel, self.label = path, board, channel, label
        self.freq = None            # Hz
        self.n = None               # samples per FFT
        self.psd_sum = None         # sum of the PSDs of all segments, ADC^2/Hz
        self.count = 0              # number of segments averaged
        self.events = 0             # number of events used
        self.skipped = 0            # events with a different trace length

    @property
    def name(self):
        """File name and channel label (or board:channel), for legends."""
        return f"{os.path.basename(self.path)} {self.label or f'{self.board}:{self.channel}'}"

    @property
    def psd(self):
        """Average power spectral density [ADC^2/Hz] at self.freq."""
        return self.psd_sum / self.count

    @property
    def asd(self):
        """Average amplitude spectral density [ADC/sqrt(Hz)]: square root of the average PSD."""
        return np.sqrt(self.psd)


def segments(samples, length):
    """Splits a trace into segments of `length` samples with 50 % overlap.

    Yields the whole trace if length is None or not shorter than the trace.
    """
    if length is None or length >= len(samples):
        yield samples
        return
    step = length // 2
    for start in range(0, len(samples) - length + 1, step):
        yield samples[start:start + length]


def window_function(name, n):
    """The window function `name` (hann, hamming, blackman or none) for n samples."""
    if name == "none":
        return np.ones(n)
    return {"hann": np.hanning, "hamming": np.hamming, "blackman": np.blackman}[name](n)


def add_trace(spec, samples, dt_s, args, cache):
    """Adds the PSD of one trace (all its segments) to spec.

    dt_s is the sampling period in seconds; cache keeps the window and its sum of squares per
    (window, length) so that they are computed only once. A trace whose FFT length differs
    from the first one of the channel is skipped (counted in spec.skipped).
    """
    x = np.asarray(samples, dtype=np.float64)

    # FFT length: the segment length, or the whole trace
    n = args.segment if args.segment and args.segment < len(x) else len(x)
    if spec.freq is None:
        spec.freq = np.fft.rfftfreq(n, dt_s)
        spec.n = n
    elif n != spec.n:
        spec.skipped += 1
        return

    # window w and its normalisation sum(w^2)
    key = (args.window, n)
    if key not in cache:
        w = window_function(args.window, n)
        cache[key] = (w, np.sum(w * w))
    w, w2 = cache[key]

    # periodogram of each segment, normalised so that integral(PSD df) = variance
    fs = 1.0 / dt_s
    for seg in segments(x, args.segment):
        seg = seg - seg.mean() if not args.keep_dc else seg
        X = np.fft.rfft(seg * w)
        p = (np.abs(X) ** 2) / (fs * w2)
        p[1:-1 if n % 2 == 0 else None] *= 2      # one-sided: double all but DC (and Nyquist)
        spec.psd_sum = p if spec.psd_sum is None else spec.psd_sum + p
        spec.count += 1
    spec.events += 1


def select(keys, labels, wanted):
    """Channels of a file selected by --channel (board:channel, channel number or label)."""
    if not wanted:
        return keys
    out = []
    for w in wanted:
        for k in keys:
            if w == f"{k[0]}:{k[1]}" or w == labels.get(k) \
                    or (w.isdigit() and int(w) == k[1] and k[0] == 0):
                if k not in out:
                    out.append(k)
    return out


def analyse(path, args):
    """Average spectra of the selected channels of one file; returns the non-empty Spectrum
    objects."""
    h5 = H5EventFile(path)
    try:
        # channels of the file and their labels, then the ones selected with --channel
        keys = h5.channel_keys()
        labels = {}
        for b in h5.boards:
            for row, ch in enumerate(b["channels"]):
                if row < len(b["labels"]):
                    labels[(b["index"], ch)] = b["labels"][row]
        chosen = select(keys, labels, args.channel)
        if not chosen:
            raise SystemExit(f"{path}: no channel matches {args.channel}; channels are "
                             + ", ".join(f"{b}:{c}"
                                         + (f" ({labels[(b, c)]})" if (b, c) in labels else "")
                                         for b, c in keys))
        specs = {k: Spectrum(path, k[0], k[1], labels.get(k, "")) for k in chosen}

        # events [first, last)
        first = args.first
        last = len(h5) if args.nevents is None else min(len(h5), first + args.nevents)
        if first >= len(h5):
            raise SystemExit(f"{path}: has only {len(h5)} events, "
                             f"--first {first} is beyond the end")

        cache = {}
        for i in range(first, last):
            ev = h5[i]
            for wf in ev.waveforms:
                s = specs.get((wf.board, wf.channel))
                if s is not None:
                    add_trace(s, wf.samples, wf.sampling_ns * 1e-9, args, cache)
            if args.verbose and (i - first + 1) % 1000 == 0:
                print(f"# {path}: {i - first + 1} events", file=sys.stderr)

        for s in specs.values():
            if s.skipped:
                print(f"# {path} {s.name}: skipped {s.skipped} events "
                      f"with a different trace length", file=sys.stderr)
        return [s for s in specs.values() if s.count]
    finally:
        h5.close()


def print_table(specs, args, out=sys.stdout):
    """Writes the spectra as a text table: comment lines describing the columns, then
    frequency and one column per spectrum (separate blocks if the frequencies differ)."""
    unit = "ADC^2/Hz" if args.psd else "ADC/sqrt(Hz)"
    quantity = "power spectral density" if args.psd else "amplitude spectral density"
    out.write(f"# saberdaq-fft: {quantity} in {unit}, window {args.window}"
              + (f", segments of {args.segment} samples" if args.segment else "") + "\n")
    for k, s in enumerate(specs, 1):
        out.write(f"# column {k + 1}: {s.path} board {s.board} channel {s.channel}"
                  + (f" ({s.label})" if s.label else "")
                  + f", {s.events} events, resolution {s.freq[1]:.6g} Hz\n")

    # one table if all spectra have the same frequencies
    same_grid = all(len(s.freq) == len(specs[0].freq) and np.allclose(s.freq, specs[0].freq)
                    for s in specs)
    if same_grid:
        out.write("# frequency_Hz " + " ".join(f"col{k + 2}" for k in range(len(specs))) + "\n")
        cols = [specs[0].freq] + [s.psd if args.psd else s.asd for s in specs]
        np.savetxt(out, np.column_stack(cols), fmt="%.6e")
    else:
        # different trace lengths or sampling rates: one block per spectrum (gnuplot "index")
        for k, s in enumerate(specs):
            if k:
                out.write("\n\n")
            out.write(f"# frequency_Hz col{k + 2}\n")
            np.savetxt(out, np.column_stack([s.freq, s.psd if args.psd else s.asd]),
                       fmt="%.6e")


def plot(specs, args):
    """Draws all spectra on one log-scale plot, on screen or into args.save."""
    import matplotlib
    if args.save:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(10, 6))
    unit_x = {"Hz": 1.0, "kHz": 1e3, "MHz": 1e6}[args.unit]
    for s in specs:
        y = s.psd if args.psd else s.asd
        f = s.freq / unit_x
        sel = f > 0 if args.logx else slice(None)      # f = 0 cannot be shown on a log axis
        ax.plot(f[sel], y[sel], lw=0.8, label=f"{s.name} ({s.events} ev)")
    ax.set_xlabel(f"frequency [{args.unit}]")
    ax.set_ylabel("PSD [ADC$^2$/Hz]" if args.psd else r"ASD [ADC/$\sqrt{\mathrm{Hz}}$]")
    ax.set_yscale("log")
    if args.logx:
        ax.set_xscale("log")
    ax.grid(True, which="both", alpha=0.3)
    ax.legend(fontsize=8)
    ax.set_title("saberdaq noise spectrum"
                 + (f" (segments of {args.segment})" if args.segment else ""))
    fig.tight_layout()


    if args.save:
        fig.savefig(args.save, dpi=150)
        print(f"saved {args.save}", file=sys.stderr)
    else:
        plt.show()


def main():
    """Parses the command line, computes the spectra and prints or plots them."""
    # first docstring line as description, the rest (details and examples) after the options
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0],
                                 epilog="\n".join(__doc__.split("\n")[1:]),
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+", help="HDF5 file(s) written by SaberHDF5Recorder")
    ap.add_argument("-c", "--channel", action="append",
                    help="channel to use, as board:channel (0:1), channel number of board 0, "
                         "or label; repeatable (default: all channels)")
    ap.add_argument("-n", "--nevents", type=int, help="number of events per file (default: all)")
    ap.add_argument("--first", type=int, default=0, help="first event to use (default 0)")
    ap.add_argument("--segment", type=int, metavar="N",
                    help="average segments of N samples with 50%% overlap (Welch); "
                         "default: whole trace")
    ap.add_argument("--window", choices=["hann", "hamming", "blackman", "none"], default="hann",
                    help="window function (default hann)")
    ap.add_argument("--psd", action="store_true",
                    help="power spectral density instead of amplitude")
    ap.add_argument("--keep-dc", action="store_true",
                    help="do not subtract the mean of each trace")
    ap.add_argument("--plot", action="store_true",
                    help="draw the spectra on screen instead of printing them")
    ap.add_argument("--save", metavar="FILE",
                    help="draw the spectra into an image file (PNG, PDF, ...)")
    ap.add_argument("--logx", action="store_true", help="logarithmic frequency axis")
    ap.add_argument("--unit", choices=["Hz", "kHz", "MHz"], default="MHz",
                    help="frequency unit of the plot")
    ap.add_argument("-v", "--verbose", action="store_true", help="report progress on stderr")
    args = ap.parse_args()

    if args.segment is not None and args.segment < 8:
        ap.error("--segment must be at least 8 samples")
    if args.nevents is not None and args.nevents < 1:
        ap.error("--nevents must be positive")

    specs = []
    for path in args.files:
        if not os.path.exists(path):
            ap.error(f"{path}: no such file")
        specs += analyse(path, args)
    if not specs:
        raise SystemExit("no waveforms found")

    if args.plot or args.save:
        plot(specs, args)
    else:
        try:
            print_table(specs, args)
            sys.stdout.flush()
        except BrokenPipeError:         # output piped into head, less, ...
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


if __name__ == "__main__":
    main()
