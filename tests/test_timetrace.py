"""Run: python -m unittest discover -s tests -v"""
import datetime as dt
import runpy
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
App = runpy.run_path(str(ROOT / "WinKit.pyw"))["App"]

class TimeTraceTests(unittest.TestCase):
    def setUp(self):
        self.app = App.__new__(App)
        self.app.db = sqlite3.connect(":memory:")
        self.app.db.execute("CREATE TABLE usage(day TEXT, app TEXT, seconds REAL, PRIMARY KEY(day,app))")
        self.app.db.execute("CREATE TABLE usage_segments(id INTEGER PRIMARY KEY, day TEXT, app TEXT, start REAL, end REAL, seconds REAL)")
        self.app.trace_segment = None
        self.app.trace_previous = None

    def tearDown(self):
        self.app.db.close()

    def sample(self, when, name, delta=2):
        with patch("time.time", return_value=when.timestamp()):
            self.app.trace_record(name, delta)

    def test_period_boundaries(self):
        day = dt.date(2026, 12, 31)
        self.assertEqual(App.period_bounds(day, "日"), (day, dt.date(2027, 1, 1)))
        self.assertEqual(App.period_bounds(day, "周"), (dt.date(2026,12,28), dt.date(2027,1,4)))
        self.assertEqual(App.period_bounds(day, "月"), (dt.date(2026,12,1), dt.date(2027,1,1)))
        self.assertEqual(App.period_bounds(dt.date(2028,2,29), "月")[1], dt.date(2028,3,1))

    def test_merge_and_idle_gap(self):
        t = dt.datetime(2026,12,7,10,0,2)
        self.sample(t, "editor.exe")
        self.sample(t+dt.timedelta(seconds=2), "editor.exe")
        self.sample(t+dt.timedelta(seconds=4), None)
        self.sample(t+dt.timedelta(seconds=6), "editor.exe")
        rows = self.app.db.execute("SELECT seconds FROM usage_segments ORDER BY start").fetchall()
        self.assertEqual(rows, [(4.0,), (2.0,)])
        self.assertEqual(self.app.db.execute("SELECT seconds FROM usage").fetchone()[0], 6)
        self.assertEqual(self.app.trace_hours(t.date())[10], 6)

    def test_midnight_split(self):
        self.sample(dt.datetime(2026,12,8,0,0,1), "editor.exe", 2)
        rows = self.app.db.execute("SELECT day,seconds FROM usage ORDER BY day").fetchall()
        self.assertEqual(rows, [("2026-12-07",1.0), ("2026-12-08",1.0)])
        self.assertEqual(self.app.trace_hours(dt.date(2026,12,7))[23], 1)
        self.assertEqual(self.app.trace_hours(dt.date(2026,12,8))[0], 1)

    def test_legacy_aggregate_retained(self):
        self.app.db.execute("INSERT INTO usage VALUES('2026-12-07','editor.exe',60)")
        self.sample(dt.datetime(2026,12,7,10,0,2), "editor.exe")
        self.assertEqual(self.app.db.execute("SELECT seconds FROM usage").fetchone()[0], 62)
        self.assertEqual(sum(self.app.trace_hours(dt.date(2026,12,7))), 2)

    def test_previous_sample_attribution_and_gaps(self):
        t=dt.datetime(2026,12,7,10,0,0).timestamp()
        self.app.trace_sample("editor.exe",10,t)
        self.app.trace_sample("browser.exe",11,t+1)
        self.app.trace_sample("browser.exe",12,t+2)
        self.app.trace_sample(None,13,t+3)
        self.app.trace_sample("browser.exe",14,t+4)
        self.app.trace_sample("browser.exe",30,t+20)
        self.app.trace_sample("browser.exe",31,t+200)
        self.app.trace_sample("browser.exe",32,t+201)
        rows=dict(self.app.db.execute("SELECT app,seconds FROM usage"))
        self.assertEqual(rows,{"editor.exe":1.0,"browser.exe":2.0})

    def test_app_filtered_color_buckets_and_legacy(self):
        day=dt.date(2026,12,7)
        bounds=(day.isoformat(),(day+dt.timedelta(days=1)).isoformat())
        self.app.db.execute("INSERT INTO usage VALUES(?,?,?)",(day.isoformat(),"editor.exe",60))
        self.sample(dt.datetime(2026,12,7,11,0,1),"editor.exe",2)
        self.sample(dt.datetime(2026,12,7,11,0,3),"browser.exe",2)
        buckets=self.app.trace_hour_parts(day)
        self.assertEqual(buckets[10],{"editor.exe":1.0})
        self.assertEqual(buckets[11],{"editor.exe":1.0,"browser.exe":2.0})
        self.assertEqual(self.app.trace_hours(day,"editor.exe")[11],1)
        self.assertEqual(self.app.trace_day_parts(bounds,"editor.exe"),{day.isoformat():{"editor.exe":62.0}})
        self.assertEqual(self.app.trace_coverage(bounds,"editor.exe"),2)
        rows=self.app.trace_segments(bounds,"editor.exe")
        self.assertTrue(all(row[2]=="editor.exe" for row in rows))
        self.assertEqual(len(self.app.trace_day_strip(day,rows)),1)
        self.assertEqual(App.app_color("editor.exe"),App.app_color("EDITOR.EXE"))

    def test_sources_compile(self):
        for name in ("WinKit.pyw", "EyeBreak/EyeBreak.pyw"):
            path = ROOT / name
            compile(path.read_bytes(), str(path), "exec")

if __name__ == "__main__":
    unittest.main()
