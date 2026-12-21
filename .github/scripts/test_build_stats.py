"""Regression checks for the profile's streak counts and visible labels."""

import unittest
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from unittest.mock import patch

import build_stats as stats


class StreakTests(unittest.TestCase):
    def test_streak_survives_midnight_but_not_a_missed_day(self):
        end = date(2027, 1, 1)
        counts = {end - timedelta(days=i): n for i, n in enumerate([5, 1, 4])}
        today = end + timedelta(days=1)
        counts[today] = 0
        profile = {"created": min(counts), "languages": [], "public_repos": 1, "stars": 0}

        for theme in stats.THEMES:
            with self.subTest(theme=theme):
                svg = ET.fromstring(stats.build_svg(theme, profile, counts, today))
                labels = [node.text for node in svg.findall("{http://www.w3.org/2000/svg}text")]
                self.assertEqual(labels.count("3 days"), 2)
                self.assertEqual(labels.count("30 Dec 2026 – 1 Jan 2027"), 2)

        tomorrow = today + timedelta(days=1)
        self.assertEqual(stats.compute_streaks(counts, tomorrow)["current"], 0)
        counts[tomorrow] = 7
        streak = stats.compute_streaks(counts, tomorrow)
        self.assertEqual(streak["current"], 1)
        self.assertEqual(streak["longest"], 3)

    def test_missing_calendar_cell_cannot_reset_the_published_streak(self):
        partial = (
            '<td data-date="2026-12-20" id="day-20"></td>'
            '<tool-tip for="day-20">7 contributions on December 20th</tool-tip>'
        )
        with patch.object(stats, "request", return_value=partial):
            with self.assertRaisesRegex(RuntimeError, "Incomplete contribution calendar"):
                stats.fetch_contributions(date(2026, 12, 20), date(2026, 12, 21))


if __name__ == "__main__":
    unittest.main()
