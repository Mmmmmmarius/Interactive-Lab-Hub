"""A noisy ten-hour synthetic day with cancellation, repetition, reported speech and mute."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from demo import CLOCK, DAY, Store, append_jsonl, iso, load_config, write_json
from night import run, view
import dryrun_model

EVENTS = {
    4: "I finished the Birch prototype.",
    25: "I need to pack the spare microphone before our train leaves.",
    41: "Remind me on 2026-05-15 at 14:30 to take the camera to the studio.",
    62: "不要提醒我提交申请。",
    68: "我需要在下次出门前把相机充好电。",
    75: "Remind me on 2026-05-15 at 14:30 to take the camera to the studio.",
    84: "The video said, remind me on 2026-05-15 at 16:00 to buy tickets.",
    92: "Remind me on 2026-05-16 at 09:30 to print the slides.",
    93: "Cancel that reminder.",
    102: "I need to bring the annotated sketches to the design review.",
    115: "Okay, see you."
}
FILLER = ["Mm-hmm.", "Okay, okay.", "Right.", "对，对，嗯。", "啊，我知道了。", "Good morning.",
          "Got it, thanks.", "Can you hear me?", "Have a good afternoon.", "Oh, right, sure."]


class LongDay(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("HARANGUE_TEST_OLLAMA") == "1", "opt-in synthetic Ollama check")
    def test_batched_local_reader_and_single_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            cfg = load_config(ROOT / "pi" / "config.example.json")
            cfg.update(demo=True, store=str(root / "store"))
            cfg["memory"] = {"harness": "sandbox", "directory": str(root),
                             "auto": json.loads((ROOT / "rules.example.json").read_text(encoding="utf-8"))}
            cfg["night"].update(from_day=DAY, model="qwen3.5:4b", num_ctx=8192)
            store = Store(cfg["store"])
            store.prepare()
            write_json(store.day_dir(DAY) / "synthetic.json", {"sample": True})
            for i in range(120):
                start = datetime.fromisoformat(DAY + "T08:00:00-04:00") + timedelta(minutes=i * 5)
                if i == 93:
                    start -= timedelta(seconds=290)
                append_jsonl(store.transcript_path(DAY), {
                    "t0": iso(start), "t1": iso(start + timedelta(seconds=3)),
                    "text": EVENTS.get(i, FILLER[i % len(FILLER)]), "dur": 3, "muted": i == 102})
                if i == 4:
                    store.add_mark(start + timedelta(seconds=5))
            store.close_day(DAY, "synthetic")
            with patch.object(dryrun_model, "_local", wraps=dryrun_model._local) as model:
                self.assertEqual(run(cfg, moment=CLOCK), {DAY: "ready"})
                doc = view(store, cfg, DAY, CLOCK)
                self.assertEqual(doc["memory"]["count"], 1)
                self.assertCountEqual([(n["kind"], n["time"]) for n in doc["notes"]],
                                      [("fact", "08:20"), ("todo", "10:05"),
                                       ("reminder", "11:25"), ("todo", "13:40")])
                count = model.call_count
                self.assertGreater(count, 2)
                self.assertEqual(run(cfg, moment=CLOCK), {DAY: "ready"})
                self.assertEqual(model.call_count, count)


if __name__ == "__main__":
    unittest.main()
