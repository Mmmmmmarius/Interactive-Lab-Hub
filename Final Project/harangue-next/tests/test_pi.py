"""Tests for the parts of the Pi code that need no hardware. Run: python -m unittest discover tests"""
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pi"))

import common  # noqa: E402
from buttons import Button, next_mode_for_a, next_mode_for_b_hold  # noqa: E402
from common import Store, append_jsonl, day_key, in_night_window, next_wake, should_auto_sleep, write_json  # noqa: E402
from common import clean_tag, has_words, speech_record  # noqa: E402

EST = timezone(timedelta(hours=-5))


def at(hour, minute=0, day=11):
    return datetime(2026, 11, day, hour, minute, tzinfo=EST)


class DayAndNight(unittest.TestCase):
    def test_after_midnight_still_belongs_to_yesterday(self):
        self.assertEqual(day_key(at(1, 30, day=12)), "2026-11-11")
        self.assertEqual(day_key(at(4, 0, day=12)), "2026-11-12")

    def test_night_window_crosses_midnight(self):
        self.assertTrue(in_night_window(at(23, 5)))
        self.assertTrue(in_night_window(at(2, 0)))
        self.assertFalse(in_night_window(at(7, 0)))
        self.assertFalse(in_night_window(at(15, 0)))

    def test_next_wake_is_always_in_the_future(self):
        self.assertEqual(next_wake(at(23, 30)), at(7, 0, day=12))
        self.assertEqual(next_wake(at(6, 0)), at(7, 0))
        self.assertEqual(next_wake(at(7, 0)), at(7, 0, day=12))

    def test_auto_sleep_needs_night_quiet_and_home(self):
        config = dict(common.DEFAULTS)
        quiet = at(23, 30) - timedelta(minutes=25)
        recent = at(23, 30) - timedelta(minutes=5)
        self.assertTrue(should_auto_sleep(at(23, 30), quiet, config, at_home=True))
        self.assertFalse(should_auto_sleep(at(23, 30), recent, config, at_home=True))
        self.assertFalse(should_auto_sleep(at(23, 30), quiet, config, at_home=False))
        self.assertFalse(should_auto_sleep(at(15, 0), quiet, config, at_home=True))

    def test_listen_pressed_at_night_gets_the_full_quiet_period(self):
        # Found on the first night: A was pressed at 23:17 and the device slept 17 s later.
        config = dict(common.DEFAULTS)
        pressed = at(23, 17)
        self.assertFalse(should_auto_sleep(at(23, 18), None, config, True, listening_since=pressed))
        self.assertFalse(should_auto_sleep(at(23, 36), None, config, True, listening_since=pressed))
        self.assertTrue(should_auto_sleep(at(23, 38), None, config, True, listening_since=pressed))
        spoke = at(23, 30)
        self.assertFalse(should_auto_sleep(at(23, 45), spoke, config, True, listening_since=pressed))


class StoreFiles(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.store = Store(self.folder.name)
        self.store.prepare()

    def tearDown(self):
        self.folder.cleanup()

    def line(self, day, text, dur=2.0):
        append_jsonl(self.store.transcript_path(day),
                     {"t0": "2026-11-11T10:00:00-05:00", "t1": "2026-11-11T10:00:02-05:00",
                      "dur": dur, "text": text, "conf": 0.8})

    def test_first_boot_does_not_listen(self):
        self.assertEqual(self.store.get_state()["mode"], "muted")

    def test_mode_round_trip_and_wake_time(self):
        self.store.set_mode("sleeping", "button", at(7, 0, day=12))
        state = self.store.get_state()
        self.assertEqual(state["mode"], "sleeping")
        self.assertEqual(state["wake_at"], "2026-11-12T07:00:00-05:00")
        with self.assertRaises(ValueError):
            self.store.set_mode("recording", "test")

    def test_close_then_new_speech_reopens_the_day(self):
        self.line("2026-11-11", "first")
        self.store.close_day("2026-11-11", "sleep")
        summary = self.store.day_summary("2026-11-11")
        self.assertTrue(summary["closed"])
        self.assertFalse(summary["processed"])
        write_json(self.store.day_dir("2026-11-11") / "processed.json", {"segments": 1})
        self.assertTrue(self.store.day_summary("2026-11-11")["processed"])
        self.assertTrue(self.store.reopen_day("2026-11-11"))
        self.line("2026-11-11", "second")
        self.store.close_day("2026-11-11", "sleep")
        self.assertFalse(self.store.day_summary("2026-11-11")["processed"])

    def test_review_keep_drop_and_edit(self):
        day = "2026-11-11"
        self.line(day, "anything")
        write_json(self.store.day_dir(day) / "candidates.json",
                   {"candidates": [{"id": "H-1", "kind": "todo", "text": "Buy a cable"},
                                   {"id": "H-2", "kind": "fact", "text": "Lab is in room 141"}]})
        self.assertEqual(self.store.latest_review_day(), day)
        self.store.decide(day, "H-1", "keep", "screen")
        self.store.decide(day, "H-2", "drop", "web", text="Lab is in Tata 141")
        self.assertEqual(self.store.pending(day), [])
        self.assertIsNone(self.store.latest_review_day())
        self.assertEqual(self.store.decisions(day)["H-2"]["text"], "Lab is in Tata 141")
        with self.assertRaises(KeyError):
            self.store.decide(day, "H-9", "keep", "web")
        with self.assertRaises(ValueError):
            self.store.decide(day, "H-1", "maybe", "web")

    def test_broken_lines_are_skipped(self):
        path = self.store.transcript_path("2026-11-11")
        path.parent.mkdir(parents=True)
        path.write_text('{"text": "ok", "dur": 1}\n{"text": "cut off\n', encoding="utf-8")
        self.assertEqual(self.store.day_summary("2026-11-11")["segments"], 1)


class Buttons(unittest.TestCase):
    def test_short_push_is_a_press_on_release(self):
        button = Button()
        self.assertIsNone(button.update(True, 0.00))
        self.assertIsNone(button.update(True, 0.20))
        self.assertEqual(button.update(False, 0.25), "press")
        self.assertIsNone(button.update(False, 0.30))

    def test_hold_gives_one_long_and_no_press(self):
        button = Button(long_seconds=1.5)
        button.update(True, 0.0)
        self.assertIsNone(button.update(True, 1.0))
        self.assertEqual(button.update(True, 1.5), "long")
        self.assertIsNone(button.update(True, 2.5))
        self.assertIsNone(button.update(False, 2.6))

    def test_contact_bounce_is_ignored(self):
        button = Button()
        button.update(True, 0.000)
        self.assertIsNone(button.update(False, 0.010))

    def test_mode_transitions(self):
        self.assertEqual(next_mode_for_a("listening"), "muted")
        self.assertEqual(next_mode_for_a("muted"), "listening")
        self.assertEqual(next_mode_for_a("sleeping"), "listening")
        self.assertEqual(next_mode_for_b_hold("listening"), "sleeping")
        self.assertEqual(next_mode_for_b_hold("muted"), "sleeping")
        self.assertEqual(next_mode_for_b_hold("sleeping"), "listening")


class Resampling(unittest.TestCase):
    def setUp(self):
        try:
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest("numpy is not installed here")

    def test_chunked_decimation_equals_one_pass(self):
        import numpy as np
        from audio import Decimator3
        rng = np.random.default_rng(1)
        signal = rng.standard_normal(48000).astype(np.float32)
        whole = Decimator3().process(signal)
        pieces = Decimator3()
        cuts = [0, 1000, 1001, 4800, 9601, 30000, 48000]
        chunked = np.concatenate([pieces.process(signal[a:b]) for a, b in zip(cuts, cuts[1:])])
        self.assertEqual(len(whole), 16000)
        np.testing.assert_allclose(chunked, whole, atol=1e-5)

    def test_speech_band_passes_and_ultrasound_is_removed(self):
        import numpy as np
        from audio import Decimator3
        t = np.arange(48000) / 48000
        low = np.sin(2 * np.pi * 1000 * t).astype(np.float32)
        high = np.sin(2 * np.pi * 15000 * t).astype(np.float32)
        kept = Decimator3().process(low)[200:]
        gone = Decimator3().process(high)[200:]
        self.assertGreater(float(np.sqrt(np.mean(kept ** 2))), 0.65)
        self.assertLess(float(np.sqrt(np.mean(gone ** 2))), 0.02)

    def test_file_resampling_keeps_the_duration(self):
        import numpy as np
        from audio import resample_linear
        out = resample_linear(np.zeros(22050, dtype=np.float32), 22050)
        self.assertEqual(len(out), 16000)


class SpeechLines(unittest.TestCase):
    def test_tags_are_stripped(self):
        self.assertEqual(clean_tag("<|en|>"), "en")
        self.assertEqual(clean_tag("<|NEUTRAL|>"), "NEUTRAL")
        self.assertEqual(clean_tag(None), "")

    def test_punctuation_alone_is_not_speech(self):
        self.assertFalse(has_words(""))
        self.assertFalse(has_words("。 ."))
        self.assertTrue(has_words("好的。"))
        self.assertTrue(has_words("Okay."))

    def test_record_keeps_only_what_the_recogniser_produced(self):
        start = at(10, 0)
        end = start + timedelta(seconds=2.5)
        sense = speech_record(start, end, 2.5, {"text": "明天交作业。", "lang": "zh",
                                                "emotion": "NEUTRAL", "event": "Speech"},
                              -30.0, "sensevoice-small", 0.21)
        self.assertNotIn("conf", sense)
        self.assertEqual((sense["lang"], sense["event"]), ("zh", "Speech"))
        whisper = speech_record(start, end, 2.5, {"text": "Hello.", "conf": 0.8},
                                -30.0, "base.en", 3.9)
        self.assertEqual(whisper["conf"], 0.8)
        self.assertNotIn("lang", whisper)


class SpokenLanguages(unittest.TestCase):
    """Speech heard as a language the wearer does not speak is read again as one they do."""

    class Model:
        def __init__(self, text, lang):
            self.result = type("Result", (), {"text": text, "lang": f"<|{lang}|>",
                                              "emotion": "", "event": ""})()
            self.heard = []

        def create_stream(self):
            model = self
            return type("Stream", (), {"result": self.result,
                                       "accept_waveform": lambda s, rate, samples: model.heard.append(samples)})()

        def decode_stream(self, stream):
            pass

    def recognizer(self, auto, zh, en):
        import numpy as np
        from listener import Recognizer
        made = Recognizer({**common.DEFAULTS, "asr_engine": "sensevoice", "asr_languages": ["zh", "en"]})
        made.engine = "sensevoice"
        made.model = self.Model(*auto)
        made.forced = {"zh": self.Model(zh, "zh"), "en": self.Model(en, "en")}
        return made, np.full(1600, 0.01, dtype=np.float32)

    def test_a_spoken_language_is_kept_as_heard(self):
        made, quiet = self.recognizer(("Hello there.", "en"), "哈喽", "Hello there.")
        self.assertEqual(made.transcribe(quiet), {"text": "Hello there.", "lang": "en"})
        self.assertEqual(made.forced["zh"].heard, [])
        self.assertAlmostEqual(float(made.model.heard[0].max()), 0.7, places=3)  # quiet audio is raised

    def test_japanese_is_read_again_as_chinese_then_english(self):
        made, quiet = self.recognizer(("明日は宿題を出す", "ja"), "明天交作业。", "Min tian")
        self.assertEqual(made.transcribe(quiet), {"text": "明天交作业。", "lang": "zh"})
        made, quiet = self.recognizer(("オーケー", "ja"), "OK.", "Okay.")
        self.assertEqual(made.transcribe(quiet), {"text": "Okay.", "lang": "en"})

    def test_a_line_in_neither_language_is_dropped(self):
        made, quiet = self.recognizer(("はい", "ja"), "はい", "はい")
        self.assertIsNone(made.transcribe(quiet))

    def test_level_is_left_alone_when_loud_or_silent(self):
        import numpy as np
        from listener import raise_level
        loud = np.array([0.9, -0.2], dtype=np.float32)
        self.assertIs(raise_level(loud), loud)
        silent = np.zeros(4, dtype=np.float32)
        self.assertIs(raise_level(silent), silent)
        self.assertAlmostEqual(float(raise_level(np.array([1e-5], dtype=np.float32))[0]), 1e-3, places=6)


if __name__ == "__main__":
    unittest.main()
