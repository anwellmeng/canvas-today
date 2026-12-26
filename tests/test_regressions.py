"""Cases found in code review."""

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from canvas_today import classify, courses, feed

TZ = ZoneInfo("America/Chicago")


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def read(self) -> bytes:
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        return None


class FetchGuard(unittest.TestCase):
    def test_non_calendar_response_keeps_cache(self):
        with tempfile.TemporaryDirectory() as d:
            cache = Path(d) / "feed_cache.ics"
            cache.write_text("BEGIN:VCALENDAR\nEND:VCALENDAR\n")
            with mock.patch("urllib.request.urlopen",
                            return_value=FakeResponse(b"<html>Sign in</html>")):
                text, stale = feed.fetch_feed("https://example.invalid/x.ics", cache)
            self.assertTrue(stale)
            self.assertIn("BEGIN:VCALENDAR", text)
            self.assertIn("BEGIN:VCALENDAR", cache.read_text())


    def test_retries_before_falling_back(self):
        import urllib.error
        with tempfile.TemporaryDirectory() as d:
            cache = Path(d) / "feed_cache.ics"
            ok = FakeResponse(b"BEGIN:VCALENDAR\nEND:VCALENDAR\n")
            with mock.patch("urllib.request.urlopen",
                            side_effect=[urllib.error.URLError("down"), ok]) as m:
                text, stale = feed.fetch_feed("https://example.invalid/x.ics", cache,
                                              retries=2, retry_wait=0)
            self.assertFalse(stale)
            self.assertEqual(m.call_count, 2)


class SimilarTitles(unittest.TestCase):
    def test_token_subset(self):
        self.assertTrue(classify._similar("Midterm 1", "Midterm Exam 1"))
        self.assertFalse(classify._similar("Midterm 1", "Midterm 2"))
        self.assertFalse(classify._similar("Homework 3", "Homework 4"))


class Keywords(unittest.TestCase):
    def test_trailing_star_is_a_prefix(self):
        self.assertTrue(classify._kw_in("zybooks*", "zyBooksW11"))
        self.assertFalse(classify._kw_in("zybooks", "zyBooksW11"))
        self.assertFalse(classify._kw_in("ps*", "steps"))


class IgnoreTitles(unittest.TestCase):
    def test_ignored_titles_are_dropped(self):
        from canvas_today.config import load_config
        from canvas_today.pipeline import build_report
        from .helpers import NOW, make_root
        with tempfile.TemporaryDirectory() as d:
            root = make_root(Path(d))
            before = build_report(load_config(root), NOW, offline=True)
            with (root / "config.toml").open("a") as f:
                f.write('ignore_titles = ["lecture: graphs"]\n')
            after = build_report(load_config(root), NOW, offline=True)
        titles = lambda r: {x.classified.item.title for x in r.ranked}  # noqa: E731
        self.assertIn("Lecture: Graphs", titles(before))
        self.assertNotIn("Lecture: Graphs", titles(after))
        self.assertEqual(after.feed_count, before.feed_count - 1)


class CourseFiles(unittest.TestCase):
    def test_wrong_shape_is_reported_not_raised(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "bad.toml").write_text(
                'code = "X 1"\nname = "X"\nmatch = ["X 1"]\ncategory = "oops"\n')
            loaded, problems = courses.load_courses(Path(d), TZ)
            self.assertEqual(loaded, [])
            self.assertEqual(len(problems), 1)

    def test_offset_datetime_is_converted(self):
        when = datetime(2026, 11, 20, 1, 0, tzinfo=timezone.utc)
        course = courses.Course("X 1", "X", ("X 1",),
                                events=(courses.SyllabusEvent("Quiz", when),))
        item = courses.syllabus_items(course, TZ)[0]
        self.assertEqual(item.due.hour, 19)
        self.assertEqual(item.due.day, 19)


if __name__ == "__main__":
    unittest.main()


class Extensions(unittest.TestCase):
    def test_extension_moves_due_date_and_flags_item(self):
        course = courses.Course("CS 1", "X", ("COMPSCI 1",), extensions=(
            courses.Extension("Report", datetime(2026, 11, 11, 22, 0)),))
        item = feed.Item("u", "Final Report", "FA26 COMPSCI 1 001",
                         datetime(2026, 11, 9, 22, 0, tzinfo=TZ), False, None, "feed", "assignment")
        out = courses.apply_extensions([classify.classify(item, [course])], TZ)[0]
        self.assertEqual(out.item.due, datetime(2026, 11, 11, 22, 0, tzinfo=TZ))
        self.assertTrue(out.item.extended)


class WeekdaySchedule(unittest.TestCase):
    def test_weekdays_only_plist(self):
        import plistlib
        from canvas_today import schedule
        data = plistlib.loads(schedule.build_plist(
            Path("/py"), Path("/r"), 10, 0, Path("/r/log"), weekdays_only=True))
        self.assertEqual([d["Weekday"] for d in data["StartCalendarInterval"]], [1, 2, 3, 4, 5])
