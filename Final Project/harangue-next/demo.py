"""Run an isolated, bilingual sample. No device, credentials, workspace or microphone access."""
import argparse
import json
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "pi"))
from common import Store, append_jsonl, iso, load_config, write_json
from night import run, view
from bridge import recall

DAY = "2026-05-13"
CLOCK = datetime.fromisoformat("2026-05-14T00:35:00-04:00")
PHRASE = "I finished the Birch prototype."
SPEECH = [
    ("08:12", "Good morning. Can you hear me?", None),
    ("09:18", PHRASE, ("memory", "observed", "The Birch prototype is complete.")),
    ("10:42", "今天实测，断网时屏幕还能显示录音状态。", ("memory", "observed", "断网时，屏幕仍能显示录音状态。")),
    ("10:48", "Don't remind me to order a new cable.", None),
    ("12:05", "I need to compare both microphones before the field test.",
     ("todo", "observed", "Compare both microphones before the field test.")),
    ("14:32", "也许可以让屏幕在夜里自动降低亮度。", ("memory", "idea", "考虑在夜间自动调低屏幕亮度。")),
    ("15:20", "I need to bring the annotated sketches to the design review.",
     ("todo", "observed", "Bring the annotated sketches to the design review.")),
    ("15:49", "I heard the workshop moved to Friday.", ("memory", "claimed", "The workshop may have moved to Friday.")),
    ("18:10", "下一步需要确认外壳会不会挡住麦克风。", ("todo", "observed", "确认外壳是否遮挡麦克风。")),
]


def fixture(engine, step, document, schema):
    if step == "read":
        answer = {"candidates": [
            {"kind": row[0], "stance": row[1], "text": row[2], "refs": [f"L{i:03}"],
             "project": "", "when": "", "lookup": ""}
            for i, (_, _, row) in enumerate(SPEECH, 1) if row]}
    else:
        answer = {"checks": [{"id": n["id"], "verdict": "supported", "note": ""}
                             for n in json.loads(document)["candidates"]]}
    return answer, json.dumps(answer, ensure_ascii=False)


def prepare(base, model=None):
    base = Path(base).resolve()
    base.mkdir(parents=True, exist_ok=True)
    folder = base / "sandbox"
    folder.mkdir(exist_ok=True)
    cfg = load_config(ROOT / "pi" / "config.example.json")
    cfg.update(store=str(base / "store"), demo=True)
    cfg["memory"] = {"directory": str(folder), "harness": "sandbox",
                     "auto": [{"project": "Birch", "phrases": [PHRASE], "write": "Birch prototype completed."}]}
    cfg["night"].update(from_day=DAY, model=model or "sample-fixture")
    store = Store(cfg["store"])
    store.prepare()
    if not store.transcript_path(DAY).exists():
        write_json(store.day_dir(DAY) / "synthetic.json", {"sample": True})
        for clock, speech, _ in SPEECH:
            start = datetime.fromisoformat(f"{DAY}T{clock}:00-04:00")
            append_jsonl(store.transcript_path(DAY), {
                "t0": iso(start), "t1": iso(start + timedelta(seconds=5)), "text": speech, "dur": 5})
            if speech == PHRASE:
                store.add_mark(start + timedelta(seconds=6))
        store.close_day(DAY, "synthetic")
    return cfg, store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=7816)
    parser.add_argument("--local-model", help="Use this installed loopback Ollama model on sample text")
    parser.add_argument("--check", action="store_true", help="Run without opening an HTTP listener")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="harangue-sample-") as tmp:
        cfg, store = prepare(tmp, args.local_model)
        states = run(cfg, moment=CLOCK, ask=None if args.local_model else fixture)
        digest = view(store, cfg, DAY, CLOCK)
        print(json.dumps({"status": states, "mode": args.local_model or "fixture",
                          "kinds": [n["kind"] for n in digest["notes"]],
                          "brief": [n["text"] for n in digest["notes"] if n["id"] in digest["brief"]],
                          "saved": list(recall(cfg["memory"]))}, ensure_ascii=False), flush=True)
        if states.get(DAY) != "ready":
            raise SystemExit("Sample failed. Check the model and timezone dependencies.")
        if args.check:
            return
        from web import create_app
        from waitress import serve
        print(f"Sample dashboard at http://127.0.0.1:{args.port}/", flush=True)
        serve(create_app(cfg), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
