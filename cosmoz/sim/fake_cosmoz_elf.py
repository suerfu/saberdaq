#!/usr/bin/env python3
"""Stand-in for the vendor's /cosmoz.elf, for testing the "console" driver without a board.

Imitates the output documented at https://www.cosmoz.jp/usage/capture.html (text of "capture")
and https://www.cosmoz.jp/tutorial/fileformat.html (event files). Every invocation is appended
to $CSZ_FAKE_DIR/commands.log; event files are written to the same directory.
"""

import math
import os
import random
import struct
import sys
import time

DIR = os.environ.get("CSZ_FAKE_DIR", "/tmp")


def wave(ch, n, t0, amp):
    return [int(8192 + 100 * (ch + 1) + random.gauss(0, 2)
                - (amp * math.exp(-(i - t0) / 30) if i >= t0 else 0)) for i in range(n)]


def setting(key, default):
    """Last value of key= given to the pretrig command."""
    with open(os.path.join(DIR, "commands.log")) as f:
        for line in f:
            for w in line.split():
                if line.startswith("pretrig") and w.startswith(key + "="):
                    default = int(w.split("=")[1])
    return default


def capture(length, opts):
    mask = int(opts.get("ch", "0xf"), 16)
    channels = [c for c in range(8) if mask >> c & 1]
    if opts.get("trig") in ("mesunit", "event"):
        pre, post = setting("pre", 16), setting("post", 100)
        out = bytearray(448 + 128)
        struct.pack_into("<H", out, 0, 0x21C5)
        struct.pack_into("<H", out, 448, 0xC0C5)
        for k in range(20):
            t = (1 << 32) + k * 1000000
            for c in channels:
                w = wave(c, pre + post, pre, 1000)
                out += struct.pack("<HHHHHHHHHHHH", c << 4 | 1, len(w), t & 0xFFFF, t >> 16 & 0xFFFF, t >> 32,
                                   1000, 70000 & 0xFFFF, 70000 >> 16, 8192 + 100 * (c + 1), 12, 0, 0)
                out += struct.pack(f"<{len(w)}H", *w)
        with open(os.path.join(DIR, opts["file"]), "wb") as f:
            f.write(out)
        print("capture success.")
        return
    if os.environ.get("CSZ_FAKE_NO_TRIGGER"):
        time.sleep(int(opts["timeout"]) / 1000)
        print("capture timeout.")
        return
    n = length * int(opts.get("maxseq", 1))
    pre = setting("pre", 16)
    data = [sum((wave(c, length, pre, 1000) for _ in range(n // length)), []) for c in channels]
    print("capture success.\n#Cosmo-Z RawData Text Format 0.7\n#xtitle=[us]")
    print(f"#sampling_rate=125.000000\n#chmask={mask:x}\n#resolution=14\n#step chs={len(channels)}\n------------")
    for i in range(n):
        print(f"{i:6d} " + " ".join(f"{d[i]:6d}" for d in data))


def main():
    args = sys.argv[1:]
    with open(os.path.join(DIR, "commands.log"), "a") as f:
        f.write(" ".join(args) + "\n")
    if args[:1] == ["capture"]:
        capture(int(args[1]), dict(a.split("=", 1) for a in args[2:]))
    elif args == ["fpgav"]:
        print("23070908")
    elif args == ["xadc"]:
        print("tempe=60.348486, vccint=1.005615, vccddro=1.489014, vccaux=1.797363")


main()
