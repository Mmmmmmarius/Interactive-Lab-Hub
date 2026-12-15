"""Review state on the home computer: decisions, revocations, reruns and concurrent writers."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP / "pc"))
import nightly


class ReviewOnThisComputer(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name)
        self.inbox = base / "inbox"
        self.config = dict(nightly.DEFAULTS, inbox=str(self.inbox), local_days=str(base / "local"))
        self.day = "test-2025-04-18"
        self.ids = nightly.note_ids(self.day, 2)
        self.approved = self.inbox / "approved" / f"{self.day}.md"
        self.page = self.inbox / f"{self.day}.md"

    def save(self, text, day=None):
        day = day or self.day
        note = {"id": nightly.note_ids(day, 1)[0], "text": text, "kind": "todo", "time": "10:00",
                "block": 0, "confidence": "high"}
        result = {"day": day, "generated_at": "2025-04-18", "model": "fixture",
                  "candidates": [note], "blocks": [], "summary": "", "segments": 1,
                  "speech_seconds": 1, "synthetic": True}
        return nightly.save_day(self.config, result, [], [])

    def test_reverse_last_keep_and_repeat(self):
        self.save("Return the tripod.")
        nightly.decide(self.config, self.day, {self.ids[0]: ("keep", None)})
        self.assertIn("Return the tripod.", self.approved.read_text(encoding="utf-8"))
        nightly.decide(self.config, self.day, {self.ids[0]: ("drop", None)})
        self.assertFalse(self.approved.exists())
        nightly.decide(self.config, self.day, {self.ids[0]: ("undo", None)})
        self.assertIn("waiting for review", self.page.read_text(encoding="utf-8"))
        nightly.decide(self.config, self.day, {self.ids[0]: ("keep", "Return the blue tripod.")})
        self.assertIn("Return the blue tripod. [" + self.ids[0] + "]", self.approved.read_text(encoding="utf-8"))

    def test_published_ids_keep_their_meaning_on_rerun(self):
        self.save("Return the tripod.")
        nightly.decide(self.config, self.day, {self.ids[0]: ("keep", None)})
        result = self.save("Charge the battery.")
        self.assertEqual([(n["id"], n["text"]) for n in result["candidates"]],
                         [(self.ids[0], "Return the tripod."), (self.ids[1], "Charge the battery.")])
        self.assertIn("Return the tripod.", self.approved.read_text(encoding="utf-8"))
        self.assertEqual(nightly.waiting_days(self.config), [self.day])

    def test_decision_for_an_unknown_note_changes_nothing(self):
        self.save("Return the tripod.")
        with self.assertRaises(ValueError):
            nightly.decide(self.config, self.day, {"H-nothing-09": ("keep", None)})
        with self.assertRaises(ValueError):
            nightly.decide(self.config, "2026-01-01", {self.ids[0]: ("keep", None)})
        self.assertFalse(nightly.decisions_path(self.config, self.day).exists())

    def test_decisions_without_their_notes_stop_a_rerun(self):
        self.save("Return the tripod.")
        nightly.decide(self.config, self.day, {self.ids[0]: ("keep", None)})
        (self.inbox / f"{self.day}.json").unlink()
        (Path(self.config["local_days"]) / self.day / "notes.json").unlink()
        with self.assertRaises(RuntimeError):
            self.save("Charge the battery.")

    def test_one_day_waiting_does_not_hide_another(self):
        self.save("Return the tripod.")
        other = "test-2026-12-01"
        self.save("Charge the battery.", day=other)
        nightly.decide(self.config, self.day, {self.ids[0]: ("drop", None)})
        self.assertEqual(nightly.waiting_days(self.config), [other])

    def test_concurrent_publishers_do_not_overwrite(self):
        with nightly.sync_lock(self.config):
            with self.assertRaises(RuntimeError):
                self.save("Return the tripod.")
        self.assertFalse(self.page.exists())

    def test_decisions_live_beside_the_inbox_and_nowhere_else(self):
        self.save("Return the tripod.")
        nightly.decide(self.config, self.day, {self.ids[0]: ("keep", None)}, stamp="2026-12-01T08:00:00-05:00")
        stored = json.loads((self.inbox / "decisions" / f"{self.day}.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["items"][self.ids[0]], {"decision": "keep", "via": "computer",
                                                       "at": "2026-12-01T08:00:00-05:00"})


if __name__ == "__main__":
    unittest.main()
