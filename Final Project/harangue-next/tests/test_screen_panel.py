"""Exercise the real panel loop with synthetic heartbeats and GPIO samples."""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageColor

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pi"))
import night
from common import Store, iso, now, read_jsonl, write_json
from screen import PALETTE, Panel, build_view, load_fonts, render, write_previews


class PanelTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.store.prepare()
        self.store.set_mode("muted", "button")
        self.config = {"display_address": "example.invalid", "wake_at": "07:00"}
        self.panel = Panel(self.store, self.config)
        self.beat("closed")
        self.panel.update(False, False, 0)

    def beat(self, mic, **extra):
        write_json(self.store.status_path, {"updated_at": iso(now()), "mic": mic, **extra})

    def press(self, key, stamp, hold=False, dark=False):
        a, b = "A" in key, "B" in key
        self.panel.update(a, b, stamp, dark)
        if hold:
            view = self.panel.update(a, b, stamp + 1.6)
            self.panel.update(False, False, stamp + 1.7)
            return view
        return self.panel.update(False, False, stamp + 0.1)

    def test_mark_only_when_open_and_mute_waits_for_close(self):
        self.assertEqual(self.press("A", 1)["title"], "Starting mic")
        with patch.object(self.store, "add_mark") as add_mark:
            self.press("B", 2)
            add_mark.assert_not_called()
        self.beat("open")
        live = self.panel.update(False, False, 3)
        self.assertIn("Mark", live["controls"])
        marked = self.press("B", 4)
        self.assertTrue(marked["flash"].startswith("Marked at "))
        self.assertEqual(marked["mic"], "on")
        self.assertEqual(len(read_jsonl(self.store.day_dir(self.store.today()) / "marks.jsonl")), 1)
        self.assertEqual(self.panel.update(False, False, 7)["flash"], "")
        self.assertEqual(self.press("A", 8)["title"], "Stopping mic")
        self.press("A", 9)
        self.assertEqual(self.store.get_state()["mode"], "muted")
        self.beat("closed")
        self.assertEqual(self.panel.update(False, False, 10)["mic"], "off")

    def test_stale_error_stopped_and_missing_never_authorize_a_start(self):
        for index, (mic, extra) in enumerate([
            ("closed", {"updated_at": "stale"}), ("error", {}),
            ("closed", {"mode": "stopped"}), (None, {}),
        ]):
            with self.subTest(mic=mic, extra=extra):
                stamp = index * 4 + 1
                self.beat(mic, **extra)
                view = self.panel.update(False, False, stamp)
                self.assertEqual(view["mic"], "unknown")
                self.assertNotIn("Mic on", view["controls"])
                self.press("A", stamp + 1)
                self.press("B", stamp + 2, hold=True)
                self.assertEqual(self.store.get_state()["mode"], "muted")

    def test_hold_or_dark_screen_never_becomes_a_tap(self):
        self.press("A", 1, dark=True)
        self.press("B", 2, dark=True, hold=True)
        self.panel.update(True, False, 5)
        self.panel.update(False, False, 7)  # threshold sample missed due to a slow frame
        self.assertEqual(self.store.get_state()["mode"], "muted")

    def test_boot_with_pressed_button_and_web_mute_during_tap(self):
        self.panel = Panel(self.store, self.config)
        self.press("A", 1)
        self.assertEqual(self.store.get_state()["mode"], "muted")
        self.store.set_mode("listening", "web")
        self.beat("open")
        self.panel.update(False, False, 2)
        self.panel.update(True, False, 3)
        web_state = self.store.set_mode("muted", "web")
        self.beat("closed")
        self.panel.update(False, False, 3.2)
        self.assertEqual(self.store.get_state(), web_state)

    def test_mute_still_works_if_stream_opens_mid_tap(self):
        self.assertEqual(self.press("A", 1)["title"], "Starting mic")
        self.panel.update(True, False, 2)
        self.beat("open")
        self.assertEqual(self.panel.update(False, False, 2.2)["title"], "Stopping mic")
        self.assertEqual(self.store.get_state()["mode"], "muted")

    def test_mute_survives_sleep_and_light_only_wake(self):
        self.press("B", 1, hold=True)
        self.assertEqual(self.store.get_state()["mode"], "sleeping")
        self.assertNotIn("wake_at", self.store.get_state())
        self.press("B", 34, dark=True, hold=True)
        self.assertEqual(self.store.get_state()["mode"], "sleeping")
        self.assertEqual(self.press("B", 37, hold=True)["title"], "Starting mic")
        self.beat("open")
        self.panel.update(False, False, 39)
        self.press("B", 40, hold=True)
        self.assertIn("wake_at", self.store.get_state())
        self.beat("closed")
        self.assertIn("07:00", self.panel.update(False, False, 42)["second"])
        self.press("AB", 43)
        self.assertEqual(self.store.get_state()["mode"], "muted")
        self.assertNotIn("wake_at", self.store.get_state())

    def test_no_note_scan_until_explicit_boolean_opt_in(self):
        with patch.object(self.store, "latest_review_day", side_effect=AssertionError):
            for value in (False, None, "true", "false", 1):
                self.panel = Panel(self.store, {**self.config, "screen_review": value})
                self.panel.update(False, False, 0)
                view = self.press("A", 1, hold=True)
                self.assertEqual(view["flash"], self.config["display_address"])
                self.assertEqual(view["kind"], "muted")

    def test_opt_in_review_mute_and_decisions(self):
        day = "test-2030-01-01"
        notes = [{"id": "a", "text": "USB 麦克风。" * 30}, {"id": "b", "text": "Test"}]
        write_json(self.store.day_dir(day) / "candidates.json", {"candidates": notes})
        self.store.set_mode("listening", "web")
        self.beat("open")
        self.panel = Panel(self.store, {**self.config, "screen_review": True})
        view = self.panel.update(False, False, 0)
        self.assertIn("Review 2", view["controls"])
        self.assertEqual(self.press("A", 1, hold=True)["id"], "a")
        self.assertEqual(self.press("B", 3, hold=True)["page"], 1)
        self.press("AB", 5)
        self.assertEqual(self.store.get_state()["mode"], "muted")
        self.assertEqual(self.store.decisions(day), {})
        self.beat("closed")
        self.assertEqual(self.panel.update(False, False, 6)["mic"], "off")
        self.assertEqual(self.press("A", 7)["id"], "b")
        self.assertEqual(self.press("B", 8)["kind"], "muted")
        self.assertEqual({k: v["decision"] for k, v in self.store.decisions(day).items()},
                         {"a": "keep", "b": "drop"})

    def enable_night(self, review=False):
        self.day = "2030-01-01"
        self.config.update(night={}, screen_review=review,
                           memory={"harness": "sandbox", "directory": str(self.store.root.resolve())})
        self.store.close_day(self.day, "test")
        result = {"model": "fixture", "generated_at": iso(now()), "candidates": [
            {"kind": "fact", "stance": "observed", "time": "09:00", "text": "Private example",
             "check": {"verdict": "supported"}, "quotes": [{"text": "Paper"}], "marked": False},
            {"kind": "todo", "stance": "observed", "time": "10:00", "text": "Return the book",
             "check": {"verdict": "supported"}, "quotes": [{"text": "Book"}], "marked": False},
        ]}
        data = night.assemble(self.config, night.Snapshot(self.store, self.day), result, {})
        write_json(self.store.day_dir(self.day) / "digest.json", data)
        self.panel = Panel(self.store, self.config)
        self.panel.update(False, False, 0)

    def await_page(self, stamp):
        deadline = time.monotonic() + 3
        while self.panel.reply and self.panel.reply.empty():
            self.assertLess(time.monotonic(), deadline, "night lookup did not finish")
            time.sleep(0.005)
        return self.panel.update(False, False, stamp)

    def test_summary_contains_counts_only_and_reads_on_demand(self):
        self.enable_night()
        with patch.object(night, "view", wraps=night.view) as lookup:
            self.press("A", 1, hold=True)
            page = self.await_page(3)
            self.assertEqual(page["line"], "2 important  ·  0 saved")
            self.assertNotIn("Review", page["controls"])
            self.assertNotIn("Private", repr(page))
            self.press("B", 4)
            for stamp in range(5, 20):
                self.assertEqual(self.panel.update(False, False, stamp)["kind"], "night")
            self.assertEqual(lookup.call_count, 1)
            self.assertEqual(self.press("A", 21)["kind"], "muted")

    def test_digest_review_keep_drop_and_actual_readback(self):
        self.enable_night(review=True)
        self.press("A", 1, hold=True)
        self.assertIn("Review", self.await_page(3)["controls"])
        self.press("B", 4)
        self.assertEqual(self.await_page(5)["text"], "Private example")
        self.press("A", 6)
        self.assertEqual(self.await_page(7)["text"], "Return the book")
        self.press("B", 8)
        self.assertEqual(self.await_page(9)["line"], "1 important  ·  1 saved")
        self.assertEqual([n["decision"] for n in night.view(self.store, self.config)["notes"]],
                         ["keep", "drop"])
        # The configured destination no longer matches the saved projection.
        self.config["memory"]["directory"] = str(self.store.days.resolve())
        self.press("B", 10, hold=True)
        self.assertIn("Sync pending", self.await_page(12)["line"])

    def test_later_web_decision_is_never_overwritten_by_stale_panel(self):
        self.enable_night(review=True)
        self.press("A", 1, hold=True)
        self.await_page(3)
        self.press("B", 4)
        note = self.await_page(5)
        night.decide(self.store, self.config, self.day, note["id"], "drop")
        self.press("A", 6)
        self.assertEqual(self.await_page(7)["title"], "Check night run")
        self.assertEqual(night.view(self.store, self.config)["notes"][0]["decision"], "drop")

    def test_blocked_lookup_does_not_block_mute(self):
        self.enable_night()
        self.store.set_mode("listening", "web")
        self.beat("open")
        self.panel.update(False, False, 1)
        blocked, release = threading.Event(), threading.Event()

        def slow_view(*args):
            blocked.set()
            release.wait(3)
            raise OSError("Private error details")

        with patch.object(night, "view", side_effect=slow_view):
            self.press("A", 2, hold=True)
            try:
                self.assertTrue(blocked.wait(1))
                self.press("AB", 4)
                self.assertEqual(self.store.get_state()["mode"], "muted")
            finally:
                release.set()
            page = self.await_page(5)
            self.assertEqual(page["mic"], "on")
            self.assertNotIn("Private", repr(page))

    def test_silent_and_unavailable_levels_never_light_meter(self):
        fonts = load_fonts()
        for level in (None, float("nan"), "bad", -120, -60, -30):
            with self.subTest(level=level):
                view = build_view({"mode": "listening"}, {"mic": "open", "level_db": level},
                                  0, "", "", False)
                image = render(view, fonts)
                meter = image.crop((9, 80, 13, 88))
                # The missing-level label can overlap this cell. A lit segment
                # fills the entire cell, unlike the glyphs of the status text.
                accent = ImageColor.getrgb(PALETTE["listening"][1])
                self.assertEqual(meter.getcolors() == [(32, accent)], level == -30)

    def test_previews_require_no_private_store_or_hardware(self):
        with tempfile.TemporaryDirectory() as td, patch("screen.Store", side_effect=AssertionError):
            write_previews(td)
            for state in ("listening", "marked", "muted", "sleeping", "starting", "stopping",
                          "offline", "error", "review", "review-zh", "info", "quiet", "sync",
                          "night-running", "night-error"):
                with Image.open(Path(td) / f"screen-{state}.png") as frame:
                    self.assertEqual((frame.mode, frame.size), ("RGB", (240, 135)))


if __name__ == "__main__":
    unittest.main()
