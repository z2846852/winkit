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
    wanted = {"App", "fmt", "fmt_reminder", "DEFAULT", "KINDS", "LOCK_RESET_SECONDS", "WAKE_QUIET_SECONDS", "TEXT", "BG"}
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
    app.tray=SimpleNamespace(display_off=False,display_wake=0,session_locked=False)
    app.quiet_kind=app.queued_dark=None
    app.quiet_until=app.notice_retry_at=0.0
    app.display_seen=0
    app.context_requested=False
    app.log_render_error=Mock()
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

    def test_long_lock_resets_cycle_and_replaces_pending_overlay_with_chip(self):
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
        self.assertIsNone(self.app.active)
        self.app.notice.show.assert_called_with("下次 01:00")

    def test_slow_ui_tick_triggers_crossed_deadline_without_input_focus(self):
        self.app.elapsed["look"]=57
        self.advance(7)
        self.assertEqual(self.app.active[0],"look")
        self.app.notice.show.assert_called_with("00:02")

    def test_unlock_near_due_is_quiet_then_normal_next_round(self):
        self.app.elapsed["look"]=59
        self.desktop[0]=False
        self.advance(1)
        self.desktop[0]=True
        self.advance(1)
        self.advance(1)
        self.assertIsNone(self.app.active)
        self.app.notice.show.assert_called_with("下次 01:00")
        self.app.overlay.show.assert_not_called()
        for _ in range(60):
            self.advance(1)
        self.assertEqual(self.app.active[0], "look")
        self.app.overlay.show.assert_called()

    def test_display_wake_without_lock_defers_glow_and_x_does_not_reset(self):
        self.app.tray.display_off=True
        self.app.elapsed["look"]=59
        self.advance(1)
        self.app.overlay.show.assert_not_called()
        self.app.notice.show.assert_not_called()
        self.app.tray.display_off=False
        self.app.tray.display_wake+=1
        self.advance(1)
        self.app.notice.show.assert_called_with("下次 01:00")
        for _ in range(6): self.advance(1)
        self.app.request_dismiss()
        self.advance(1)
        self.assertIsNone(self.app.quiet_kind)
        self.assertEqual(self.app.elapsed["look"],7)

    def test_native_lock_notification_defers_even_before_desktop_poll(self):
        self.app.elapsed["look"]=59.9
        self.app.next_idle=self.clock[0]+1
        self.app.tray.session_locked=True
        self.advance(.2)
        self.assertIsNone(self.app.active)
        self.app.overlay.show.assert_not_called()
        self.app.tray.session_locked=False
        self.app.tray.display_wake+=1
        self.advance(.2)
        self.advance(.2)
        self.assertIsNone(self.app.active)
        self.app.notice.show.assert_called_with("下次 01:00")

    def test_right_click_reset_and_rest(self):
        self.app.quiet_kind="look"
        self.app.elapsed["look"]=30
        self.app.notice.menu.return_value=2
        self.app.request_context()
        self.advance(1)
        self.assertEqual(self.app.elapsed["look"],0)
        self.assertIsNone(self.app.quiet_kind)
        self.app.quiet_kind="look"
        self.app.notice.menu.return_value=1
        self.app.request_context()
        self.advance(1)
        self.assertEqual(self.app.active[0],"look")
        self.app.overlay.show.assert_called()

    def test_notice_paints_even_if_overlay_fails_without_clicking_foreground(self):
        self.app.overlay.show.side_effect=OSError("glow unavailable")
        self.trigger()
        self.app.notice.show.assert_called_once()
        self.assertTrue(self.app.overlay_failed)

    def test_transient_notice_failure_retries_without_foreground_click(self):
        self.app.notice.show.side_effect=[OSError("native window temporarily unavailable"),None]
        self.app.elapsed["look"]=59
        self.advance(1)
        self.app.notice.hide.assert_called()
        self.advance(1)
        self.assertEqual(self.app.notice.show.call_count,2)
        self.app.notice.show.assert_called_with("00:01")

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
