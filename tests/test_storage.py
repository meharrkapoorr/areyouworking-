import csv
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from lockin.attention import Totals
from lockin.storage import SessionLog, week_bounds


class StorageTests(unittest.TestCase):
    def test_checkpoints_upsert_summary_and_export(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            log = SessionLog(folder / "sessions.sqlite3")
            start = datetime.fromisoformat("2026-02-09T22:00:00-08:00")
            log.save("first", start, Totals(study=10, focused=10), False)
            log.save("first", start, Totals(study=30, focused=20, distracted=8, uncertain=2,
                                           phones=1, longest_focus=20, focus_periods=1), True)
            log.save("second", start.replace(day=11), Totals(study=20, focused=20, longest_focus=10), True)
            daily_count, daily = log.summary(start.date(), start.date())
            self.assertEqual(daily_count, 1)
            self.assertEqual(daily.study, 30)
            self.assertAlmostEqual(daily.focus_percentage, 100 * 20 / 30)
            count, totals = log.summary(*week_bounds(date(2026, 2, 11)))
            self.assertEqual(count, 2)
            self.assertEqual(totals.focused, 40)
            self.assertEqual(totals.longest_focus, 20)
            self.assertEqual(totals.phones, 1)
            log.export(folder / "sessions.csv")
            with (folder / "sessions.csv").open() as file:
                rows = list(csv.DictReader(file))
            self.assertEqual([row["finished"] for row in rows], ["1", "1"])
            self.assertEqual(rows[0]["focus_percentage"], "66.67")


if __name__ == "__main__":
    unittest.main()
