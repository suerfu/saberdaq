"""Trigger rate from the V1720 event counter and trigger time tag.

The live stream sends only a sample of the events (at most one per update_interval), so the
rate cannot be computed from the number of events received. Instead, between two events the
board's event counter tells how many triggers were accepted, and its trigger time tag how
much time passed on the board's own clock:

    rate = (counter_last - counter_first) / (time_last - time_first)

averaged over a sliding window. The counter has 24 bits and the time tag 31 bits of 8 ns,
so it wraps every 17.18 s; the wrap-arounds are undone by taking differences modulo 2^24 and 2^31.

A difference of time tags is unambiguous only if less than one wrap period passed. A coarse
clock (arrival time in the viewer, or the readout timestamp in a file) tells when that is not
sure: if two events are more than half a period apart (a pause, a gap in the data or a jump of
the computer clock), that interval is left out, so the rate is the rate while triggering. Only
when there are no short intervals at all (rates below ~0.1/s) the coarse clock is used instead.
"""

import collections
import math

TTT_TICK_S = 8e-9                   # V1720 trigger time tag: 125 MHz
TTT_MODULUS = 2 ** 31
TTT_PERIOD_S = TTT_MODULUS * TTT_TICK_S
COUNTER_MODULUS = 2 ** 24


class TriggerRate:
    """Sliding-window trigger rate of one board, fed one event at a time with add().

    Two kinds of intervals between consecutive events are summed separately: "precise" ones,
    measured with the trigger time tag, and "coarse" ones (gaps longer than half a time tag
    period), measured with the coarse clock. rate() uses the precise sums when there are any.
    """

    def __init__(self, window=5.0):
        self.window = window        # seconds of coarse time (or board time) to average over
        self.reset()

    def reset(self):
        """Forgets all events added so far."""
        self.prev = None            # (index, counter, ttt, coarse_s) of the last event added
        # cumulative sums at each event: (position, precise time, triggers, coarse time, triggers)
        self.points = collections.deque()
        self.clock = 0.0            # position along the window axis
        # running totals: [precise time, triggers in it, coarse time, triggers in it]
        self.sums = [0.0, 0, 0.0, 0]

    def add(self, counter, ttt, coarse_s=None, index=None):
        """Adds one event (in the order received). coarse_s: arrival time or timestamp [s]."""
        if counter is None or ttt is None:
            return
        counter, ttt = int(counter), int(ttt)

        if self.prev is not None:
            p_index, p_counter, p_ttt, p_coarse = self.prev
            if index is not None and p_index is not None and index < p_index:
                self.reset()        # event numbers start again: a new run
            else:
                # differences modulo the counter widths undo the wrap-arounds
                dt = ((ttt - p_ttt) % TTT_MODULUS) * TTT_TICK_S
                n = (counter - p_counter) % COUNTER_MODULUS
                gap = None if coarse_s is None or p_coarse is None else coarse_s - p_coarse
                if gap is None or gap < TTT_PERIOD_S / 2:
                    self.sums[0] += dt          # time tag difference is unambiguous
                    self.sums[1] += n
                    self.clock += dt if gap is None else max(gap, 0.0)
                else:
                    self.sums[2] += gap         # long gap: only the coarse clock knows
                    self.sums[3] += n
                    self.clock += gap

        self.prev = (index, counter, ttt, coarse_s)
        self.points.append((self.clock, *self.sums))

        # drop the oldest points while the second-oldest is still a full window back
        while len(self.points) > 2 and self.clock - self.points[1][0] >= self.window:
            self.points.popleft()

    def _diff(self):
        """Change of the cumulative sums from the oldest to the newest point, or None."""
        if len(self.points) < 2:
            return None
        a, b = self.points[0], self.points[-1]
        # span, precise time, triggers, coarse time, triggers
        return [y - x for x, y in zip(a, b)]

    def rate(self):
        """Triggers per second over the window, or None if not enough data."""
        d = self._diff()
        if d is None:
            return None
        if d[1] > 0:
            return d[2] / d[1]
        if d[3] > 0:
            return d[4] / d[3]
        return None

    def span(self):
        """Seconds the current rate is averaged over."""
        d = self._diff()
        return 0.0 if d is None else (d[1] if d[1] > 0 else d[3])


def board_timing(event):
    """(counter, trigger_time_tag) of the first board of an event that has both, or (None, None)."""
    for b in sorted(event.boards):
        info = event.boards[b] or {}
        if info.get("counter") is not None and info.get("trigger_time_tag") is not None:
            return info["counter"], info["trigger_time_tag"]
    return None, None


def format_rate(r):
    """A rate in triggers/s as short text: "3.14 /s", "250 /s", "12.5 k/s", or "—" if unknown."""
    if r is None or not math.isfinite(r):
        return "—"
    if r >= 1e4:
        return f"{r / 1e3:.1f} k/s"
    return f"{r:.3g} /s" if r < 100 else f"{r:.0f} /s"
