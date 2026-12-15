"""Whole-day flow: quotes come from cited line IDs, every rejection keeps its reason."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pc"))
import dryrun_model
import private_dryrun
import whole_contract

DAY = private_dryrun.DEMO_DAY


def document_ids(document, prefix="L"):
    return [word for line in document.splitlines() for word in line.split()[1:2]
            if line.startswith("- " + prefix)]


class Scripted:
    """Answers the read step with fixed proposals and the audit step with fixed verdicts."""

    def __init__(self, proposals, verdicts=None):
        self.proposals, self.verdicts, self.calls = proposals, verdicts or {}, []

    def __call__(self, engine, step, document, schema):
        self.calls.append((step, document, schema))
        if step == "read":
            answer = {"candidates": self.proposals}
        else:
            items = json.loads(document)["candidates"]
            answer = {"checks": [{"id": item["id"], **self.verdicts.get(item["text"], {"verdict": "supported", "note": ""})}
                                 for item in items]}
        return answer, json.dumps(answer, ensure_ascii=False)


def memory(text, refs, stance="observed", kind="memory"):
    return {"kind": kind, "stance": stance, "text": text, "refs": refs}


class WholeRead(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.private = Path(temp.name) / "LOCAL_ONLY"
        self.private.mkdir()

    def run_demo(self, model):
        folder = private_dryrun.run(DAY, self.private, demo=True, engine="local", flow="whole", ask_model=model)
        load = lambda name: json.loads((folder / name).read_text(encoding="utf-8"))
        return folder, load("02_audit.json")["audit"]["candidates"], load("rejected.json")

    def test_fact_spanning_lines_keeps_every_cited_line_as_its_quote(self):
        model = Scripted([memory("原型用一块小太阳能板给水泵供电。", ["L001", "L002", "L003"])])
        folder, kept, rejected = self.run_demo(model)
        self.assertEqual([(item["kind"], item["refs"]) for item in kept], [("memory", ["L001", "L002", "L003"])])
        self.assertEqual(rejected, [])
        page = (folder / "03_review.md").read_text(encoding="utf-8")
        for words in ("Okay 所以这个浇水器的原型现在", "是用一块小太阳能板", "给水泵供电的。"):
            self.assertIn(words, page)

    def test_model_sees_the_whole_day_and_the_supplied_records_in_one_call(self):
        model = Scripted([])
        self.run_demo(model)
        self.assertEqual([step for step, _, _ in model.calls], ["read"])
        document = model.calls[0][1]
        self.assertEqual(len(document_ids(document)), len(private_dryrun.WHOLE_DEMO_LINES))
        self.assertIn("自动上传尚未实现", document)
        self.assertEqual(document_ids(document, "B") + document_ids(document, "C"), ["B1", "C1"])

    def test_conflict_with_an_older_record_is_kept_with_both_sources(self):
        claim = "讲解说每晚十点自动上传湿度数据，记录写的是仍靠手动导出，两者不一致。"
        _, kept, _ = self.run_demo(Scripted([memory(claim, ["L007", "L008", "B1"], stance="claimed")]))
        self.assertEqual((kept[0]["stance"], kept[0]["refs"]), ("claimed", ["L007", "L008", "B1"]))

    def test_only_a_standalone_request_becomes_a_reminder_with_the_spoken_time(self):
        proposals = [memory("给兰花浇水", ["L010"], kind="reminder"),      # an example
                     memory("取旧盒子", ["L013"], kind="reminder"),        # negated
                     memory("二十分钟后", ["L014"], kind="reminder"),      # bare timer
                     memory("带样件，记得早点出门", ["L012"], kind="reminder")]
        _, kept, rejected = self.run_demo(Scripted(proposals))
        self.assertEqual([(item["text"], item["due"]) for item in kept if item["kind"] == "reminder"],
                         [("提醒我在 2030-05-20 15:00 带样件去试装。", "2030-05-20T15:00:00-04:00")])
        self.assertEqual([item["due"] for item in kept if item["kind"] != "reminder"], ["", "", ""])
        self.assertEqual(len(rejected), 3)
        self.assertTrue(all("提醒" in item["reason"] for item in rejected))

    def test_request_that_fails_the_rule_is_shown_as_a_question_and_never_scheduled(self):
        folder, kept, rejected = self.run_demo(Scripted([memory("取旧盒子", ["L013"], kind="reminder")]))
        self.assertEqual([(item["kind"], item["stance"], item["due"], item["refs"]) for item in kept],
                         [("question", "suggestion", "", ["L013"])])
        self.assertIn("取旧盒子", kept[0]["text"])
        self.assertEqual(len(rejected), 1)
        self.assertIn("不用提醒我在 2030-05-20 16:00 取旧盒子。", (folder / "03_review.md").read_text(encoding="utf-8"))

    def test_example_introduced_by_a_cue_that_ends_on_the_verb_is_not_a_request(self):
        def lines(*texts):
            return {f"L{n}": {"t0": f"{DAY}T10:00:{n * 5:02d}-04:00", "t1": f"{DAY}T10:00:{n * 5 + 3:02d}-04:00",
                              "text": text} for n, text in enumerate(texts, 1)}
        chinese = "提醒我在 2030-05-21 09:00 给兰花浇水。"
        english = "Remind me on 2030-05-21 at 09:00 to water the orchid."
        for cue, request in (("比如你以后可以直接说", chinese), ("比方说你对它讲", chinese),
                             ("So you could just say", english), ("You can tell it something like", english)):
            with self.subTest(cue=cue):
                self.assertEqual(whole_contract.supported_reminders(lines(cue, request)), {})
        for lead in ("对了", "还有一件事", "Okay so"):
            with self.subTest(lead=lead):
                self.assertEqual(list(whole_contract.supported_reminders(lines(lead, chinese))), ["L2"])

    def test_rejections_keep_the_proposal_and_a_reason(self):
        proposals = [memory("只有记录。", ["B1"]),
                     memory("", ["L001"]),
                     memory("重复引用。", ["L004", "L005"]),
                     memory("重复引用，换了说法。", ["L005", "L004"])]
        _, kept, rejected = self.run_demo(Scripted(proposals))
        self.assertEqual([item["text"] for item in kept], ["重复引用。"])
        self.assertEqual([item["proposal"] for item in rejected], [proposals[0], proposals[1], proposals[3]])
        self.assertTrue(all(item["step"] == "read" and item["reason"] for item in rejected))

    def test_scheduled_event_at_another_time_is_not_counted_as_support(self):
        late = {"t0": f"{DAY}T18:00:00-04:00", "t1": f"{DAY}T18:00:03-04:00", "text": "The stand arrived.", "id": "x"}
        event = {"id": "talk", "text": "Planned talk", "t0": f"{DAY}T10:00:00-04:00", "t1": f"{DAY}T11:00:00-04:00"}
        sources = whole_contract.number_sources([late], [event])
        kept, _ = whole_contract.clean_read({"candidates": [memory("支架到了。", ["L001", "C1"])]}, sources)
        self.assertEqual((kept[0]["refs"], kept[0]["dropped_refs"]), (["L001"], ["C1"]))

    def test_audit_sees_only_cited_sources_and_removes_unsupported_claims(self):
        proposals = [memory("支架晒变形后换成了铝的。", ["L004", "L005", "L006"]),
                     memory("以后会加手机图表。", ["L011"]),
                     memory("水泵是进口的。", ["L003"])]
        verdicts = {"以后会加手机图表。": {"verdict": "overstated", "note": "原话是也许，还没决定。"},
                    "水泵是进口的。": {"verdict": "unsupported", "note": "来源没有提到产地。"}}
        model = Scripted(proposals, verdicts)
        _, kept, rejected = self.run_demo(model)
        self.assertEqual([(item["text"], item["check"]["verdict"]) for item in kept],
                         [("支架晒变形后换成了铝的。", "supported"), ("以后会加手机图表。", "overstated")])
        self.assertEqual(kept[1]["check"]["note"], "原话是也许，还没决定。")
        self.assertEqual([(item["step"], item["reason"]) for item in rejected], [("audit", "来源没有提到产地。")])
        shown = json.loads(model.calls[1][1])["candidates"]
        self.assertEqual([[source["id"] for source in item["sources"]] for item in shown],
                         [["L004", "L005", "L006"], ["L011"], ["L003"]])
        self.assertNotIn("倒计时", model.calls[1][1])

    def test_candidate_the_audit_skipped_is_kept_and_marked_unchecked(self):
        def model(engine, step, document, schema):
            answer = {"candidates": [memory("太阳能板供电。", ["L002"])]} if step == "read" else {"checks": []}
            return answer, "{}"
        _, kept, _ = self.run_demo(model)
        self.assertEqual(kept[0]["check"]["verdict"], "unchecked")

    def test_raw_answers_are_kept_and_a_rerun_makes_no_call_and_no_duplicate(self):
        model = Scripted([memory("太阳能板供电。", ["L002"])])
        folder, kept, _ = self.run_demo(model)
        self.assertIn("太阳能板供电", json.loads((folder / "01_read_raw.json").read_text(encoding="utf-8"))[0])
        self.assertTrue((folder / "02_audit_raw.json").is_file())
        never = Mock(side_effect=AssertionError("a finished day contacted the model"))
        again, kept_again, _ = self.run_demo(never)
        self.assertEqual((again, kept_again), (folder, kept))

    def test_size_limited_model_reads_halves_with_stable_line_ids(self):
        seen = []

        def small(engine, step, document, schema):
            ids = document_ids(document)
            if step == "read" and len(ids) > 8:
                raise dryrun_model.BatchTooLarge("synthetic limit")
            seen.append(ids)
            return ({"candidates": [memory("太阳能板供电。", ["L002"])] if "L002" in ids else []}
                    if step == "read" else {"checks": []}), "{}"
        _, kept, _ = self.run_demo(small)
        self.assertEqual(seen[:2], [[f"L{n:03d}" for n in range(1, 8)], [f"L{n:03d}" for n in range(8, 16)]])
        self.assertEqual([item["refs"] for item in kept], [["L002"]])

    def write_workspace(self):
        workspace = self.private.parent / "workspace"
        (workspace / "board").mkdir(parents=True)
        (workspace / "card.md").write_text("# Card\nThe pump runs from a wall adapter.\n", encoding="utf-8")
        (workspace / "MEMORY.md").write_text("- pump: bought in March\n- rent is due on the first\n", encoding="utf-8")
        (workspace / "board" / "T1.md").write_text("Status: waiting\n## Old snapshot\nprivate history\n", encoding="utf-8")
        (workspace / "secret.md").write_text("never listed", encoding="utf-8")
        return workspace

    def test_only_listed_parts_of_listed_workspace_files_reach_the_model(self):
        workspace = self.write_workspace()
        sources = [{"id": "card", "label": "Card", "path": "card.md"},
                   {"id": "memory", "path": "MEMORY.md", "keep_lines": "pump"},
                   {"id": "task", "path": "board/T1.md", "until": "^## "}]
        (self.private / "sources.json").write_text(
            json.dumps({"workspace": str(workspace), "sources": sources}), encoding="utf-8")
        folder = self.private / "days" / "2030-05-18"
        folder.mkdir(parents=True)
        (folder / "transcript.jsonl").write_text(json.dumps(
            {"t0": "2030-05-18T10:00:00-04:00", "t1": "2030-05-18T10:00:03-04:00", "text": "The pump is on solar now."}),
            encoding="utf-8")
        model = Scripted([memory("水泵改用太阳能，记录写的是墙插。", ["L001", "B1"], stance="claimed")])
        output = private_dryrun.run("2030-05-18", self.private, engine="local", flow="whole", ask_model=model,
                                    workspace_sources="sources.json")
        document = model.calls[0][1]
        for expected in ("wall adapter", "bought in March", "Status: waiting"):
            self.assertIn(expected, document)
        for hidden in ("rent is due", "private history", "never listed"):
            self.assertNotIn(hidden, document)
        sent = json.loads((output / "00_context.json").read_text(encoding="utf-8"))
        self.assertEqual([record["id"] for record in sent], ["card", "memory", "task"])
        kept = json.loads((output / "02_audit.json").read_text(encoding="utf-8"))["audit"]["candidates"]
        self.assertEqual(kept[0]["refs"], ["L001", "B1"])

    def test_workspace_source_outside_the_workspace_or_the_private_root_is_refused(self):
        workspace = self.write_workspace()
        outside = self.private.parent / "elsewhere.md"
        outside.write_text("outside", encoding="utf-8")
        never = Mock(side_effect=AssertionError("a refused source reached the model"))
        folder = self.private / "days" / DAY
        folder.mkdir(parents=True)
        (folder / "transcript.jsonl").write_text(json.dumps(
            {"t0": f"{DAY}T10:00:00-04:00", "t1": f"{DAY}T10:00:03-04:00", "text": "A synthetic line."}), encoding="utf-8")
        (self.private / "sources.json").write_text(json.dumps(
            {"workspace": str(workspace), "sources": [{"id": "x", "path": "../elsewhere.md"}]}), encoding="utf-8")
        loose = self.private.parent / "loose.json"
        loose.write_text(json.dumps({"workspace": str(workspace), "sources": []}), encoding="utf-8")
        for sources in ("sources.json", loose):
            with self.subTest(sources=sources), self.assertRaises(ValueError):
                private_dryrun.run(DAY, self.private, engine="local", flow="whole", ask_model=never,
                                   workspace_sources=sources)
        with self.assertRaises(ValueError):
            private_dryrun.run(DAY, self.private, demo=True, engine="local", flow="whole", ask_model=never,
                               workspace_sources="sources.json")
        never.assert_not_called()

    def test_malformed_read_answer_publishes_nothing(self):
        with self.assertRaises(ValueError):
            self.run_demo(lambda engine, step, document, schema: ({"notes": []}, "{}"))
        self.assertEqual(list(self.private.rglob("01_read.json")), [])
        self.assertEqual(list(self.private.rglob("03_review.md")), [])


if __name__ == "__main__":
    unittest.main()
