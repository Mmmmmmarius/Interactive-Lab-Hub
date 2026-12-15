"""End-to-end tests with an isolated transcript and two simulated model calls."""
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pc"))
import private_dryrun
import dryrun_model


DAY = "2030-05-18"
DEMO_DAY = "2030-05-19"
PROMISE = "Remind me on 2030-05-20 at 15:00 to return the borrowed blue tripod."
DUE = "2030-05-20T15:00:00-04:00"


def utterance(text, day=DAY, hour="17"):
    return {"t0": f"{day}T{hour}:10:00-04:00", "t1": f"{day}T{hour}:10:04-04:00",
            "text": text}


class FakeModels:
    """Simulate a grounded commitment, then turn only that evidence into a reminder."""

    def __init__(self):
        self.inputs = []
        self.fail_review = False

    def __call__(self, engine, stage, payload, schema):
        self.inputs.append((engine, stage, payload))
        if "lines" in payload:
            line = payload["lines"][0]
            return {"evidence": [{"kind": "commitment", "text": line["text"], "quote": line["text"],
                                  "refs": [line["id"]]}]}
        if self.fail_review:
            raise RuntimeError("simulated stage two outage")
        evidence = payload["evidence"][0]
        return {"candidates": [{"kind": "reminder", "text": evidence["text"],
                                "refs": [evidence["id"]], "due": DUE}]}


class PrivateDryRun(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.private = Path(temp.name) / "LOCAL_ONLY"
        self.private.mkdir()
        self.models = FakeModels()

    def write_transcript(self, *rows, day=DAY):
        folder = self.private / "days" / day
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "transcript.jsonl").write_text(
            "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def run_local(self, **kwargs):
        return private_dryrun.run(DAY, self.private, engine="local", **kwargs)

    def test_nonoverlapping_calendar_cannot_support_evidence(self):
        self.write_transcript(utterance("This demo shows a green light."))
        window = {"id": "class", "text": "Scheduled demo", "t0": DAY + "T10:00:00-04:00",
                  "t1": DAY + "T11:00:00-04:00"}
        (self.private / "calendar.json").write_text(json.dumps([window]), encoding="utf-8")

        def incorrect_match(engine, stage, payload, schema):
            self.assertEqual(stage, 1)
            line = payload["lines"][0]
            return {"evidence": [{"kind": "fact", "scene": "demo", "basis": "speech_and_context",
                                  "refs": [line["id"], "class"], "quote": line["text"],
                                  "text": "The scheduled demo took place."}]}

        output = self.run_local(context_file="calendar.json", ask_model=incorrect_match)
        evidence = json.loads((output / "01_evidence.json").read_text(encoding="utf-8"))
        self.assertEqual(evidence["scheduled_windows"][0]["overlapping_lines"], 0)
        self.assertEqual(evidence["evidence"], [])

    def assert_unpublished(self):
        for name in ("01_evidence.json", "02_candidates.json", "02_review.md"):
            self.assertEqual(list(self.private.rglob(name)), [])

    def test_missing_codex_cli_stops_without_fallback(self):
        with patch("shutil.which", return_value=None), patch("subprocess.run") as cli, \
             patch("http.client.HTTPConnection") as http:
            with self.assertRaisesRegex(RuntimeError, "Codex CLI"):
                private_dryrun.run(DEMO_DAY, self.private, demo=True, engine="codex")
        cli.assert_not_called()
        http.assert_not_called()
        self.assert_unpublished()

    def test_codex_auth_failure_does_not_echo_the_input(self):
        demo_input = "倒计时20分钟。"

        def unauthorized(command, *, input, **kwargs):
            self.assertIn(demo_input.encode("utf-8"), input)
            return subprocess.CompletedProcess(command, 1, stdout=b"", stderr=b"401 Unauthorized " + input)

        console = io.StringIO()
        with redirect_stdout(console), redirect_stderr(console), \
             patch("shutil.which", return_value="fixture-codex"), \
             patch("subprocess.run", side_effect=unauthorized) as cli, \
             patch("http.client.HTTPConnection") as http:
            with self.assertRaisesRegex(RuntimeError, "登录") as error:
                private_dryrun.run(DEMO_DAY, self.private, demo=True, engine="codex")
        cli.assert_called_once()
        http.assert_not_called()
        self.assertNotIn(demo_input, str(error.exception) + console.getvalue())
        self.assert_unpublished()

    def test_unreachable_ollama_stops_at_loopback_without_codex_fallback(self):
        private_input = "Synthetic input that must stay local."
        self.write_transcript(utterance(private_input))
        with patch("socket.create_connection", side_effect=ConnectionRefusedError(private_input)) as connect, \
             patch("subprocess.run") as cli:
            with self.assertRaisesRegex(RuntimeError, "本机 Ollama") as error:
                self.run_local()
        self.assertEqual(connect.call_count, 1)
        self.assertEqual(connect.call_args.args[0], ("127.0.0.1", 11434))
        cli.assert_not_called()
        self.assertNotIn(private_input, str(error.exception))
        self.assert_unpublished()

    def test_local_batch_split_restores_each_singleton_alias(self):
        lines = [{"id": "source-tripod", **utterance("Tripod returned.")},
                 {"id": "source-stand", **utterance("Stand returned.", hour="18")}]
        batches = []

        def one_at_a_time(instructions, data, schema):
            rows = json.loads(data)["lines"]
            batches.append([row["id"] for row in rows])
            if len(rows) > 1:
                raise dryrun_model.BatchTooLarge("synthetic context limit")
            text = rows[0]["text"]
            return json.dumps({"evidence": [{"kind": "fact", "text": text, "quote": text, "refs": ["L1"]}]})

        with patch.object(dryrun_model, "_local", side_effect=one_at_a_time):
            answer = dryrun_model.ask("local", 1, {"lines": lines, "context": []}, private_dryrun.STAGE1_SCHEMA)
        self.assertEqual(batches, [["L1", "L2"], ["L1"], ["L1"]])
        self.assertEqual([(item["quote"], item["refs"]) for item in answer["evidence"]],
                         [(line["text"], [line["id"]]) for line in lines])

    def test_authorized_codex_day_shares_only_selected_context_and_then_only_evidence(self):
        other_speech = "A synthetic aside that was never selected as evidence."
        self.write_transcript(utterance(PROMISE), utterance(other_speech, hour="18"))
        unselected = "Unselected synthetic day and context."
        self.write_transcript(utterance(unselected, day=DEMO_DAY), day=DEMO_DAY)
        (self.private / "unselected.json").write_text(json.dumps([{"id": "other", "text": unselected}]),
                                                     encoding="utf-8")
        context = self.private / "context.json"
        context.write_text(json.dumps([{"id": "lab", "text": "Synthetic private context sentinel."}]),
                           encoding="utf-8")
        options = {"allow_codex_day": DAY, "context_file": context}
        result = private_dryrun.run(DAY, self.private, ask_model=self.models, **options)
        self.assertTrue(result.resolve().is_relative_to(self.private.resolve()))
        self.assertEqual(len(self.models.inputs), 2)
        first, second = self.models.inputs
        self.assertEqual([(engine, stage) for engine, stage, _ in self.models.inputs], [("codex", 1), ("codex", 2)])
        self.assertEqual([line["text"] for line in first[2]["lines"]], [PROMISE, other_speech])
        self.assertIn("Synthetic private context sentinel.", str(first[2]["context"]))
        self.assertNotIn(unselected, str(self.models.inputs))
        evidence = json.loads((result / "01_evidence.json").read_text(encoding="utf-8"))["evidence"]
        self.assertEqual(second[2], {"evidence": evidence})
        self.assertNotIn(other_speech, str(second[2]))
        self.assertNotIn("private context sentinel", str(second[2]))
        notes = json.loads((result / "02_candidates.json").read_text(encoding="utf-8"))["candidates"]
        self.assertEqual([(n["kind"], n["refs"]) for n in notes], [("reminder", [evidence[0]["id"]])])
        self.assertIn(PROMISE, (result / "02_review.md").read_text(encoding="utf-8"))
        no_calls = Mock(side_effect=AssertionError("completed run contacted the model"))
        self.assertEqual(private_dryrun.run(DAY, self.private, ask_model=no_calls, **options), result)
        no_calls.assert_not_called()

    def test_failed_second_stage_reuses_first_stage_on_retry(self):
        self.write_transcript(utterance(PROMISE))
        self.models.fail_review = True
        with self.assertRaisesRegex(RuntimeError, "simulated stage two outage"):
            self.run_local(ask_model=self.models)
        self.assertEqual(len(list(self.private.rglob("01_evidence.json"))), 1)
        self.assertEqual(list(self.private.rglob("02_candidates.json")), [])
        self.assertEqual(list(self.private.rglob("02_review.md")), [])
        self.models.fail_review = False
        result = self.run_local(ask_model=self.models)
        self.assertTrue((result / "02_review.md").is_file())
        self.assertEqual(len(self.models.inputs), 3)
        self.assertEqual(self.models.inputs[1], self.models.inputs[2])

    def test_interrupt_during_review_leaves_only_the_first_checkpoint(self):
        self.write_transcript(utterance(PROMISE))

        def interrupt(engine, stage, payload, schema):
            if stage == 2:
                raise KeyboardInterrupt("synthetic Ctrl-C")
            return self.models(engine, stage, payload, schema)

        with self.assertRaises(KeyboardInterrupt):
            self.run_local(ask_model=interrupt)
        self.assertEqual(len(list(self.private.rglob("01_evidence.json"))), 1)
        self.assertEqual(list(self.private.rglob("02_candidates.json")), [])
        self.assertEqual(list(self.private.rglob("02_review.md")), [])
        self.models.inputs.clear()
        result = self.run_local(ask_model=self.models)
        self.assertEqual([stage for _, stage, _ in self.models.inputs], [2])
        self.assertTrue((result / "02_candidates.json").is_file())

    def test_changed_transcript_does_not_reuse_old_results(self):
        self.write_transcript(utterance(PROMISE))
        self.run_local(ask_model=self.models)
        changed = "An added line for the same synthetic day."
        self.write_transcript(utterance(PROMISE), utterance(changed, hour="18"))
        self.models.inputs.clear()
        self.run_local(ask_model=self.models)
        self.assertEqual(len(self.models.inputs), 2)
        self.assertIn(changed, [line["text"] for line in self.models.inputs[0][2]["lines"]])

    def test_codex_requires_authorization_for_the_exact_day(self):
        self.write_transcript(utterance(PROMISE))
        ctx = self.private / "context.json"
        ctx.write_text('[{"id":"mine","text":"private sentinel"}]', encoding="utf-8")
        never = Mock(side_effect=AssertionError("a private input reached the model"))
        for auth in ({}, {"allow_codex_day": DEMO_DAY}):
            with self.subTest(auth=auth), self.assertRaises(ValueError):
                private_dryrun.run(DAY, self.private, context_file=ctx, ask_model=never, **auth)
        outside = self.private.parent / "outside.json"
        outside.write_text(ctx.read_text(encoding="utf-8"), encoding="utf-8")
        with self.assertRaises(ValueError):
            private_dryrun.run(DAY, self.private, allow_codex_day=DAY, context_file=outside, ask_model=never)
        with self.assertRaises(ValueError):
            private_dryrun.run(DEMO_DAY, self.private, engine="codex", demo=True,
                               context_file=ctx, ask_model=never)
        never.assert_not_called()

    def test_cli_defaults_to_codex_and_requires_an_explicit_day_grant(self):
        self.write_transcript(utterance(PROMISE))
        args = ["private_dryrun.py", "--root", str(self.private), "--day", DAY, "--flow", "staged"]
        with patch.object(private_dryrun, "ask", self.models), redirect_stdout(io.StringIO()), \
             redirect_stderr(io.StringIO()):
            with patch.object(sys, "argv", args):
                self.assertNotEqual(private_dryrun.main(), 0)
            self.assertEqual(self.models.inputs, [])
            with patch.object(sys, "argv", args + ["--allow-codex-day", DAY]):
                self.assertEqual(private_dryrun.main(), 0)
        self.assertEqual([(engine, stage) for engine, stage, _ in self.models.inputs], [("codex", 1), ("codex", 2)])
        self.assertEqual(self.models.inputs[0][2]["context"], [])

    def test_codex_demo_ignores_file_even_if_its_date_matches(self):
        secret = "SENTINEL: this line belongs to a local file."
        self.write_transcript(utterance(secret, day=DEMO_DAY), day=DEMO_DAY)
        replies = Mock(side_effect=[{"evidence": []}, {"candidates": []}])
        private_dryrun.run(DEMO_DAY, self.private, engine="codex", demo=True, ask_model=replies)
        self.assertTrue(replies.called)
        self.assertNotIn(secret, str(replies.call_args_list))

    def test_invalid_date_outside_context_and_wrong_logical_day_are_rejected(self):
        never = Mock(side_effect=AssertionError("invalid input reached the model"))
        self.write_transcript(utterance(PROMISE))
        outside = self.private.parent / "context.json"
        outside.write_text('[{"id":"outside","text":"outside"}]', encoding="utf-8")
        with self.assertRaises(ValueError):
            self.run_local(context_file=outside, ask_model=never)
        for date in ("2030-02-30", "../2030-05-18"):
            with self.subTest(date=date), self.assertRaises(ValueError):
                private_dryrun.run(date, self.private, engine="local", ask_model=never)
        with self.assertRaises(ValueError):
            private_dryrun.run(DAY, self.private, demo=True, ask_model=never)
        for calendar_day, hour in ((DAY, "03"), (DEMO_DAY, "04")):
            with self.subTest(calendar_day=calendar_day, hour=hour):
                self.write_transcript(utterance(PROMISE, day=calendar_day, hour=hour))
                with self.assertRaises(ValueError):
                    self.run_local(ask_model=never)
        never.assert_not_called()

    def test_transcript_before_four_am_can_belong_to_previous_day(self):
        self.write_transcript(utterance(PROMISE, day=DEMO_DAY, hour="03"))
        self.run_local(ask_model=self.models)
        self.assertEqual(self.models.inputs[0][2]["lines"][0]["text"], PROMISE)

    def test_missing_transcript_cannot_fall_back_to_demo_or_another_day(self):
        self.write_transcript(utterance(PROMISE, day=DEMO_DAY), day=DEMO_DAY)
        never = Mock(side_effect=AssertionError("no selected transcript exists"))
        with self.assertRaises(OSError):
            self.run_local(ask_model=never)
        never.assert_not_called()

    def test_muted_speech_never_reaches_either_stage(self):
        private_aside = "Synthetic muted aside."
        self.write_transcript(utterance(PROMISE), {**utterance(private_aside, hour="18"), "muted": True})
        result = self.run_local(ask_model=self.models)
        self.assertNotIn(private_aside, str(self.models.inputs))
        self.assertNotIn(private_aside, (result / "01_evidence.json").read_text(encoding="utf-8"))

    def test_invalid_evidence_document_stops_before_stage_two(self):
        self.write_transcript(utterance(PROMISE))
        invalid = Mock(return_value={"claims": []})
        with self.assertRaises(ValueError):
            self.run_local(ask_model=invalid)
        invalid.assert_called_once()
        self.assertEqual(list(self.private.rglob("01_evidence.json")), [])
        self.assertEqual(list(self.private.rglob("02_candidates.json")), [])

    def test_stage_one_requires_a_real_line_and_verbatim_quote(self):
        self.write_transcript(utterance(PROMISE))
        def bad_claims(engine, stage, payload, schema):
            if "lines" in payload:
                line_id = payload["lines"][0]["id"]
                return {"evidence": [
                    {"kind": "fact", "text": "Bad source", "refs": ["nonexistent"], "quote": PROMISE},
                    {"kind": "fact", "text": "Bad quote", "refs": [line_id], "quote": "Invented quotation."},
                    {"kind": "commitment", "text": PROMISE, "refs": [line_id], "quote": PROMISE},
                ]}
            self.assertEqual([entry["quote"] for entry in payload["evidence"]], [PROMISE])
            return {"candidates": []}
        result = self.run_local(ask_model=bad_claims)
        evidence = json.loads((result / "01_evidence.json").read_text(encoding="utf-8"))["evidence"]
        self.assertEqual([entry["quote"] for entry in evidence], [PROMISE])

    def test_stage_two_rejects_reference_to_missing_evidence(self):
        self.write_transcript(utterance(PROMISE))

        def bad_reference(engine, stage, payload, schema):
            if "lines" in payload:
                return self.models(engine, stage, payload, schema)
            return {"candidates": [{"kind": "memory", "text": "Invented.", "refs": ["unknown"], "due": ""}]}

        result = self.run_local(ask_model=bad_reference)
        notes = json.loads((result / "02_candidates.json").read_text(encoding="utf-8"))["candidates"]
        self.assertEqual(notes, [])

    def test_new_york_fall_back_requires_an_unambiguous_reminder_time(self):
        ambiguous = "Remind me on 2030-11-03 at 01:30 to return the blue tripod."
        definite = "Remind me on 2030-11-03 at 02:30 to return the green stand."
        self.write_transcript(utterance(ambiguous), utterance(definite, hour="18"))
        proposed = {ambiguous: "2030-11-03T01:30:00-04:00", definite: "2030-11-03T02:30:00-05:00"}

        def propose_both(engine, stage, payload, schema):
            if stage == 1:
                return {"evidence": [{"kind": "commitment", "text": row["text"], "quote": row["text"],
                                      "refs": [row["id"]]} for row in payload["lines"]]}
            return {"candidates": [{"kind": "reminder", "text": item["quote"], "due": proposed[item["quote"]],
                                    "refs": [item["id"]]} for item in payload["evidence"]]}

        result = self.run_local(ask_model=propose_both)
        items = json.loads((result / "02_candidates.json").read_text(encoding="utf-8"))["candidates"]
        self.assertEqual([(item["text"], item["due"]) for item in items if item["kind"] == "reminder"],
                         [(definite, proposed[definite])])

    def test_quoted_negated_and_timer_utterances_cannot_become_reminders(self):
        self.write_transcript(utterance('The trainer used this example: "' + PROMISE + '"'),
                              utterance("不用提醒我在 2030-05-20 15:00 带三脚架。", hour="18"),
                              utterance("倒计时二十分钟。", hour="19"))

        def invent_reminder(engine, stage, payload, schema):
            if "lines" in payload:
                return {"evidence": [
                    {"kind": "commitment", "text": PROMISE, "refs": [line["id"]],
                     "quote": PROMISE if PROMISE in line["text"] else line["text"]}
                    for line in payload["lines"]]}
            return {"candidates": [{"kind": "reminder", "text": PROMISE, "due": DUE,
                                    "refs": [item["id"]]} for item in payload["evidence"]]}

        result = self.run_local(ask_model=invent_reminder)
        notes = json.loads((result / "02_candidates.json").read_text(encoding="utf-8"))["candidates"]
        self.assertNotIn("reminder", [item["kind"] for item in notes])
