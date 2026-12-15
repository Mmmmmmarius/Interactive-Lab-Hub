"""The night run with the whole-day read: Pi store in, reviewable notes with their lines out."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pc"))
sys.path.insert(0, str(ROOT / "pi"))

import nightly  # noqa: E402
from common import Store, append_jsonl  # noqa: E402

DAY = "2026-11-11"


def line(clock, text):
    return {"t0": f"{DAY}T{clock}-05:00", "t1": f"{DAY}T{clock[:6]}{int(clock[6:]) + 3:02d}-05:00",
            "dur": 3, "text": text, "conf": 0.8}


class NightWholeRead(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.store = Store(self.base / "store")
        self.store.prepare()
        for record in [line("10:00:00", "The old bracket"), line("10:00:04", "cracked when I closed the lid."),
                       line("10:05:00", "Maybe a dashboard later."), line("10:06:00", "Mm."),
                       line("10:07:00", "Remind me on 2026-11-13 at 15:00 to bring the sample."),
                       line("10:08:00", "Remind me sometime to buy solder.")]:
            append_jsonl(self.store.transcript_path(DAY), record)
        append_jsonl(self.store.day_dir(DAY) / "marks.jsonl", {"t": f"{DAY}T10:00:10-05:00"})
        self.store.close_day(DAY, "sleep")
        self.config = dict(nightly.DEFAULTS, provider="codex", inbox=str(self.base / "inbox"),
                           local_days=str(self.base / "local"))
        self.pi = nightly.LocalStore(self.base / "store")
        self.documents = []
        self.proposals = [
            {"kind": "memory", "stance": "observed", "text": "旧支架在合盖时裂了。", "refs": ["L001", "L002"]},
            {"kind": "memory", "stance": "idea", "text": "以后会做仪表板。", "refs": ["L003"]},
            {"kind": "memory", "stance": "observed", "text": "支架是铝的。", "refs": ["L001"]},
            {"kind": "reminder", "stance": "observed", "text": "带样件", "refs": ["L005"]},
            {"kind": "reminder", "stance": "observed", "text": "买焊锡", "refs": ["L006"]}]
        self.verdicts = {"以后会做仪表板。": ("overstated", "原话是也许。"), "支架是铝的。": ("unsupported", "没有提到材料。")}

    def model(self, engine, step, document, schema):
        self.documents.append((engine, step, document))
        if step == "read":
            answer = {"candidates": self.proposals}
        else:
            answer = {"checks": [dict(zip(("verdict", "note"), self.verdicts.get(item["text"], ("supported", ""))),
                                      id=item["id"]) for item in json.loads(document)["candidates"]]}
        return answer, json.dumps(answer, ensure_ascii=False)

    def run_night(self):
        summary = self.pi.days()[0]
        result, lines, trace = nightly.process_day_whole(self.config, self.pi, summary, ask=self.model,
                                                         stamp="2026-11-12T00:10:00-05:00")
        return nightly.save_day(self.config, result, lines, trace), trace

    def test_day_becomes_reviewable_notes_with_their_lines(self):
        result, trace = self.run_night()
        self.assertEqual([step for _, step, _ in self.documents], ["read", "audit"])
        self.assertIn("（按键标记） The old bracket", self.documents[0][2])
        self.assertNotIn("（按键标记） Maybe a dashboard", self.documents[0][2])
        notes = result["candidates"]
        self.assertEqual([(n["id"], n["kind"], n["time"], n["confidence"]) for n in notes],
                         [("H-20261111-01", "fact", "10:00", "high"), ("H-20261111-02", "idea", "10:05", "medium"),
                          ("H-20261111-03", "reminder", "10:07", "high"), ("H-20261111-04", "question", "10:08", "high")])
        self.assertEqual(notes[0]["quotes"], [{"time": "10:00:00", "text": "The old bracket"},
                                              {"time": "10:00:04", "text": "cracked when I closed the lid."}])
        self.assertEqual((notes[2]["text"], notes[2]["due"]),
                         ("Remind me on 2026-11-13 at 15:00 to bring the sample.", "2026-11-13T15:00:00-05:00"))
        self.assertEqual(notes[3]["due"], "")
        self.assertEqual(len(trace[-1]["rejected"]), 2)  # The vague reminder and the unsupported claim.

        # The Pi store is only read: no notes, decisions or processed mark appear on it.
        self.assertEqual(sorted(p.name for p in self.store.day_dir(DAY).iterdir()),
                         ["closed.json", "marks.jsonl", "transcript.jsonl"])
        self.assertFalse(self.store.day_summary(DAY)["processed"])
        self.assertTrue(nightly.is_processed(self.config, DAY))
        # Quoted speech stays in the private folder; the shared inbox carries the notes alone.
        shared = (self.base / "inbox" / f"{DAY}.md").read_text(encoding="utf-8")
        shared += (self.base / "inbox" / f"{DAY}.json").read_text(encoding="utf-8")
        self.assertIn("waiting for review", shared)
        self.assertNotIn("cracked when I closed the lid", shared)
        page = (self.base / "local" / DAY / "review.md").read_text(encoding="utf-8")
        self.assertIn("- 10:00:04 cracked when I closed the lid.", page)
        self.assertIn("check: overstated. 原话是也许。", page)
        self.assertNotIn("## Timeline", page)
        saved = json.loads((self.base / "local" / DAY / "night-run.json").read_text(encoding="utf-8"))
        self.assertEqual([entry.get("step") for entry in saved], [None, "read", "audit", None])

        shown, answers = [], iter(["k", "d", "e", "Bring the sample on Friday at 3.", "q"])
        args = SimpleNamespace(day=None, keep=None, drop=None, undo=None)
        self.assertEqual(nightly.command_review(self.config, args, ask=lambda prompt: next(answers),
                                                show=shown.append), 0)
        self.assertIn("    10:00:04 cracked when I closed the lid.", shown)
        self.assertIn("3 of 4 decided, 2 kept", shown[-1])
        approved = (self.base / "inbox" / "approved" / f"{DAY}.md").read_text(encoding="utf-8")
        self.assertIn("旧支架在合盖时裂了。 [H-20261111-01]", approved)
        self.assertNotIn("仪表板", approved)
        self.assertIn("(reminder) Bring the sample on Friday at 3. · at: 2026-11-13T15:00:00-05:00 [H-20261111-03]", approved)
        self.assertEqual(nightly.waiting_days(self.config), [DAY])

        args = SimpleNamespace(day=DAY, keep=["H-20261111-04"], drop=None, undo=["H-20261111-01"])
        self.assertEqual(nightly.command_review(self.config, args, show=shown.append), 0)
        approved = (self.base / "inbox" / "approved" / f"{DAY}.md").read_text(encoding="utf-8")
        self.assertNotIn("H-20261111-01", approved)
        self.assertIn("H-20261111-04", approved)

    def test_question_about_a_failed_reminder_uses_the_language_that_was_spoken(self):
        result, _ = self.run_night()
        self.assertTrue(result["candidates"][3]["text"].startswith("This sounds like a reminder"))

    def test_rerun_keeps_published_ids_and_does_not_repeat_a_reworded_note(self):
        self.run_night()
        nightly.decide(self.config, DAY, {"H-20261111-01": ("keep", None)})
        self.proposals[0] = dict(self.proposals[0], text="合上笔记本时旧支架开裂。")
        self.proposals.append({"kind": "memory", "stance": "observed", "text": "有人应了一声。", "refs": ["L004"]})
        result, _ = self.run_night()
        self.assertEqual([(n["id"], n["text"]) for n in result["candidates"]][::4],
                         [("H-20261111-01", "旧支架在合盖时裂了。"), ("H-20261111-05", "有人应了一声。")])
        self.assertEqual(len(result["candidates"]), 5)

    def test_rerun_replaces_undecided_notes_instead_of_adding_to_them(self):
        first, _ = self.run_night()
        # The second reading words every note differently and no longer finds the last one.
        self.proposals[:] = [dict(p, text=p["text"] + " 第二次。") for p in self.proposals[:-1]]
        second, _ = self.run_night()
        self.assertEqual([n["id"] for n in second["candidates"]], [n["id"] for n in first["candidates"]][:-1])
        self.assertTrue(all(n["text"].endswith("第二次。") for n in second["candidates"][:2]))
        page = (self.base / "inbox" / "handoff" / f"{DAY}.md").read_text(encoding="utf-8")
        self.assertNotIn(first["candidates"][-1]["id"], page)

    def test_listed_workspace_records_reach_the_model_and_nothing_else_does(self):
        workspace = self.base / "workspace"
        workspace.mkdir()
        (workspace / "card.md").write_text("The bracket is printed in PLA.", encoding="utf-8")
        (workspace / "other.md").write_text("unlisted", encoding="utf-8")
        sources = self.base / "sources.json"
        sources.write_text(json.dumps({"workspace": str(workspace), "sources": [{"id": "card", "path": "card.md"}]}),
                           encoding="utf-8")
        self.config["workspace_sources"] = str(sources)
        _, trace = self.run_night()
        self.assertIn("printed in PLA", self.documents[0][2])
        self.assertNotIn("unlisted", self.documents[0][2])
        self.assertEqual(trace[0]["context"], ["card"])

    def test_failed_model_call_publishes_nothing(self):
        def broken(engine, step, document, schema):
            raise RuntimeError("Codex 登录无效或已过期")
        with self.assertRaises(nightly.ModelError):
            nightly.process_day_whole(self.config, self.pi, self.pi.days()[0], ask=broken)
        self.assertFalse(nightly.is_processed(self.config, DAY))
        self.assertFalse((self.base / "inbox").exists())

    def test_day_without_speech_calls_no_model(self):
        self.store.transcript_path(DAY).write_text("", encoding="utf-8")
        result, _, _ = nightly.process_day_whole(self.config, self.pi, self.pi.days()[0],
                                                 ask=lambda *a: self.fail("model was called"))
        self.assertEqual(result["candidates"], [])


class NightThreeGoals(unittest.TestCase):
    """A deliverable tied to a calendar entry, a lookup for a half-finished plan, plain to-dos."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        store = Store(self.base / "store")
        store.prepare()
        for record in [line("09:00:00", "报销单周五之前得交。"), line("13:05:00", "新加一个 usability report"),
                       line("13:05:04", "二十二号交。"), line("15:00:00", "机票买了，住的地方还没订。"),
                       line("15:00:04", "一月十六号到二十号，西雅图。")]:
            append_jsonl(store.transcript_path(DAY), record)
        store.close_day(DAY, "sleep")
        (self.base / "calendar").mkdir()
        (self.base / "calendar" / f"{DAY}.json").write_text(json.dumps([
            {"id": "sync", "text": "PM 5310 · team sync", "t0": f"{DAY}T13:00:00-05:00", "t1": f"{DAY}T13:45:00-05:00"},
            {"id": "lecture", "text": "HCI 5420 · Lecture", "t0": f"{DAY}T09:30:00-05:00", "t1": f"{DAY}T10:45:00-05:00"}]),
            encoding="utf-8")
        self.config = dict(nightly.DEFAULTS, provider="codex", inbox=str(self.base / "inbox"),
                           local_days=str(self.base / "local"), calendar=str(self.base / "calendar"), research=True)
        self.pi = nightly.LocalStore(self.base / "store")
        self.asked = []

    def model(self, engine, step, document, schema):
        if step == "read":
            self.document = document
            row = {"stance": "observed", "project": "", "when": "", "lookup": ""}
            answer = {"candidates": [
                {**row, "kind": "todo", "text": "交报销单。", "when": "周五之前", "refs": ["L001"], "lookup": "不该留下"},
                {**row, "kind": "deliverable", "text": "新增 usability report。", "project": "PM 5310 · team sync",
                 "when": "二十二号", "refs": ["L002", "L003", "C1"]},
                {**row, "kind": "deliverable", "text": "报销单是一件交付物。", "project": "HCI 5420 · Lecture",
                 "refs": ["L001", "C1"]},
                {**row, "kind": "prepare", "text": "机票已买，住宿未订。", "refs": ["L004", "L005"],
                 "lookup": "Seattle hotels, check in 2027-01-16, check out 2027-01-20, 1 guest"}]}
        else:
            answer = {"checks": [{"id": item["id"], "verdict": "supported", "note": ""}
                                 for item in json.loads(document)["candidates"]]}
        return answer, json.dumps(answer, ensure_ascii=False)

    def research(self, lookup):
        self.asked.append(lookup)
        return {"summary": "Two fit.", "caveats": "Rates change.", "options": [
            {"name": "Hotel A", "area": "Downtown", "price": "USD 180 per night", "why": "Close.",
             "url": "https://example.com/a"}]}

    def run_night(self, research=None):
        result, lines, trace = nightly.process_day_whole(
            self.config, self.pi, self.pi.days()[0], ask=self.model, stamp="2026-11-12T00:10:00-05:00",
            research=research or self.research)
        return nightly.save_day(self.config, result, lines, trace), trace

    def test_calendar_places_the_deliverable_and_the_lookup_reaches_the_day_handoff(self):
        result, trace = self.run_night()
        self.assertIn(f"这一天是 {DAY}，星期三。", self.document)
        self.assertIn("- C1 13:00:00–13:45:00 PM 5310 · team sync", self.document)
        todo, deliverable, misplaced, prepare = result["candidates"]
        self.assertEqual((todo["kind"], todo["when"], todo["lookup"], todo["due"]), ("todo", "周五之前", "", ""))
        self.assertEqual((deliverable["kind"], deliverable["project"], deliverable["records"]),
                         ("deliverable", "PM 5310 · team sync", ["sync"]))
        # A calendar entry at another time cannot name the course of a morning remark.
        self.assertEqual((misplaced["project"], misplaced["records"]), ("", []))
        # Only the lookup text went to the search; no transcript line did.
        self.assertEqual(self.asked, ["Seattle hotels, check in 2027-01-16, check out 2027-01-20, 1 guest "
                                      f"（这件事是在 {DAY} 说的。）"])
        self.assertEqual(prepare["research"]["options"][0]["name"], "Hotel A")
        self.assertEqual(trace[-1]["step"], "research")
        brief = (self.base / "inbox" / "handoff" / f"{DAY}.md").read_text(encoding="utf-8")
        for expected in ("## Suggested reminders", "- 交报销单。 · when: as spoken, 周五之前", "### PM 5310 · team sync", "- Due as spoken: 二十二号",
                         "## Situations that may need a search",
                         "- Suggested search: Seattle hotels, check in 2027-01-16, check out 2027-01-20, 1 guest", "| Hotel A | Downtown | USD 180 per night | Close. | https://example.com/a |",
                         "Nothing was scheduled, searched, booked"):
            self.assertIn(expected, brief)
        self.assertNotIn("机票买了，住的地方还没订", brief)  # No transcript line in the shared folder.
        nightly.decide(self.config, DAY, {todo["id"]: ("drop", None)})
        self.assertNotIn("交报销单", (self.base / "inbox" / "handoff" / f"{DAY}.md").read_text(encoding="utf-8"))

    def test_a_failed_or_disabled_lookup_does_not_fail_the_day(self):
        def broken(lookup):
            raise RuntimeError("Codex 服务连接失败")
        result, _ = self.run_night(research=broken)
        self.assertEqual(result["candidates"][3]["research"]["error"], "Codex 服务连接失败")
        self.assertIn("did not finish: Codex 服务连接失败", (self.base / "inbox" / "handoff" / f"{DAY}.md").read_text(encoding="utf-8"))

    def test_lookup_is_off_unless_configured(self):
        self.config["research"] = False
        result, _ = self.run_night()
        self.assertEqual(self.asked, [])
        self.assertNotIn("research", result["candidates"][3])
        page = (self.base / "inbox" / "handoff" / f"{DAY}.md").read_text(encoding="utf-8")
        self.assertIn("- Suggested search: Seattle hotels", page)
        self.assertIn("- Search: not run. Suggested only.", page)
        self.assertFalse((self.base / "outbox").exists())

    def test_the_handoff_page_is_also_written_to_the_outbox(self):
        self.config.update(research=False, handoff_to=str(self.base / "outbox"))
        self.run_night()
        self.assertEqual((self.base / "outbox" / f"harangue-{DAY}.md").read_text(encoding="utf-8"),
                         (self.base / "inbox" / "handoff" / f"{DAY}.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
