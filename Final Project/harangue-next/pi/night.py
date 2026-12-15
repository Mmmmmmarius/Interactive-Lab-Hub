"""Process sealed days on the Pi. No microphone, account lookup or scheduler changes."""
import argparse
import json
import os
import sys
from datetime import time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from common import Store, day_key, iso, load_config, now, parse_iso, read_json, write_json
from bridge import approved_phrase, destination, fingerprint, reconcile, valid_day

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pc"))
import nightly


class Unavailable(RuntimeError):
    pass


def options(config):
    settings = config["night"]
    provider = settings["provider"]
    if provider not in ("ollama", "openai", "codex"):
        raise Unavailable("Choose a supported provider.")
    if provider != "ollama" and settings.get("allow_remote") is not True:
        raise Unavailable("Remote text processing requires opt-in.")
    if provider == "openai" and not os.getenv("OPENAI_API_KEY", "").strip():
        raise Unavailable("OpenAI key missing. Nothing was sent.")
    if not settings.get("model"):
        raise Unavailable("A model name is required.")
    keys = ("provider", "model", "timezone", "ollama_url", "num_ctx", "calendar", "workspace_sources")
    return dict(nightly.DEFAULTS, **{k: settings[k] for k in keys if k in settings},
                day_rollover_hour=config["day_rollover_hour"], research=False)


def source_stats(folder):
    values = []
    for name in ("closed.json", "transcript.jsonl", "marks.jsonl", "synthetic.json"):
        try:
            info = (folder / name).stat()
            values.append([info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino])
        except FileNotFoundError:
            values.append(None)
    return values


class Snapshot:
    """Only the two files for one day can be requested. Nothing is copied to a second store."""
    def __init__(self, store, day):
        folder = store.day_dir(day)
        self.stats = source_stats(folder)
        self.day = day
        self.data = {}
        self.closed = read_json(folder / "closed.json")
        for name in ("transcript.jsonl", "marks.jsonl"):
            path = folder / name
            self.data[name] = path.read_text(encoding="utf-8") if path.exists() else ""
        self.key = fingerprint(self.data)
        self.synthetic = (folder / "synthetic.json").exists()
        if self.stats != source_stats(folder):
            raise Unavailable("Input changed while reading the day.")

    def read(self, day, name):
        if day != self.day:
            raise ValueError("Wrong day")
        return self.data[name]

    def button_marked(self, note):
        if not (note.get("marked") and note.get("t0") and note.get("t1")):
            return False
        start, end = parse_iso(note["t0"]), parse_iso(note["t1"])
        for line in filter(str.strip, self.data["marks.jsonl"].splitlines()):
            mark = parse_iso(json.loads(line)["t"])
            if mark - nightly.MARKED[0] <= end and start <= mark + nightly.MARKED[1]:
                return True
        return False

    def summary(self, config):
        zone = ZoneInfo(config["night"]["timezone"])
        count, seconds = 0, 0
        for name, raw in self.data.items():
            for line in filter(str.strip, raw.splitlines()):
                row = json.loads(line)
                if name == "marks.jsonl":
                    start = end = parse_iso(row["t"])
                else:
                    start, end = parse_iso(row["t0"]), parse_iso(row["t1"])
                    if not isinstance(row["text"], str):
                        raise ValueError("Invalid line")
                    seconds += (end - start).total_seconds()
                    count += 1
                if (start.utcoffset() is None or end.utcoffset() is None or end < start
                        or day_key(start.astimezone(zone), config["day_rollover_hour"]) != self.day
                        or start.astimezone(zone).utcoffset() != start.utcoffset()):
                    raise ValueError("Invalid date, time zone or clock")
        if count != self.closed["segments"]:
            raise ValueError("Incomplete snapshot")
        return {"day": self.day, "segments": count, "speech_seconds": round(seconds, 1),
                "synthetic": self.synthetic}


def assemble(config, snap, result, previous):
    notes, seen = [], set()
    same_target = previous.get("target") == destination(config)
    previous_choices = previous.get("decisions", {}) if same_target else {}
    choices = {}
    for raw in result["candidates"]:
        note = dict(raw)
        quotes = note["quotes"]
        if not quotes:
            continue
        key = fingerprint([snap.day, note["kind"], quotes])
        ident = fingerprint([key, note["text"], note.get("due"), note["check"]["verdict"]])[:24]
        if ident in seen:
            continue
        seen.add(ident)
        note.update(id=ident, evidence=key)
        if ident in previous_choices:
            choices[ident] = previous_choices[ident]
        phrase = approved_phrase(note, config) if snap.button_marked(note) else None
        # A rephrased item needs review. A rejected quote stays ineligible even if wording changes.
        if phrase and key not in previous.get("suppressed", []) and (not previous or same_target):
            note["approved"] = phrase
        notes.append(note)
    return {"version": 1, "day": snap.day, "input": snap.key, "stats": snap.stats, "model": result["model"],
            "generated_at": result["generated_at"], "synthetic": snap.synthetic,
            "target": destination(config), "candidates": notes, "decisions": choices,
            "suppressed": previous.get("suppressed", [])}


def decision_lock(store, day):
    return Store(store.root / ".review" / day).write_lock()


def current_digest(store, day):
    folder = store.day_dir(day)
    path = folder / "digest.json"
    old = read_json(path)
    if path.exists() and not isinstance(old, dict):
        raise Unavailable("Check the daily review file before retrying.")
    return old or {}


def still_current(store, day, digest):
    if not digest:
        return False
    if digest.get("input") and digest.get("stats") == source_stats(store.day_dir(day)):
        return True
    snap = Snapshot(store, day)
    return bool(snap.closed and snap.key == digest.get("input"))


def decide(store, config, day, ident, choice, *, pending_only=False, expected=None):
    if not valid_day(day) or choice not in ("keep", "drop", "undo") or not isinstance(ident, str):
        raise ValueError("Invalid review")
    with decision_lock(store, day):
        digest = current_digest(store, day)
        if not still_current(store, day, digest):
            raise ValueError("Review is stale")
        note = next((n for n in digest["candidates"] if n["id"] == ident), None)
        if not note or destination(config) != digest.get("target"):
            raise ValueError("Unknown item or destination changed")
        if expected is not None:
            previous = digest["decisions"].get(ident, "")
            if ("" if previous == "undo" else previous) != expected:
                raise ValueError("Reviewed by another client")
        if pending_only and (digest["decisions"].get(ident) in ("keep", "drop") or
                             ident in reconcile(config, digest)[1]):
            raise ValueError("Already reviewed")
        digest["decisions"][ident] = choice
        if choice != "keep" and note.get("approved"):
            for other in digest["candidates"]:
                if other.get("approved") == note["approved"] and other["id"] not in digest["decisions"]:
                    digest["decisions"][other["id"]] = "undo"
                    digest["suppressed"].append(other["evidence"])
        if note["evidence"] not in digest["suppressed"]:
            digest["suppressed"].append(note["evidence"])
        write_json(store.day_dir(day) / "digest.json", digest)
        return reconcile(config, digest, write=True)[0]


def sync(config, digest):
    return "pending" if reconcile(config, digest, write=True)[0]["error"] else "ready"


def withdraw_stale(store, config, days):
    """After a local forget, hide quoted material and withdraw the old projection immediately."""
    ok = True
    for day in days:
        if not valid_day(day) or not (store.day_dir(day) / "digest.json").is_file():
            continue
        with decision_lock(store, day):
            old = current_digest(store, day)
            if old and not still_current(store, day, old):
                # Keep hashes and review decisions for deduplication, not the removed text.
                old.update(input="", candidates=[])
                write_json(store.day_dir(day) / "digest.json", old)
                if reconcile(config, old, write=True, withdraw=True)[0]["error"]:
                    ok = False
    return ok


def process(store, config, day, moment, ask=None):
    """Don't hold the microphone state lock during inference or during filesystem sync."""
    if not valid_day(day):
        raise ValueError("Expected an ISO day")
    folder = store.day_dir(day)
    state_path = folder / "night.json"
    with decision_lock(store, day):
        old = current_digest(store, day)
        if old and old["target"] != destination(config):
            raise Unavailable("Memory destination changed. Check the original binding.")
        # The common path on a Pi reads small summaries only, not months of transcripts.
        if old and old.get("input") and old.get("stats") == source_stats(folder):
            return sync(config, old)
        if not old and not (folder / "closed.json").is_file():
            return "waiting"
        snap = Snapshot(store, day)
        if old and snap.closed and old["input"] == snap.key:
            old["stats"] = snap.stats
            write_json(folder / "digest.json", old)
            return sync(config, old)
        if old:
            if reconcile(config, old, write=True, withdraw=True)[0]["error"]:
                return "pending"
    if not snap.closed or (snap.synthetic and not config.get("demo")):
        return "waiting"
    if snap.synthetic and (config["night"]["provider"] != "ollama" or
                           config.get("memory", {}).get("harness") != "sandbox"):
        raise Unavailable("Sample data requires an isolated sandbox.")
    write_json(state_path, {"state": "running", "at": iso(moment)})
    try:
        summary = snap.summary(config)
        result, _, _ = nightly.process_day_whole(options(config), snap, summary, ask=ask, stamp=iso(moment))
        digest = assemble(config, snap, result, old)
        with decision_lock(store, day):
            with store.write_lock():
                if snap.stats != source_stats(folder):
                    raise Unavailable("Source changed. Waiting for the next sealed snapshot.")
                write_json(folder / "digest.json", digest)
            state = sync(config, digest)
        write_json(state_path, {"state": "ready", "at": iso(moment)})
        return state
    except Exception as exc:
        # No upstream exceptions, model output, keys or file content in service logs.
        detail = (str(exc) if isinstance(exc, Unavailable) else
                  "Check provider, input timestamps and model limits. Retry on the next run.")
        write_json(state_path, {"state": "error", "at": iso(moment), "detail": detail,
                                "type": type(exc).__name__})
        return "error"


def eligible_days(store, settings, moment):
    """Explicit first day prevents silent historical uploads after setup or a provider change."""
    start = settings.get("from_day")
    if not valid_day(start):
        raise Unavailable("Set night.from_day before enabling the timer.")
    local = moment.astimezone(ZoneInfo(settings["timezone"]))
    at = time.fromisoformat(settings["at"])
    if at.tzinfo or len(settings["at"]) != 5:
        raise ValueError("Use HH:MM")
    last = local.date() - timedelta(days=1 if local.time() >= at else 2)
    for day in store.list_days():
        if valid_day(day) and start <= day <= last.isoformat():
            yield day


def run(config, day=None, moment=None, ask=None):
    if day is not None and not valid_day(day):
        raise ValueError("Invalid day")
    store = Store(config["store"], config["day_rollover_hour"])
    store.prepare()
    moment = moment or now()
    states = {}
    with Store(store.root / ".night").write_lock():
        days = [day] if day else eligible_days(store, config["night"], moment)
        for key in days:
            try:
                states[key] = process(store, config, key, moment, ask)
            except (ValueError, OSError, KeyError, Unavailable):
                states[key] = "error"
    return states


def brief(notes, moment):
    """Select important, distinct, evidence-backed highlights without a third model call."""
    priorities = {"reminder": 0, "deliverable": 1, "todo": 2, "fact": 3}
    choices = {}
    for item in notes:
        kind = item["kind"]
        if (item.get("decision") == "drop" or item["check"]["verdict"] != "supported"
                or kind not in priorities or item["stance"] != "observed"):
            continue
        if item.get("due") and parse_iso(item["due"]) < moment:
            continue
        rank = (-int(item["marked"]), priorities[kind], item.get("due") or "", item["time"])
        key = item["text"].casefold().strip(" .。")
        if key not in choices or rank < choices[key][0]:
            choices[key] = (rank, item["id"])
    return [ident for _, ident in sorted(choices.values())[:3]]


def view(store, config, selected=None, moment=None):
    days = [d for d in reversed(store.list_days()) if valid_day(d)]
    if selected is not None and selected not in days:
        raise ValueError("Unknown day")
    day = selected or next((d for d in days if (store.day_dir(d) / "night.json").exists()
                            or (store.day_dir(d) / "digest.json").exists()), days[0] if days else store.today())
    folder = store.day_dir(day)
    digest = current_digest(store, day)
    fresh = still_current(store, day, digest)
    status = read_json(folder / "night.json", {})
    night = {"state": "waiting", "detail": "Waiting for a closed day.",
             "model": (config.get("night") or {}).get("model", ""), "generated_at": ""}
    memory = {"enabled": bool(destination(config)), "target": (config.get("memory") or {}).get("harness", ""),
              "count": 0, "error": False}
    notes = []
    if fresh:
        night.update(state="ready", detail="Review ready.", model=digest["model"],
                     generated_at=digest["generated_at"])
        memory, active = reconcile(config, digest)
        for note in digest["candidates"]:
            choice = digest["decisions"].get(note["id"])
            notes.append({k: v for k, v in note.items() if k not in ("approved", "evidence")})
            notes[-1].update(decision="" if choice in (None, "undo") else choice,
                             saved=note["id"] in active, auto=choice is None and note["id"] in active)
    elif status.get("state") == "error":
        night.update(state="error", detail=status["detail"])
    elif status.get("state") == "running":
        if (moment or now()) - parse_iso(status["at"]) < timedelta(hours=2):
            night.update(state="running", detail="Checking the transcript.")
        else:
            night.update(state="error", detail="Interrupted. Waiting for retry.")
    elif (folder / "closed.json").exists():
        night["detail"] = "Closed. Waiting for the night run."
    return {"day": day, "days": days, "night": night, "memory": memory, "notes": notes,
            "checks_previous_decision": True,
            "brief": brief(notes, moment or now()), "demo": bool(config.get("demo"))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--day", help="one explicitly selected sealed day, ignoring the timer window")
    args = parser.parse_args()
    try:
        states = run(load_config(args.config), day=args.day)
    except (KeyError, OSError, ValueError, Unavailable) as error:
        print(str(error) if isinstance(error, Unavailable) else "Invalid configuration or inaccessible store.")
        return 2
    print(json.dumps(states))
    return int(any(state in ("error", "pending") for state in states.values()))


if __name__ == "__main__":
    sys.exit(main())
