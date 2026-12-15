"""Offline checks for mic state, mute and concurrent note review."""
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pi"))
import common
from common import Store, is_stale, iso, microphone_state, now, read_jsonl, write_json


class CaptureState(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.store = Store(root.name)
        self.store.prepare()
        self.config = {**common.DEFAULTS, "store": root.name}

    def test_only_a_fresh_heartbeat_can_confirm_a_microphone_state(self):
        moment = now()
        with patch.object(common, "now", return_value=moment):
            for stamp in [None, "bad", "2026-11-11", iso(moment - timedelta(seconds=8)),
                          iso(moment + timedelta(seconds=3))]:
                status = {"updated_at": stamp, "mic": "closed"}
                self.assertEqual(microphone_state(status, is_stale(status)), "unknown")
            for mic, result in [("open", "on"), ("closed", "off"), ("error", "unknown")]:
                status = {"updated_at": iso(moment), "mic": mic}
                self.assertEqual(microphone_state(status, is_stale(status)), result)

    def test_pending_or_finished_decode_is_invalid_after_mute_and_immediate_unmute(self):
        import numpy as np
        from listener import Listener

        # A store from the previous version has no mute_epoch.
        write_json(self.store.state_path, {"mode": "listening", "since": iso(now()), "by": "button"})
        with patch("listener.build_vad", return_value=(Mock(), 512)):
            listener = Listener(self.config)
        chunk = np.zeros(1600, dtype=np.float32)
        start = now()
        end = start + timedelta(seconds=0.1)
        args = (start, end, 0.1, chunk, {"text": "Fixture"}, 0.01)
        listener.apply_mode("listening", 0)
        listener.write_line(0, *args)
        listener.jobs.put((0, start, end, chunk))
        listener.pending_jobs = 1
        listener.backlog = 0.1
        before_mute = self.store.get_state()
        muted = self.store.set_mode("muted", "button")
        self.assertEqual(self.store.set_mode("sleeping", "schedule", expected=before_mute), muted)
        listener.write_line(0, *args)  # result arrives before the listener has polled state
        resumed = self.store.set_mode("listening", "web")
        listener.write_line(0, *args)
        listener.apply_mode("listening", resumed["mute_epoch"])
        self.assertTrue(listener.jobs.empty())
        self.assertEqual(listener.pending_jobs, 0)
        self.assertEqual(listener.backlog, 0)
        listener.write_line(resumed["mute_epoch"], *args)
        self.assertEqual(len(read_jsonl(self.store.transcript_path(self.store.today(start)))), 2)

    def test_sleep_waits_for_a_dequeued_utterance_before_closing(self):
        from listener import Listener

        with patch("listener.build_vad", return_value=(Mock(), 512)):
            listener = Listener(self.config)
        listener.recognizer = Mock()
        listener.closing = (self.store.today(), "sleep")
        listener.pending_jobs = 1
        self.assertTrue(listener.jobs.empty())
        listener.finish_closing()
        listener.recognizer.unload.assert_not_called()
        listener.pending_jobs = 0
        listener.finish_closing()
        listener.recognizer.unload.assert_called_once()

    def test_slow_wifi_and_history_scans_leave_the_control_loop_responsive(self):
        from listener import Listener

        config = {**self.config, "home_ssids": ["test-network"]}
        with patch("listener.build_vad", return_value=(Mock(), 512)):
            listener = Listener(config)
        self.assertFalse(listener.home)
        wifi_busy, wifi_done = threading.Event(), threading.Event()
        scan_busy, scan_done = threading.Event(), threading.Event()
        listening, muted = threading.Event(), threading.Event()

        def slow_wifi():
            wifi_busy.set()
            wifi_done.wait(4)
            return "test-network"

        def slow_scan():
            scan_busy.set()
            scan_done.wait(4)

        def report():
            if listener.mode == "listening":
                listening.set()
            if listener.mode == "muted":
                muted.set()

        self.store.set_mode("listening", "button")
        with patch("listener.signal.signal"), patch("listener.wifi_name", slow_wifi), \
                patch.object(listener, "open_microphone"), patch.object(listener, "close_stale_days", slow_scan), \
                patch.object(listener, "write_status", report):
            control = threading.Thread(target=listener.run)
            control.start()
            try:
                self.assertTrue(wifi_busy.wait(2))
                self.assertTrue(listening.wait(2))
                self.store.set_mode("muted", "button")
                self.assertTrue(muted.wait(2))
                wifi_done.set()
                self.assertTrue(scan_busy.wait(2))
                self.assertTrue(listener.home)
                listening.clear()
                self.store.set_mode("listening", "button")
                self.assertTrue(listening.wait(2))
                checked, _ = listener.home_check
                with patch("listener.time.monotonic", return_value=checked + 80):
                    self.assertFalse(listener.home)
            finally:
                wifi_done.set()
                scan_done.set()
                listener.stopping.set()
                control.join(2)
            self.assertFalse(control.is_alive())

    def test_history_reads_only_unclosed_days(self):
        from listener import Listener

        with patch("listener.build_vad", return_value=(Mock(), 512)):
            listener = Listener(self.config)
        closed_day, open_day = "2000-01-01", "2000-01-02"
        write_json(self.store.day_dir(closed_day) / "closed.json", {"segments": 1})
        common.append_jsonl(self.store.transcript_path(open_day), {"text": "Fixture", "dur": 1.0})
        with patch.object(listener.store, "day_summary", wraps=listener.store.day_summary) as summary:
            listener.close_stale_days()
            summary.assert_called_once_with(open_day)
        self.assertEqual(self.store.day_summary(open_day)["closed"], True)

    def test_close_retries_if_forget_replaced_the_transcript(self):
        from listener import Listener

        with patch("listener.build_vad", return_value=(Mock(), 512)):
            listener = Listener(self.config)
        day = self.store.today()
        path = self.store.transcript_path(day)
        common.append_jsonl(path, {"text": "Fixture", "dur": 1.0})
        original_summary = listener.store.day_summary

        def redact_after_read(day):
            summary = original_summary(day)
            replacement = path.with_suffix(".redacted")
            replacement.write_text("", encoding="utf-8")
            replacement.replace(path)
            return summary

        listener.closing = (day, "sleep")
        with patch.object(listener.store, "day_summary", side_effect=redact_after_read):
            listener.finish_closing()
        self.assertIsNotNone(listener.closing)
        self.assertFalse((self.store.day_dir(day) / "closed.json").exists())
        listener.finish_closing()
        self.assertIsNone(listener.closing)
        self.assertFalse(self.store.day_summary(day)["closed"])

    def test_concurrent_screen_and_web_decisions_survive(self):
        day = self.store.today()
        write_json(self.store.day_dir(day) / "candidates.json",
                   {"candidates": [{"id": "one"}, {"id": "two"}]})
        first_writing, second_started = threading.Event(), threading.Event()
        second_done = threading.Event()

        def slow_first_write(path, data):
            if set(data["items"]) == {"one"}:
                first_writing.set()
                self.assertTrue(second_started.wait(3))
                second_done.wait(0.15)
            write_json(path, data)

        def web_decision():
            self.assertTrue(first_writing.wait(3))
            second_started.set()
            Store(self.store.root).decide(day, "two", "drop", "web")
            second_done.set()

        with patch.object(common, "write_json", slow_first_write), ThreadPoolExecutor(2) as pool:
            first = pool.submit(self.store.decide, day, "one", "keep", "screen")
            second = pool.submit(web_decision)
            first.result(timeout=6)
            second.result(timeout=6)
        self.assertEqual(set(self.store.decisions(day)), {"one", "two"})

    def test_web_confirms_actual_capture_and_refreshes_only_the_status(self):
        try:
            from web import create_app
        except ModuleNotFoundError as error:
            if error.name == "flask":
                self.skipTest("Flask is unavailable")
            raise
        day = self.store.today()
        write_json(self.store.day_dir(day) / "candidates.json",
                   {"candidates": [{"id": "one", "kind": "fact", "text": "Editable"}]})
        self.store.set_mode("muted", "button")
        write_json(self.store.status_path, {"mode": "listening", "updated_at": iso(now()), "mic": "open"})
        client = create_app(self.config).test_client()
        for path in ("/", "/day/" + day, "/review/" + day):
            html = client.get(path).get_data(as_text=True)
            self.assertIn('data-state="on">MIC ON', html)
            self.assertIn('Requested mode: muted', html)
            self.assertIn('/api/capture', html)
        write_json(self.store.status_path, {"mode": "muted", "updated_at": "invalid", "mic": "closed"})
        reply = client.get("/api/capture")
        self.assertTrue(reply.cache_control.no_store)
        self.assertEqual(reply.json["mic"], "unknown")
        self.assertTrue(client.get("/api/status").json["stale"])

    def test_live_page_shows_only_speech_after_it_was_opened(self):
        try:
            from web import create_app
        except ModuleNotFoundError as error:
            if error.name == "flask":
                self.skipTest("Flask is unavailable")
            raise
        opened = now()
        day = self.store.today(opened)

        def line(offset, text):
            start = opened + timedelta(seconds=offset)
            common.append_jsonl(self.store.transcript_path(day), {
                "t0": iso(start), "t1": iso(start + timedelta(seconds=2)), "text": text})

        self.store.day_dir(day).mkdir(parents=True, exist_ok=True)
        line(-600, "said before the page was opened")
        line(-1, "already in progress before the page was opened")
        line(5, "said <b>during</b> the demo")
        line(9, "第二句")
        write_json(self.store.status_path, {"mode": "listening", "updated_at": iso(now()),
                                            "mic": "open", "level_db": -30.0, "busy": True})
        client = create_app(self.config).test_client()
        html = client.get("/live").get_data(as_text=True)
        self.assertNotIn("said", html)          # Lines arrive through the API, never in the page.
        self.assertNotIn("/day/", html)         # No way from the live page to other days.
        reply = client.get("/api/live", query_string={"since": opened.isoformat()})
        self.assertTrue(reply.cache_control.no_store)
        self.assertEqual([row["text"] for row in reply.json["lines"]],
                         ["said <b>during</b> the demo", "第二句"])
        self.assertEqual((reply.json["capture"]["mic"], reply.json["busy"], reply.json["level_db"]),
                         ("on", True, -30.0))
        later = (opened + timedelta(seconds=8)).astimezone().isoformat().replace("+00:00", "Z")
        self.assertEqual(len(client.get("/api/live", query_string={"since": later}).json["lines"]), 1)
        for bad in ("", "yesterday", "2026-12-07T19:30:00"):
            self.assertEqual(client.get("/api/live", query_string={"since": bad}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
