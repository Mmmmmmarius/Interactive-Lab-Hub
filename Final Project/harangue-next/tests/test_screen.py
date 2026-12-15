"""Exercise the 240 x 135 interface without the GPIO or SPI drivers."""
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pi"))
from screen import (HEIGHT, WIDTH, PanelButtons, build_view, load_fonts, note_span,
                    render, review_view, wrap)
from common import Store, write_json


class MicrophoneDisplay(unittest.TestCase):
    def test_demo_notes_never_hide_a_real_pending_day(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            store.prepare()
            real, demo = "2025-04-17", "test-2025-04-18"
            for day in (real, demo):
                write_json(store.day_dir(day) / "candidates.json",
                           {"candidates": [{"id": "1", "kind": "event", "text": "Example"}]})
            self.assertEqual(store.latest_review_day(), real)
            store.decide(real, "1", "drop", "screen")
            self.assertEqual(store.latest_review_day(), demo)
            self.assertIn("Demo", review_view(store, demo)["header"])

    def test_both_buttons_mute_without_a_keep_or_drop_on_release(self):
        buttons = PanelButtons()
        for a, b, stamp, expected in [
            (True, False, 0, (None, None)), (True, True, 0.15, ("mute", None)),
            (True, True, 2, (None, None)), (False, True, 2.1, (None, None)),
            (False, False, 2.2, (None, None)), (False, True, 3, (None, None)),
            (False, False, 3.2, (None, "press")),
        ]:
            self.assertEqual(buttons.update(a, b, stamp, False), expected)

    def test_status_transitions_follow_stream(self):
        cases = [
            ("muted", "open", False, "on", "Stopping mic"),
            ("listening", "closed", False, "off", "Starting mic"),
            ("sleeping", "open", False, "on", "Stopping mic"),
            ("muted", "closed", False, "off", "Muted"),
            ("listening", "open", False, "on", "Listening"),
            ("muted", "error", False, "unknown", "Check mic"),
            ("muted", "closed", True, "unknown", "No update"),
        ]
        for mode, mic, stale, reported, title in cases:
            with self.subTest(mode=mode, mic=mic, stale=stale):
                view = build_view({"mode": mode}, {"mic": mic}, 0, "", "", stale)
                self.assertEqual((view["mic"], view["title"]), (reported, title))

    def test_review_indicator_changes_even_when_the_same_note_is_on_screen(self):
        fonts = load_fonts()
        view = {"kind": "review", "header": "Note 1/3", "text": "Same note."}
        strips = set()
        bodies = set()
        for mic in ("on", "off", "unknown"):
            image = render({**view, "mic": mic}, fonts)
            self.assertEqual(image.size, (WIDTH, HEIGHT))
            strips.add(image.crop((0, 0, WIDTH, 19)).tobytes())
            bodies.add(image.crop((0, 19, WIDTH, HEIGHT)).tobytes())
        self.assertEqual(len(strips), 3)
        self.assertEqual(len(bodies), 1)

    def test_mixed_chinese_and_english_note_wraps_and_pages(self):
        fonts = load_fonts()
        text = "确认 USB 麦克风和显示屏的位置，然后去实验室检查转写结果。" * 12
        draw = ImageDraw.Draw(Image.new("RGB", (WIDTH, HEIGHT)))
        lines = wrap(draw, text, fonts["note"], WIDTH - 16, fonts.get("cjk"))
        self.assertEqual("".join(lines).replace(" ", ""), text.replace(" ", ""))
        self.assertGreater(len(lines), 4)
        self.assertTrue(all(note_span(draw, l, fonts["note"], fonts.get("cjk")) <= WIDTH - 16
                            for l in lines))
        view = {"kind": "review", "mic": "on", "header": "Note 1/1", "text": text}
        first = render(view, fonts).tobytes()
        self.assertNotEqual(render({**view, "page": 1}, fonts).tobytes(), first)
        self.assertEqual(render({**view, "page": (len(lines) + 3) // 4}, fonts).tobytes(), first)

    def test_first_gesture_wakes_only_until_all_keys_are_released(self):
        panel = PanelButtons()
        for a, b, stamp, dark in [(True, False, 0, True), (True, True, 2, False),
                                  (False, True, 3, False), (False, False, 4, False)]:
            self.assertEqual(panel.update(a, b, stamp, dark), (None, None))
        self.assertEqual(panel.update(True, False, 5, False), (None, None))
        self.assertEqual(panel.update(False, False, 5.2, False), ("press", None))


if __name__ == "__main__":
    unittest.main()
