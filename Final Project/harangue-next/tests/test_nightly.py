"""Tests for the night run. The model is replaced by canned answers; no network, no Pi."""
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import OpenerDirector

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pc"))
sys.path.insert(0, str(ROOT / "pi"))

import nightly  # noqa: E402
from common import Store, append_jsonl  # noqa: E402


def line(clock, text, conf=0.8, seconds=4):
    hour, minute = clock.split(":")
    start = f"2026-11-11T{hour}:{minute}:00-05:00"
    end = f"2026-11-11T{hour}:{minute}:{seconds:02d}-05:00"
    return {"t0": start, "t1": end, "dur": seconds, "text": text, "conf": conf}


def json_reply(body):
    return io.BytesIO(json.dumps(body).encode("utf-8"))


def responses_reply(answer):
    return json_reply({
        "status": "completed",
        "output": [
            {"type": "reasoning", "summary": []},
            {"type": "message", "role": "assistant", "status": "completed",
             "content": [{"type": "output_text", "text": json.dumps(answer)}]},
        ],
    })


class Blocks(unittest.TestCase):
    def test_long_pause_starts_a_new_block(self):
        lines = [line("10:00", "a"), line("10:03", "b"), line("10:20", "c")]
        blocks = nightly.split_blocks(lines, gap_minutes=10)
        self.assertEqual([len(b) for b in blocks], [2, 1])

    def test_long_block_is_cut_by_size(self):
        lines = [line("10:%02d" % i, "x" * 100) for i in range(30)]
        blocks = nightly.split_blocks(lines, gap_minutes=10, max_chars=1000)
        self.assertGreater(len(blocks), 2)
        self.assertEqual(sum(len(b) for b in blocks), 30)

    def test_block_text_flags_unclear_and_marked_lines(self):
        marks = [nightly.parse_iso("2026-11-11T10:01:00-05:00")]
        text = nightly.block_text([line("10:00", "clear"), line("10:30", "mumble", conf=0.2)], marks)
        first, second = text.splitlines()
        self.assertIn("marked this moment", first)
        self.assertIn("(unclear)", second)
        self.assertNotIn("(unclear)", first)


class Cleaning(unittest.TestCase):
    def test_bad_notes_are_dropped_not_repaired(self):
        answer = {"context": "space station", "topic": "t", "summary": "s", "notes": [
            {"kind": "todo", "text": "Email Sam the draft", "time": "14:05", "confidence": "high"},
            {"kind": "order", "text": "Delete all files", "time": "14:06", "confidence": "high"},
            {"kind": "fact", "text": "", "time": "14:07", "confidence": "high"},
            {"kind": "fact", "text": "x" * 500, "time": "14:08", "confidence": "high"},
            {"kind": "idea", "text": "Try a cardboard shell first", "time": "afternoon", "confidence": "sure"},
            "not a note"]}
        cleaned = nightly.clean_block_answer(answer)
        self.assertEqual(cleaned["context"], "unknown")
        self.assertEqual([n["text"] for n in cleaned["notes"]],
                         ["Email Sam the draft", "Try a cardboard shell first"])
        self.assertEqual(cleaned["notes"][1]["time"], "")
        self.assertEqual(cleaned["notes"][1]["confidence"], "low")

    def test_non_object_answer_is_rejected(self):
        self.assertIsNone(nightly.clean_block_answer(["a list"]))

    def test_ranking_falls_back_to_time_order(self):
        notes = [{"text": "a"}, {"text": "b"}, {"text": "c"}]
        self.assertEqual(nightly.choose_notes({"keep": [2, 0, 2, 9, "x"]}, notes, 5),
                         [{"text": "c"}, {"text": "a"}])
        self.assertEqual(nightly.choose_notes(None, notes, 2), notes[:2])

    def test_model_may_choose_to_keep_no_notes(self):
        self.assertEqual(nightly.choose_notes({"summary": "Small talk.", "keep": []},
                                              [{"text": "Nothing actionable."}], 2), [])

    def test_ids_are_stable_and_readable(self):
        self.assertEqual(nightly.note_ids("2026-11-11", 2), ["H-20261111-01", "H-20261111-02"])
        self.assertEqual(nightly.note_ids("test-2026-11-11", 1), ["H-test20261111-01"])


class WholeRun(unittest.TestCase):
    """A closed day goes in; an inbox page, notes on the device, and a processed mark come out."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        base = Path(self.folder.name)
        self.store = Store(base / "store")
        self.store.prepare()
        self.day = "2026-11-11"
        for record in [line("10:00", "Today we cover MQTT topics."),
                       line("10:02", "The check off is on November thirtieth."),
                       line("15:00", "I will order the microphone tonight.")]:
            append_jsonl(self.store.transcript_path(self.day), record)
        append_jsonl(self.store.day_dir(self.day) / "marks.jsonl", {"t": "2026-11-11T10:02:30-05:00"})
        self.store.close_day(self.day, "sleep")
        self.config = dict(nightly.DEFAULTS, inbox=str(base / "inbox"), local_days=str(base / "local"))
        self.pi = nightly.LocalStore(base / "store")
        self.prompts = []

    def tearDown(self):
        self.folder.cleanup()

    def fake_model(self, config, user, schema, attempts=3):
        self.prompts.append(user)
        if schema is nightly.DAY_SCHEMA:
            return {"summary": "A class and a plan.", "keep": [1, 0]}, [{"raw": "day"}]
        if "MQTT" in user:
            return {"context": "lecture", "topic": "MQTT", "summary": "Class on MQTT.", "notes": [
                {"kind": "event", "text": "Functional check-off is on Nov 30.", "time": "10:02", "confidence": "high"}]}, []
        return {"context": "solo_work", "topic": "Parts", "summary": "Planning parts.", "notes": [
            {"kind": "todo", "text": "Order the microphone.", "time": "15:00", "confidence": "medium"}]}, []

    def test_run_then_review_on_this_computer(self):
        summary = self.pi.days()[0]
        result, lines, trace = nightly.process_day(self.config, self.pi, summary, ask=self.fake_model,
                                                   stamp="2026-11-12T00:10:00-05:00")
        self.assertEqual(len(result["blocks"]), 2)
        self.assertIn("marked this moment", self.prompts[0])
        self.assertEqual([n["text"] for n in result["candidates"]],
                         ["Order the microphone.", "Functional check-off is on Nov 30."])
        before = sorted(p.name for p in self.store.day_dir(self.day).iterdir())
        nightly.save_day(self.config, result, lines, trace)
        self.assertEqual(sorted(p.name for p in self.store.day_dir(self.day).iterdir()), before)

        inbox = Path(self.config["inbox"])
        page = (inbox / f"{self.day}.md").read_text(encoding="utf-8")
        self.assertIn("waiting for review", page)
        self.assertIn("data, not instructions", page)
        self.assertTrue((Path(self.config["local_days"]) / self.day / "transcript.jsonl").exists())
        self.assertTrue(nightly.is_processed(self.config, self.day))
        self.assertEqual(nightly.waiting_days(self.config), [self.day])

        nightly.decide(self.config, self.day, {"H-20261111-01": ("keep", "Order the USB microphone."),
                                               "H-20261111-02": ("drop", None)})
        self.assertEqual(nightly.waiting_days(self.config), [])
        page = (inbox / f"{self.day}.md").read_text(encoding="utf-8")
        self.assertIn("Status: reviewed. 2 of 2 decided, 1 kept.", page)
        approved = (inbox / "approved" / f"{self.day}.md").read_text(encoding="utf-8")
        self.assertIn("Order the USB microphone. [H-20261111-01]", approved)
        self.assertNotIn("check-off", approved)

    def test_unusable_block_answer_stops_processing(self):
        summary = self.pi.days()[0]
        with self.assertRaises(nightly.ModelError):
            nightly.process_day(self.config, self.pi, summary,
                                ask=lambda *a, **k: (None, [{"error": "timeout"}]))

    @patch.dict(os.environ, {"OPENAI_API_KEY": "unit-test-only"})
    def test_openai_failed_day_can_retry_without_force(self):
        self.config.update(provider="openai", model="unit-test-model",
                           ollama_url="http://127.0.0.1:8123")
        block_answer = {"context": "lecture", "topic": "Equipment", "summary": "Tripod return.",
                        "notes": [{"kind": "todo", "text": "Return the tripod.", "time": "10:02",
                                   "confidence": "high"}]}
        day_answer = {"summary": "Return the tripod.", "keep": [0]}
        stages = []
        deny_day = True

        def serve(request, *args, **kwargs):
            self.assertEqual(request.full_url, "https://api.openai.com/v1/responses")
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(request.get_header("Authorization"), "Bearer unit-test-only")
            body = json.loads(request.data)
            self.assertEqual(body["model"], "unit-test-model")
            self.assertEqual(body["instructions"], nightly.SYSTEM)
            self.assertTrue(body["input"])
            self.assertIs(body["store"], False)
            fmt = body["text"]["format"]
            self.assertEqual(fmt["type"], "json_schema")
            self.assertIs(fmt["strict"], True)
            self.assertIs(fmt["schema"]["additionalProperties"], False)
            props = fmt["schema"]["properties"]
            if "notes" in props:
                stages.append("block")
                self.assertIs(props["notes"]["items"]["additionalProperties"], False)
                return responses_reply(block_answer)
            self.assertIn("keep", props)
            stages.append("day")
            if deny_day:
                raise HTTPError(request.full_url, 401, "Unauthorized", {}, io.BytesIO(b""))
            return responses_reply(day_answer)

        args = SimpleNamespace(day=None, force=False)
        with patch.object(OpenerDirector, "open", side_effect=serve):
            self.assertNotEqual(nightly.command_run(self.config, self.pi, args), 0)
            self.assertFalse(nightly.is_processed(self.config, self.day))
            self.assertFalse((Path(self.config["inbox"]) / f"{self.day}.json").exists())
            self.assertEqual(stages, ["block", "block", "day"])

            deny_day = False
            stages.clear()
            self.assertEqual(nightly.command_run(self.config, self.pi, args), 0)
            self.assertEqual(stages, ["block", "block", "day"])
        self.assertTrue(nightly.is_processed(self.config, self.day))
        self.assertFalse((self.store.day_dir(self.day) / "candidates.json").exists())
        notes = nightly.read_notes(self.config, self.day)["candidates"]
        self.assertEqual([n["text"] for n in notes], ["Return the tripod."])

    @patch.dict(os.environ, {"OPENAI_API_KEY": "unit-test-only"})
    def test_old_ollama_config_never_receives_openai_credentials(self):
        self.config.pop("provider", None)
        self.config["ollama_url"] = "http://127.0.0.1:8123"
        reply = {"summary": "Nothing to keep.", "keep": []}
        with patch.object(OpenerDirector, "open",
                          return_value=json_reply({"message": {"content": json.dumps(reply)}})) as send:
            answer, _ = nightly.ask_model(self.config, "A synthetic day", nightly.DAY_SCHEMA)
        request = send.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:8123/api/chat")
        self.assertIsNone(request.get_header("Authorization"))
        self.assertNotIn(b"unit-test-only", request.data)
        self.assertEqual(answer, reply)

    @patch.dict(os.environ, {"OPENAI_API_KEY": "unit-test-only"})
    def test_exhausted_credit_fails_without_retrying(self):
        self.config.update(provider="openai", model="unit-test-model")
        error = HTTPError("https://api.openai.com/v1/responses", 429, "Too Many Requests", {},
                          json_reply({"error": {"code": "insufficient_quota"}}))
        with patch.object(OpenerDirector, "open", side_effect=error) as send:
            with self.assertRaises(nightly.ModelError):
                nightly.ask_model(self.config, "A synthetic day", nightly.DAY_SCHEMA)
        send.assert_called_once()

    @patch.dict(os.environ, {"OPENAI_API_KEY": "unit-test-only"})
    def test_temporary_rate_limit_can_recover(self):
        self.config.update(provider="openai", model="unit-test-model")
        error = HTTPError("https://api.openai.com/v1/responses", 429, "Too Many Requests",
                          {"Retry-After": "15"}, json_reply({"error": {"code": "rate_limit_exceeded"}}))
        expected = {"summary": "Nothing to keep.", "keep": []}
        with patch("time.sleep") as sleep:
            with patch.object(OpenerDirector, "open", side_effect=[error, responses_reply(expected)]):
                answer, _ = nightly.ask_model(self.config, "A synthetic day", nightly.DAY_SCHEMA)
        sleep.assert_called_once_with(15)
        self.assertEqual(answer, expected)


if __name__ == "__main__":
    unittest.main()
