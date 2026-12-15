"""All forgetting tests use isolated Pi stores and synthetic timestamps."""
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pi"))
from common import DEFAULTS, Store, append_jsonl, read_json, read_jsonl


class ForgetTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(folder.name)
        self.store.prepare()
        self.config = {**DEFAULTS, "store": folder.name}
        self.at = datetime(2026, 11, 30, 4, 3, tzinfo=timezone(timedelta(hours=-5)))

    def add(self, lo, hi, label):
        start = self.at + timedelta(seconds=lo)
        end = self.at + timedelta(seconds=hi)
        path = self.store.transcript_path(self.store.today(start))
        append_jsonl(path, {"t0": start.isoformat(), "t1": end.isoformat(),
                            "dur": hi - lo, "text": label})

    def texts(self):
        return [r["text"] for day in self.store.list_days()
                for r in read_jsonl(self.store.transcript_path(day))]

    def test_forget_crosses_rollover_and_preserves_outside_boundaries(self):
        self.add(-302, -300, "before")
        self.add(-301, -299, "overlaps start")
        self.add(-181, -179, "crosses four o'clock")
        self.add(-1, 1, "overlaps end")
        self.add(0, 1, "after")
        self.store.forget_recent(5, self.at)
        self.assertEqual(self.texts(), ["before", "after"])
        self.store.forget_recent(5, self.at)
        self.assertEqual(self.texts(), ["before", "after"])

    def test_utterance_filed_before_rollover_touches_window_after_rollover(self):
        self.add(-181, -175, "yesterday's file")
        self.store.forget_recent(5, self.at + timedelta(seconds=123))
        self.assertEqual(self.texts(), [])

    def test_interrupted_request_resumes_and_overlapping_windows_merge(self):
        self.add(-100, -99, "drop")
        with patch.object(self.store, "_finish_forget", side_effect=OSError("simulated crash")):
            with self.assertRaises(OSError):
                self.store.forget_recent(5, self.at)
        self.assertTrue(self.store.was_forgotten(self.at - timedelta(seconds=100), self.at))
        Store(self.store.root).prepare()
        self.assertEqual(self.texts(), [])
        self.store.forget_recent(5, self.at + timedelta(minutes=3))
        self.assertEqual(len(read_json(self.store.forget_path)["windows"]), 1)

    def test_asr_commits_on_either_side_of_forget_and_count_refresh(self):
        import numpy as np
        from listener import Listener

        self.store.set_mode("listening", "button")
        with patch("listener.build_vad", return_value=(Mock(), 512)):
            listener = Listener(self.config)
        chunk = np.zeros(1600, dtype=np.float32)

        def commit(offset, text):
            start = self.at + timedelta(seconds=offset)
            listener.write_line(0, start, start + timedelta(seconds=0.1), 0.1,
                                chunk, {"text": text}, 0.01)

        commit(-1, "committed")
        forget_locked, asr_started = threading.Event(), threading.Event()
        finish = self.store._finish_forget

        def finish_while_asr_is_ready(journal):
            forget_locked.set()
            self.assertTrue(asr_started.wait(3))
            finish(journal)

        def delayed_asr():
            self.assertTrue(forget_locked.wait(3))
            asr_started.set()
            commit(-2, "late ASR")

        with patch.object(self.store, "_finish_forget", finish_while_asr_is_ready), ThreadPoolExecutor(2) as pool:
            forget = pool.submit(self.store.forget_recent, 5, self.at)
            asr = pool.submit(delayed_asr)
            forget.result(timeout=6)
            asr.result(timeout=6)
        commit(0, "new")
        listener.write_status()
        self.assertEqual(self.texts(), ["new"])
        self.assertEqual(read_json(self.store.status_path)["segments_today"], 1)

    def test_web_rejects_bad_minutes_and_keeps_later_text(self):
        try:
            from web import create_app
        except ModuleNotFoundError as error:
            if error.name == "flask":
                self.skipTest("Flask is unavailable")
            raise

        client = create_app(self.config).test_client()
        self.add(-1, 0, "forget")
        self.add(1, 2, "keep")
        for bad in ("", "abc", "1.5", "-1", "0", "61"):
            self.assertEqual(client.post("/forget", data={"minutes": bad}).status_code, 400)
        self.assertEqual(self.texts(), ["forget", "keep"])
        with patch("web.now", return_value=self.at):
            self.assertEqual(client.post("/forget", data={"minutes": "5"}).status_code, 302)
        self.assertEqual(self.texts(), ["keep"])


if __name__ == "__main__":
    unittest.main()
