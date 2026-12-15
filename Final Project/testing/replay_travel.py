"""Replay the fictional flight example locally. No audio or account is used."""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

APP = Path(__file__).resolve().parents[1] / "harangue-next"
sys.path.insert(0, str(APP / "pi"))
from bridge import recall
from common import Store, append_jsonl, iso, load_config, write_json
from night import decide, run, view


MORNING = datetime.fromisoformat("2026-05-13T09:00:00-04:00")
LUNCH = MORNING.replace(hour=12, minute=30)
PLAN = "I'm going to Boston in June. I need to look for flights."
CANCEL = "I've canceled my June trip to Boston. I don't need to look for flights anymore."


def trial(update, *, next_day=False):
    """Use a new store for each case and review the task only in the two-day case."""
    with TemporaryDirectory(prefix="harangue-flight-") as tmp:
        folder = Path(tmp)
        (folder / "sandbox").mkdir()
        cfg = load_config(APP / "pi" / "config.example.json")
        cfg.update(store=str(folder / "store"), demo=True)
        cfg["memory"] = {"harness": "sandbox", "directory": str(folder / "sandbox"), "auto": []}
        cfg["night"] = {
            "from_day": MORNING.date().isoformat(), "timezone": "America/New_York",
            "at": "00:30", "model": "qwen3.5:4b", "provider": "ollama",
            "ollama_url": "http://127.0.0.1:11434", "num_ctx": 16384, "allow_remote": False,
        }
        store = Store(cfg["store"])
        store.prepare()
        days = [[(MORNING, PLAN)]]
        if next_day:
            days.append([(LUNCH + timedelta(days=1), update)])
        else:
            days[0].append((LUNCH, update))
        report = {"update": update, "next_day": next_day, "suggestions": []}
        kept = []
        for index, lines in enumerate(days):
            day = lines[0][0].date().isoformat()
            write_json(store.day_dir(day) / "synthetic.json", {"sample": True})
            for time, text in lines:
                append_jsonl(store.transcript_path(day), {
                    "t0": iso(time), "t1": iso(time + timedelta(seconds=5)), "dur": 5, "text": text,
                })
            store.close_day(day, "synthetic")
            review = (lines[0][0] + timedelta(days=1)).replace(hour=0, minute=35)
            if run(cfg, moment=review).get(day) != "ready":
                raise SystemExit("Check that Ollama is running locally with qwen3.5:4b installed.")
            notes = view(store, cfg, day, review)["notes"]
            report["suggestions"].append([{"kind": n["kind"], "text": n["text"]} for n in notes])
            if next_day and index == 0:
                for note in notes:
                    if note["kind"] == "todo":
                        decide(store, cfg, day, note["id"], "keep")
                        kept.append((day, note["id"]))
        report["saved"] = [n["text"] for n in recall(cfg["memory"])]
        for day, ident in kept:
            decide(store, cfg, day, ident, "undo")
        report["after_undo"] = [n["text"] for n in recall(cfg["memory"])]
        return report


if __name__ == "__main__":
    for sentence in ("I might cancel my June trip to Boston.", CANCEL,
                     "My friend canceled her June trip to Boston. I'm still going."):
        print(json.dumps(trial(sentence), ensure_ascii=False, indent=2), flush=True)
    print(json.dumps(trial(CANCEL, next_day=True), ensure_ascii=False, indent=2))
