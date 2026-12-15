"""Create a new isolated config or inspect readiness without opening any microphone or account."""
import argparse
import importlib.util
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from common import load_config
from bridge import location, valid_day
from night import options, Unavailable
from dryrun_model import local_endpoint

ROOT = Path(__file__).resolve().parents[1]


def initialize(root, zone, sensevoice=None, vad=None, model=None, *, memory=None,
               provider="ollama", allow_remote=False):
    config = json.loads((ROOT / "pi" / "config.example.json").read_text(encoding="utf-8"))
    start = datetime.now(ZoneInfo(zone)).date().isoformat()
    config["store"] = str(root / "store")
    config["sensevoice_dir"] = str(sensevoice or root / "models" / "sensevoice")
    config["vad_model"] = str(vad or root / "models" / "silero_vad.onnx")
    if provider != "ollama" and (allow_remote is not True or not model):
        raise ValueError("Remote processing requires a model and explicit opt-in.")
    config["night"].update(timezone=zone, from_day=start, model=model or config["night"]["model"],
                           provider=provider, allow_remote=allow_remote)
    if memory:
        location(memory, start)
        rules = memory.get("auto")
        if not isinstance(rules, list) or not all(
            isinstance(r, dict) and isinstance(r.get("project"), str) and r["project"].strip()
            and isinstance(r.get("write"), str) and 0 < len(r["write"].strip()) <= 300
            and isinstance(r.get("phrases"), list) and r["phrases"]
            and all(isinstance(p, str) and r["project"].casefold() in p.casefold() for p in r["phrases"])
            for r in rules
        ):
            raise ValueError("Invalid auto rules")
        config["memory"] = memory
    file = root / "config.json"
    with open(file, "x", encoding="utf-8", opener=lambda path, flags: os.open(path, flags, 0o600)) as out:
        json.dump(config, out, ensure_ascii=False, indent=2)
        out.write("\n")
    return file


def inspect(root, config):
    settings = config["night"]
    zone = ZoneInfo(settings["timezone"])
    local = datetime.now().astimezone()
    yield "Host clock matches recording zone now", local.utcoffset() == local.astimezone(zone).utcoffset()
    yield "First eligible day set", valid_day(settings.get("from_day"))
    yield "Private web defaults", (config.get("bind") == "127.0.0.1" and
                                    config["allowed_networks"] == ["127.0.0.0/8"])
    yield "Store separate from old installation", Path(config["store"]).resolve() == root / "store"
    yield "User unit installation path", root == Path.home() / "harangue-next"
    yield "Virtual environment", (root / ".venv" / "bin" / "python").is_file()
    for module in ("flask", "waitress", "numpy", "PIL", "sherpa_onnx", "sounddevice",
                   "board", "digitalio", "adafruit_rgb_display"):
        yield "Python package " + module, importlib.util.find_spec(module) is not None
    sv = Path(config["sensevoice_dir"])
    yield "SenseVoice model and tokens", bool(list(sv.glob("model*.onnx"))) and (sv / "tokens.txt").is_file()
    yield "Silero VAD model", Path(config["vad_model"]).is_file()
    yield "SPI device", any(Path("/dev").glob("spidev*"))
    try:
        selected = options(config)
        if selected["provider"] == "ollama":
            local_endpoint(selected["ollama_url"])
        if selected["provider"] == "codex" and not shutil.which("codex"):
            raise Unavailable()
        yield "Provider configuration (no connection attempted)", True
    except (Unavailable, RuntimeError, ValueError):
        yield "Provider configuration or credentials", False
    memory = config.get("memory", {})
    if memory.get("directory"):
        try:
            path = location(memory, settings["from_day"])
            yield "Dedicated memory folder", os.access(path.parent.parent, os.W_OK)
        except (ValueError, OSError):
            yield "Dedicated memory folder", False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--init", action="store_true", help="Create config.json, refusing to overwrite")
    parser.add_argument("--timezone", help="IANA zone for capture and scheduling")
    parser.add_argument("--sensevoice", type=Path)
    parser.add_argument("--vad", type=Path)
    parser.add_argument("--model")
    parser.add_argument("--provider", default="ollama", choices=["ollama", "openai", "codex"])
    parser.add_argument("--allow-remote", action="store_true", help="Permit remote text processing")
    parser.add_argument("--harness", choices=["codex", "claude-code", "generic"])
    parser.add_argument("--memory-directory", type=Path, help="Existing dedicated folder for reviewed notes")
    parser.add_argument("--rules", type=Path, help="Your trusted JSON array of auto-write rules")
    args = parser.parse_args()
    if args.init:
        if not args.timezone:
            parser.error("--init requires --timezone")
        memory = None
        if args.harness or args.memory_directory or args.rules:
            if not (args.harness and args.memory_directory):
                parser.error("Select both --harness and --memory-directory")
            rules = json.loads(args.rules.read_text(encoding="utf-8")) if args.rules else []
            memory = {"harness": args.harness, "directory": str(args.memory_directory.absolute()), "auto": rules}
        if args.provider != "ollama" and not (args.allow_remote and args.model):
            parser.error("Use --model and --allow-remote to opt into remote text processing")
        initialize(ROOT, args.timezone, args.sensevoice and args.sensevoice.resolve(),
                   args.vad and args.vad.resolve(), args.model, memory=memory,
                   provider=args.provider, allow_remote=args.allow_remote)
        print("Created config.json. No services enabled.")
    config_file = ROOT / "config.json"
    if not config_file.is_file():
        parser.error("Initialize config.json first")
    config = load_config(config_file)
    checks = list(inspect(ROOT, config))
    for name, ok in checks:
        print("[ok] " if ok else "[check] ", name)
    if not config.get("memory", {}).get("directory"):
        print("Memory export is disabled.")
    print("This check does not test model inference, audio, the display or services.")
    return int(any(not ok for _, ok in checks))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except FileExistsError:
        sys.exit("config.json already exists. Omit --init to inspect it.")
    except (ZoneInfoNotFoundError, ValueError, KeyError, OSError):
        sys.exit("Check configuration, timezone data and directory permissions.")
