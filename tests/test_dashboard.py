"""Exercise the real dashboard without creating a tray, hooks, or user data."""
import runpy
import sqlite3
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import Mock

App = runpy.run_path(str(Path(__file__).resolve().parents[1] / "WinKit.pyw"))["App"]


class DashboardTests(unittest.TestCase):
    def setUp(self):
        app = self.app = App.__new__(App)
        app.trace_selected_app = None
        app.db = sqlite3.connect(":memory:")
        self.addCleanup(app.db.close)
        app.db.execute("CREATE TABLE usage(day TEXT, app TEXT, seconds REAL)")
        app.db.execute("CREATE TABLE usage_segments(day TEXT, app TEXT, start REAL, end REAL, seconds REAL)")
        app.db.executemany("INSERT INTO usage VALUES('2026-01-02', ?, ?)", [("a.exe", 60), ("b.exe", 90)])

    def test_drill_down_and_clear(self):
        app = self.app
        for name in ("trace_mode", "trace_date", "trace_summary", "trace_comparison",
                     "trace_range", "trace_note", "trace_filter_label", "clear_button",
                     "trace_apps", "trace_times", "draw_trace_chart"):
            setattr(app, name, Mock())
        app.trace_times.get_children.return_value = []
        app.trace_apps.get_children.return_value = []
        app.trace_mode.get.return_value = "日"
        app.trace_date.get.return_value = "2026-01-02"
        app.trace_apps.selection.return_value = ("app:a.exe",)
        app.trace_apps.item.return_value = ("a.exe",)
        app.trace_select_app()
        app.trace_summary.set.assert_called_with("00:01:00")
        app.trace_filter_label.set.assert_called_with("a.exe")
        app.clear_button.state.assert_called_with(["!disabled"])
        app.trace_clear_filter()
        app.trace_summary.set.assert_called_with("00:02:30")
        app.clear_button.state.assert_called_with(["disabled"])

    def test_time_panel_at_minimum_size(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        app = self.app
        app.dashboard_style(root)
        root.geometry("436x515")
        app.timeline(root)
        # Windows maps a toplevel via window-manager events, not idle layout alone.
        root.deiconify()
        root.update()
        app.trace_date.set("2026-01-02")
        for mode in ("日", "周", "月"):
            app.trace_mode.set(mode)
            app.trace_view()
            root.update()
            for name, tree in (("apps", app.trace_apps), ("times", app.trace_times)):
                frame = tree.master
                details = (f"{mode}/{name} root={root.winfo_geometry()} state={root.state()} "
                           f"mapped={root.winfo_ismapped()} scaling={root.tk.call('tk', 'scaling')} "
                           f"tables={frame.master.winfo_geometry()} frame={frame.winfo_geometry()} "
                           f"tree={tree.winfo_geometry()} mapped={tree.winfo_ismapped()}")
                self.assertTrue(tree.winfo_ismapped(), details)
                self.assertGreaterEqual(tree.winfo_height(), 54, details)
                self.assertLessEqual(tree.winfo_rooty() + tree.winfo_height(),
                                     root.winfo_rooty() + root.winfo_height(), details)
            self.assertEqual(app.trace_summary.get(), "00:02:30")
