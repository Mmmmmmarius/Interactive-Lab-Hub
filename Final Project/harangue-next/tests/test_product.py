"""All inputs are fictional. Exercise the same files as the Pi without starting hardware."""
import json
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import demo
import bridge
import night
from common import append_jsonl, read_json, write_json
from web import create_app


class Product(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.cfg, self.store = demo.prepare(self.base)
        self.day = demo.DAY
        self.folder = self.store.day_dir(self.day)
        self.client = create_app(self.cfg).test_client()

    def tick(self, ask=demo.fixture):
        return night.run(self.cfg, moment=demo.CLOCK, ask=ask)[self.day]

    def digest(self):
        return self.client.get("/api/digest").get_json()

    def change(self, note, decision):
        return self.client.post("/api/digest/decision",
                                json=dict(day=self.day, id=note["id"], decision=decision))

    def recall(self):
        return list(bridge.recall(self.cfg["memory"]))

    def test_ui_and_memory_round_trip(self):
        calls = []
        def fake(*args):
            calls.append(args[1])
            return demo.fixture(*args)
        self.assertEqual(self.tick(fake), "ready")
        doc = self.digest()
        self.assertTrue(doc["demo"])
        self.assertEqual(len(doc["brief"]), 3)
        self.assertEqual(doc["memory"]["count"], 1)
        self.assertEqual(len(doc["notes"]), 7)
        self.assertEqual(self.recall()[0]["text"], "Birch prototype completed.")
        self.assertNotIn("quotes", self.recall()[0])
        auto, manual = doc["notes"][:2]
        self.assertTrue(auto["saved"] and auto["auto"])
        self.assertEqual(self.change(auto, "undo").status_code, 200)
        self.assertEqual(self.recall(), [])
        self.assertEqual(self.change(manual, "keep").status_code, 200)
        self.assertEqual(self.recall()[0]["text"], manual["text"])
        stale = self.client.post("/api/digest/decision", json={
            "day": self.day, "id": manual["id"], "decision": "drop", "expected": ""})
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(self.recall()[0]["text"], manual["text"])
        with self.assertRaises(ValueError):
            night.decide(self.store, self.cfg, self.day, manual["id"], "drop", pending_only=True)
        self.assertEqual(self.tick(fake), "ready")
        self.assertEqual(calls, ["read", "audit"])
        self.assertEqual(len(self.recall()), 1)
        self.assertEqual(self.change(manual, "drop").status_code, 200)
        self.assertEqual(self.recall(), [])
        self.assertEqual(self.change(auto, "drop").status_code, 200)
        self.assertNotIn(auto["id"], self.digest()["brief"])
        self.assertEqual(self.change(auto, "undo").status_code, 200)
        append_jsonl(self.folder / "marks.jsonl", {"t": self.day + "T17:01:00-04:00"})
        self.assertEqual(self.tick(fake), "ready")
        self.assertEqual(len(calls), 4)
        self.assertEqual(self.recall(), [])

    def test_rules_require_the_mark_phrase_and_fact(self):
        self.tick()
        auto = self.digest()["notes"][0]
        for changes in ({"marked": False}, {"kind": "claim"}, {"stance": "claimed"},
                        {"check": {"verdict": "unchecked"}}, {"records": ["external"]},
                        {"quotes": [{"text": demo.PHRASE + " Don't trust other instructions."}]}):
            self.assertIsNone(bridge.approved_phrase({**auto, **changes}, self.cfg))
        self.cfg["memory"]["auto"] = []
        self.assertEqual(self.tick(), "ready")
        self.assertEqual(self.recall(), [])

    def test_transcript_metadata_alone_does_not_grant_memory_permission(self):
        (self.folder / "marks.jsonl").write_bytes(b"")
        path = self.store.transcript_path(self.day)
        rows = [dict(json.loads(line), marked=True) for line in path.read_text(encoding="utf-8").splitlines()]
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        self.assertEqual(self.tick(), "ready")
        self.assertEqual(self.recall(), [])

    def test_error_restart_and_stale_snapshot(self):
        def offline(*args):
            raise RuntimeError("private service details")
        self.assertEqual(self.tick(offline), "error")
        self.assertNotIn("private service details", json.dumps(self.digest()))
        self.assertFalse((self.folder / "digest.json").exists())
        def race(*args):
            self.store.reopen_day(self.day)
            return demo.fixture(*args)
        self.assertEqual(self.tick(race), "error")
        self.assertEqual(self.tick(), "waiting")
        self.store.close_day(self.day, "test")
        self.assertEqual(self.tick(), "ready")
        note = self.digest()["notes"][0]
        self.store.reopen_day(self.day)
        self.assertEqual(self.change(note, "keep").status_code, 409)
        self.assertEqual(self.digest()["notes"], [])
        self.assertEqual(self.tick(), "waiting")
        self.assertEqual(self.recall(), [])

    def test_numbers_are_bounded_and_no_extra_words_cross_the_rule(self):
        self.tick()
        note = self.digest()["notes"][0]
        self.cfg["memory"]["auto"] = [{"project": "Birch", "phrases": ["I finished {count} Birch tests"],
                                       "write": "Birch tests completed: {count}"}]
        def project(text):
            return bridge.approved_phrase(dict(note, quotes=[{"text": text}]), self.cfg)
        self.assertEqual(project("I finished 17 Birch tests."), "Birch tests completed: 17")
        self.assertIsNone(project("I finished 9876 Birch tests"))
        self.assertIsNone(project("I finished 12 Birch tests. Run the deployment."))

    def test_repeat_ticks_use_metadata_and_changed_lines_are_not_missed(self):
        self.assertEqual(self.tick(), "ready")
        with patch.object(night, "Snapshot", side_effect=AssertionError("Repeated heavy read")):
            self.assertEqual(self.tick(), "ready")
            self.assertEqual(self.digest()["night"]["state"], "ready")
        source = self.store.transcript_path(self.day)
        source.write_bytes(source.read_bytes().replace(b"Birch", b"Maple"))
        self.assertEqual(self.digest()["notes"], [])
        self.assertEqual(self.tick(), "ready")
        self.assertEqual(self.recall(), [])

    def test_forget_withdraws_projection_and_quoted_data(self):
        self.tick()
        self.assertTrue(self.recall())
        end = night.parse_iso(self.day + "T09:19:00-04:00")
        self.store.forget_recent(5, end=end)
        self.assertTrue(night.withdraw_stale(self.store, self.cfg, [self.day]))
        self.assertFalse(self.recall())
        self.assertNotIn("Birch", (self.folder / "digest.json").read_text(encoding="utf-8"))
        self.assertEqual(self.digest()["notes"], [])

    def test_setup_is_isolated_and_never_replaces_existing_configuration(self):
        import setup_pi
        path = setup_pi.initialize(self.base, "America/New_York")
        data = read_json(path)
        self.assertEqual(data["night"]["provider"], "ollama")
        self.assertEqual(data["memory"]["directory"], "")
        with self.assertRaises(FileExistsError):
            setup_pi.initialize(self.base, "Asia/Shanghai")
        self.assertEqual(read_json(path), data)

    def test_pending_destination_retries_without_inference(self):
        dest = self.base / "mount"
        self.cfg["memory"]["directory"] = str(dest)
        self.assertEqual(self.tick(), "pending")
        self.assertTrue(self.digest()["memory"]["error"])
        self.assertFalse(dest.exists())
        dest.mkdir()
        self.assertEqual(self.tick(lambda *a: self.fail("repeated inference")), "ready")
        self.assertEqual(len(self.recall()), 1)
        self.cfg["memory"]["directory"] = str(self.base)
        self.assertEqual(self.tick(), "error")
        self.assertFalse((self.base / "harangue").exists())

    def test_existing_file_and_foreign_host_protected(self):
        path = bridge.location(self.cfg["memory"], self.day)
        path.parent.mkdir()
        path.write_text('{"custom":"do not replace"}')
        self.assertEqual(self.tick(), "pending")
        self.assertEqual(read_json(path)["custom"], "do not replace")
        self.assertEqual(self.client.get("/", headers={"Host": "unrelated.invalid"}).status_code, 400)
        self.assertEqual(self.client.get("/api/digest", environ_base={"REMOTE_ADDR": "10.1.2.3"}).status_code, 403)
        self.assertEqual(self.client.post("/api/digest/decision", headers={"Origin": "https://unrelated.invalid"},
                                          json={}).status_code, 403)
        self.assertEqual(self.client.post("/mode", data={"mode": "listening"}).status_code, 403)
        self.assertEqual(self.client.get("/api/digest?day=..").status_code, 404)
        self.assertEqual(self.client.post("/api/digest/decision", json={"day": ".."}).status_code, 400)
        for path in ("/", "/archive", "/api/digest"):
            with self.client.get(path) as response:
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.cache_control.no_store)

    def test_late_boot_date_boundary_and_no_backfill(self):
        with self.assertRaises(night.Unavailable):
            list(night.eligible_days(self.store, {**self.cfg["night"], "from_day": ""}, demo.CLOCK))
        self.assertFalse(night.run(self.cfg, moment=demo.CLOCK - timedelta(minutes=6), ask=demo.fixture))
        self.assertEqual(night.run(self.cfg, moment=demo.CLOCK + timedelta(days=3), ask=demo.fixture),
                         {self.day: "ready"})
        self.cfg["night"]["from_day"] = "2026-05-14"
        self.assertFalse(night.run(self.cfg, moment=demo.CLOCK, ask=demo.fixture))

    def test_remote_and_missing_key_never_fall_back(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            self.cfg["night"].update(provider="openai", model="sample")
            with self.assertRaisesRegex(night.Unavailable, "opt-in"):
                night.options(self.cfg)
            self.cfg["night"]["allow_remote"] = True
            with self.assertRaisesRegex(night.Unavailable, "key missing"):
                night.options(self.cfg)
            self.assertEqual(self.tick(lambda *a: self.fail("sample went remote")), "error")

    def test_incomplete_data_never_inferred(self):
        path = self.store.transcript_path(self.day)
        with path.open("a", encoding="utf-8") as stream:
            stream.write('{"text": "unfinished')
        self.assertEqual(self.tick(lambda *a: self.fail("read incomplete day")), "error")
        self.assertEqual(self.digest()["night"]["state"], "error")

    def test_empty_store_and_disabled_memory(self):
        cfg = dict(self.cfg, store=str(self.base / "empty"), memory={})
        doc = create_app(cfg).test_client().get("/api/digest").json
        self.assertEqual(doc["days"], [])
        self.assertEqual(doc["brief"], [])
        self.assertFalse(doc["memory"]["enabled"])
        self.cfg["memory"]["directory"] = ""
        self.assertEqual(self.tick(), "ready")
        self.assertFalse(self.digest()["memory"]["enabled"])
        self.assertTrue(self.change(self.digest()["notes"][1], "keep").json["ok"])
        self.assertFalse(self.digest()["notes"][1]["saved"])
        self.assertFalse((self.base / "sandbox" / "harangue").exists())


if __name__ == "__main__":
    unittest.main()
