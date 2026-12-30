# SPDX-License-Identifier: GPL-2.0-only
"""Offline clock checks with explicit wall times and monotonic timestamps."""

from pathlib import Path
import runpy
import unittest


CLOCK = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "compact/apps/clock.py")
)
Counter = CLOCK["Counter"]
SECOND = CLOCK["SECOND"]
utc = CLOCK["utc"]
next_tick_ms = CLOCK["next_tick_ms"]
stopwatch_text = CLOCK["stopwatch_text"]
timer_text = CLOCK["timer_text"]


class ClockTests(unittest.TestCase):
    def test_utc_midnight_and_leap_day(self):
        before, date = utc(1709251199)
        after, tomorrow = utc(1709251200)
        self.assertEqual(before, "23:59:59")
        self.assertEqual(after, "00:00:00")
        self.assertIn("29", date)
        self.assertIn("2024", date)
        self.assertIn("01", tomorrow)
        self.assertNotEqual(date, tomorrow)

    def test_unset_or_out_of_range_clock(self):
        self.assertEqual(utc(0)[0], "00:00:00")
        self.assertIn("1970", utc(0)[1])
        self.assertEqual(utc(10**40), ("--:--:--", "Date unavailable"))

    def test_rounding_and_rollover(self):
        self.assertEqual(stopwatch_text(0), "00:00.0")
        self.assertEqual(stopwatch_text(60 * SECOND - 1), "00:59.9")
        self.assertEqual(stopwatch_text(3600 * SECOND), "1:00:00.0")
        self.assertEqual(stopwatch_text(86401 * SECOND), "24:00:01.0")
        self.assertEqual(timer_text(0), "00:00")
        self.assertEqual(timer_text(1), "00:01")
        self.assertEqual(timer_text(60 * SECOND), "01:00")
        self.assertEqual(timer_text(60 * SECOND + 1), "01:01")

    def test_refresh_aligns_to_nearest_visible_digit(self):
        self.assertEqual(next_tick_ms(0), 1000)
        self.assertEqual(next_tick_ms(0, 0), 100)
        self.assertEqual(next_tick_ms(0, timer_ns=SECOND * 2), 1000)
        self.assertEqual(next_tick_ms(0, timer_ns=SECOND + 20_000_001), 21)
        self.assertEqual(next_tick_ms(950_000_000, 0, SECOND), 50)
        self.assertEqual(next_tick_ms(0, 10_000_000, 40_000_000), 40)
        self.assertEqual(next_tick_ms(SECOND - 1), 10)

    def test_pause_resume_preserves_subseconds_and_reset_stops(self):
        watch = Counter()
        self.assertEqual(watch.action, "Start")
        watch.toggle(0)
        self.assertEqual(watch.action, "Pause")
        watch.toggle(SECOND + 17)
        self.assertEqual(watch.action, "Resume")
        self.assertEqual(watch.elapsed(50 * SECOND), SECOND + 17)
        watch.toggle(51 * SECOND)
        self.assertEqual(watch.elapsed(65 * SECOND), 15 * SECOND + 17)
        watch.reset()
        self.assertTrue(watch.ready)
        self.assertEqual(watch.elapsed(70 * SECOND), 0)

    def test_timer_rejects_empty_start_and_overflow(self):
        timer = Counter(countdown=True)
        timer.toggle(0)
        self.assertTrue(timer.ready)
        self.assertFalse(timer.finished)
        timer.add(-5)
        self.assertEqual(timer.limit, 0)
        timer.add(5999)
        self.assertFalse(timer.can_add(1))
        timer.add(1)
        self.assertEqual(timer_text(timer.limit), "99:59")
        timer.reset()
        self.assertEqual(timer.limit, 0)

    def test_independent_timer_after_idle(self):
        watch, timer = Counter(), Counter(countdown=True)
        timer.add(60)
        timer.add(10)
        watch.toggle(0)
        timer.toggle(SECOND)
        self.assertFalse(timer.can_add(1))
        self.assertEqual(timer.elapsed(71 * SECOND - 1), 70 * SECOND - 1)
        self.assertFalse(timer.finished)
        self.assertEqual(timer.elapsed(600 * SECOND), 70 * SECOND)
        self.assertTrue(timer.finished)
        self.assertEqual(timer.action, "Again")
        self.assertEqual(watch.elapsed(601 * SECOND), 601 * SECOND)
        timer.toggle(602 * SECOND)
        self.assertFalse(timer.finished)
        self.assertEqual(timer.elapsed(603 * SECOND), SECOND)

    def test_timer_resume_exact_deadline_reset_then_clear(self):
        timer = Counter(countdown=True)
        timer.add(10)
        timer.toggle(0)
        timer.toggle(5 * SECOND)
        timer.add(60)
        self.assertEqual(timer.limit, 10 * SECOND)
        self.assertEqual(timer.elapsed(100 * SECOND), 5 * SECOND)
        timer.toggle(100 * SECOND)
        self.assertEqual(timer.elapsed(105 * SECOND), 10 * SECOND)
        self.assertTrue(timer.finished)
        timer.reset()
        self.assertTrue(timer.ready)
        self.assertEqual(timer.limit, 10 * SECOND)
        timer.reset()
        self.assertEqual(timer.limit, 0)

    def test_pause_after_deadline_does_not_restart(self):
        timer = Counter(countdown=True)
        timer.add(1)
        timer.toggle(0)
        timer.toggle(SECOND + 1)
        self.assertTrue(timer.finished)
        self.assertIsNone(timer.started)
        self.assertEqual(timer.elapsed(8 * SECOND), SECOND)


if __name__ == "__main__":
    unittest.main()
