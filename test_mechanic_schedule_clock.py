import unittest
from datetime import datetime, timezone
from mechanic_schedule_clock import due_day, next_send, schedule_day

class ClockTests(unittest.TestCase):
    def test_sunday_to_thursday_evening_returns_next_working_day(self):
        for day in (11, 12, 13, 14, 15):
            now = datetime(2026, 10, day, 19)
            self.assertEqual(due_day(now),schedule_day(now))
            self.assertLess(due_day(now).weekday(),5)
        for day in (16, 17):
            self.assertIsNone(due_day(datetime(2026, 10, day, 19)))

    def test_summer_and_winter_use_romanian_seven_pm(self):
        self.assertEqual(due_day(datetime(2026,10,14,16,tzinfo=timezone.utc)).isoformat(),'2026-10-15')
        self.assertEqual(due_day(datetime(2026,12,14,17,tzinfo=timezone.utc)).isoformat(),'2026-12-15')
        self.assertIsNone(due_day(datetime(2026,10,14,15,59,tzinfo=timezone.utc)))
        self.assertIsNone(due_day(datetime(2026,10,14,16,20,tzinfo=timezone.utc)))

    def test_weekend_next_send_is_sunday_evening_for_monday(self):
        for day in (16,17,18):
            due=next_send(datetime(2026,10,day,10))
            self.assertEqual(due.isoformat(),'2026-10-18T19:00:00+03:00')
            self.assertEqual(schedule_day(due).isoformat(),'2026-10-19')

    def test_morning_is_never_due_and_retry_window_is_bounded(self):
        for hour in (7,8,9,18):
            self.assertIsNone(due_day(datetime(2026,12,14,hour)))
        self.assertIsNotNone(due_day(datetime(2026,12,14,19,19,59)))
        self.assertIsNone(due_day(datetime(2026,12,14,19,20)))
        self.assertIsNone(due_day(datetime(2026,12,14,20)))

    def test_next_send_at_boundary_and_across_dst(self):
        self.assertEqual(next_send(datetime(2026,10,15,19)).isoformat(),'2026-10-18T19:00:00+03:00')
        self.assertEqual(next_send(datetime(2026,3,28,12)).isoformat(),'2026-03-29T19:00:00+03:00')
        self.assertEqual(next_send(datetime(2026,10,24,12)).isoformat(),'2026-10-25T19:00:00+02:00')
