"""Exercise EyeBreak's actual timer and rendering methods with a fake desktop."""
import ast
import math
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

SOURCE = Path(__file__).resolve().parents[1] / "EyeBreak" / "EyeBreak.pyw"

def build_app(clock, desktop, idle):
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    wanted = {"App", "fmt", "fmt_reminder", "DEFAULT", "KINDS", "LOCK_RESET_SECONDS", "TEXT", "BG"}
    body = []
    for node in tree.body:
        if getattr(node, "name", None) in wanted:
            body.append(node)
        elif isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id in wanted for t in node.targets
        ):
            body.append(node)
    ns = dict(time=SimpleNamespace(monotonic=lambda: clock[0]), math=math,
              desktop_available=lambda: desktop[0], idle_seconds=lambda: idle[0])
    exec(compile(ast.Module(body=body, type_ignores=[]), str(SOURCE), "exec"), ns)
    app = ns["App"].__new__(ns["App"])
    app.cfg = dict(ns["DEFAULT"], look_min=1, look_sec=2)
    app.enabled = lambda q: q == "look"
    app.elapsed = dict.fromkeys(ns["KINDS"], 0.0)
    app.root, app.overlay, app.notice = Mock(), Mock(), Mock()
    app.update_dashboard = Mock()
    app.last = app.last_ui = clock[0]
    app.active = app.preview = app.locked_since = app.unlocked_at = None
    app.next_idle = 0
    app.error = ""
    app.paused = app.idle = app.was_idle = app.overlay_failed = app.dismiss_requested = False
    return app


class EyeBreakReminderTests(unittest.TestCase):
    def setUp(self):
        self.clock, self.desktop, self.idle = [100.0], [True], [0.0]
        self.app = build_app(self.clock, self.desktop, self.idle)

    def advance(self, seconds):
        self.clock[0] += seconds
        self.app.tick()

    def trigger(self):
        self.app.elapsed["look"] = 59.0
        self.advance(1)
        self.assertEqual(self.app.active, ("look", 103.0))
        self.app.notice.show.assert_called_with("00:02")

    def test_due_then_zero_keeps_both_reminder_and_visible_overlay(self):
        self.trigger()
        self.advance(2)
        self.assertIsNotNone(self.app.active)
        self.app.notice.show.assert_called_with("00:00")
        self.assertGreaterEqual(self.app.overlay.show.call_args.args[-1], 0.65)
        self.advance(.5)
        self.app.notice.show.assert_called_with("00:00")
        self.advance(.5)
        self.app.notice.show.assert_called_with("-00:01")
        self.advance(1)
        self.app.notice.show.assert_called_with("-00:02")
        self.advance(58)
        self.app.notice.show.assert_called_with("-01:00")
        self.assertIsNotNone(self.app.active)
        self.assertEqual(self.app.elapsed["look"], 0)

    def test_manual_dismiss_clears_reminder_and_queued_due_cycle(self):
        self.trigger()
        self.app.elapsed["blink"] = self.app.cfg["blink_min"] * 60
        self.app.request_dismiss()
        self.advance(.04)
        self.assertIsNone(self.app.active)
        self.assertEqual(self.app.elapsed["blink"], 0)
        self.app.notice.hide.assert_called()

    def test_idle_or_long_event_loop_gap_does_not_dismiss(self):
        self.trigger()
        self.idle[0] = 180
        self.advance(9)
        self.assertIsNotNone(self.app.active)
        self.app.notice.show.assert_called_with("-00:07")

    def test_short_lock_preserves_elapsed_and_does_not_count_locked_time(self):
        self.app.elapsed["look"] = 40
        self.desktop[0] = False
        self.advance(1)
        self.advance(5)
        self.desktop[0] = True
        self.advance(1)
        self.assertEqual(self.app.elapsed["look"], 40)
        self.advance(1)
        self.assertEqual(self.app.elapsed["look"], 41)

    def test_179_second_lock_does_not_count_as_idle_after_unlock(self):
        self.app.elapsed["look"] = 40
        self.desktop[0] = False
        self.advance(1)
        self.advance(178)
        self.idle[0] = 200  # secure desktop left a stale last-input counter
        self.desktop[0] = True
        self.advance(1)
        self.assertEqual(self.app.elapsed["look"], 40)
        self.advance(1)
        self.assertEqual(self.app.elapsed["look"], 41)

    def test_long_lock_resets_cycle_and_restores_pending_reminder(self):
        self.trigger()
        self.app.elapsed["blink"] = 25
        self.desktop[0] = False
        self.advance(1)
        self.app.notice.hide.assert_called()
        self.advance(179)
        self.assertEqual(self.app.elapsed["blink"], 25)
        self.desktop[0] = True
        self.advance(1)
        self.assertEqual(self.app.elapsed["blink"], 0)
        self.assertIsNotNone(self.app.active)
        self.app.notice.show.assert_called_with("-02:59")

    def test_preview_still_expires_without_advancing_an_active_break(self):
        self.app.preview = ("look", 101.0)
        self.advance(1)
        self.assertIsNone(self.app.preview)
        self.assertIsNone(self.app.active)
        self.app.notice.hide.assert_called()

    def test_idle_preserves_original_period_reset_when_no_reminder_is_active(self):
        self.app.elapsed["look"] = 59
        self.idle[0] = 181
        self.advance(1)
        self.assertIsNone(self.app.active)
        self.assertEqual(self.app.elapsed["look"], 0)


if __name__ == "__main__":
    unittest.main()
