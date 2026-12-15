"""Shared helpers for Harangue. Standard library only, so every process can import it.

Three processes run on the Pi and talk through small JSON files in the store:

    listener.py  microphone -> voice activity detection -> speech to text -> transcript
    screen.py    Mini PiTFT status and the two buttons
    web.py       status page and the morning review page

state.json is the single source of truth for the mode. status.json is the
heartbeat of the listener. Nothing in the store is audio.
"""
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

MODES = ("listening", "muted", "sleeping")

DEFAULTS = {
    "store": str(Path.home() / "harangue-next" / "store"),
    "asr_engine": "sensevoice",   # "sensevoice", or "whisper" as the fallback
    "sensevoice_dir": "/home/pi/harangue/models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17",
    "asr_language": "auto",       # auto, zh, en, ja, ko, yue
    "asr_languages": [],          # with auto: the languages spoken, e.g. ["zh", "en"]; others are re-read
    "whisper_model": "base.en",
    "language": "en",
    "cpu_threads": 3,
    "vad_model": "/home/pi/harangue/models/silero_vad.onnx",
    "input_device": "USB PnP",
    "min_silence": 0.5,
    "min_speech": 0.3,
    "max_speech": 28.0,
    "max_backlog_seconds": 600,
    "day_rollover_hour": 4,
    "sleep_after": "23:00",
    "wake_at": "07:00",
    "quiet_minutes": 20,
    "home_ssids": [],
    "require_home_for_auto_sleep": True,
    "web_port": 8090,
    "allowed_networks": ["127.0.0.0/8"],
    "display_address": "localhost:8090",
}


def load_config(path=None):
    config = dict(DEFAULTS)
    if path:
        config.update(json.loads(Path(path).read_text(encoding="utf-8-sig")))
    return config


def now():
    """Local time with its UTC offset, so every stored timestamp is unambiguous."""
    return datetime.now().astimezone()


def iso(moment):
    return moment.isoformat(timespec="seconds")


def parse_iso(text):
    return datetime.fromisoformat(text)


def is_stale(status):
    """A missing, invalid or old listener heartbeat cannot confirm capture."""
    try:
        age = (now() - parse_iso(status["updated_at"])).total_seconds()
    except (KeyError, TypeError, ValueError, OverflowError):
        return True
    return not -1 <= age <= 6


def microphone_state(status, stale):
    if stale:
        return "unknown"
    return {"open": "on", "closed": "off"}.get((status or {}).get("mic"), "unknown")


def parse_hhmm(text):
    hour, minute = text.split(":")
    return int(hour), int(minute)


def clean_tag(value):
    """'<|en|>' -> 'en'. SenseVoice reports language, emotion and sound event as tags."""
    return str(value or "").replace("<|", "").replace("|>", "").strip()


def has_words(text):
    """False for empty output and for output that is only punctuation."""
    return any(ch.isalnum() for ch in str(text or ""))


def speech_record(start, end, duration, result, level_db, model, took):
    """One transcript line. A field the recogniser did not produce is left out, not faked."""
    record = {"t0": iso(start), "t1": iso(end), "dur": round(duration, 2), "text": result["text"]}
    for key in ("conf", "lang", "emotion", "event"):
        if result.get(key) not in (None, ""):
            record[key] = result[key]
    record.update({"level_db": level_db, "model": model, "took": round(took, 2)})
    return record


def day_key(moment, rollover_hour=4):
    """The day a moment belongs to. Before the rollover hour it is still yesterday."""
    return (moment - timedelta(hours=rollover_hour)).strftime("%Y-%m-%d")


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def write_json(path, data):
    """Write through a temporary file so a reader never sees half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(temp, path)
    except BaseException:
        if os.path.exists(temp):
            os.unlink(temp)
        raise


def append_jsonl(path, record):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_jsonl(path):
    records = []
    try:
        with Path(path).open(encoding="utf-8") as stream:
            for line in stream:
                line = line.strip()
                if not line:
                    continue
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except FileNotFoundError:
        pass
    return records


def next_wake(after, wake_at="07:00"):
    """The first wake time strictly after the given moment."""
    hour, minute = parse_hhmm(wake_at)
    candidate = after.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= after:
        candidate += timedelta(days=1)
    return candidate


def in_night_window(moment, sleep_after="23:00", wake_at="07:00"):
    """True between the sleep time and the wake time, across midnight."""
    minutes = moment.hour * 60 + moment.minute
    start_hour, start_minute = parse_hhmm(sleep_after)
    end_hour, end_minute = parse_hhmm(wake_at)
    start = start_hour * 60 + start_minute
    end = end_hour * 60 + end_minute
    if start > end:
        return minutes >= start or minutes < end
    return start <= minutes < end


def should_auto_sleep(moment, last_speech_at, config, at_home, listening_since=None):
    """Night condition: it is night, it has been quiet for a while, and we are home.

    The quiet period counts from the last speech or from the moment listening
    was switched on, whichever is later. Someone who presses Listen at midnight
    gets the full quiet period before the device goes back to sleep.
    """
    if not in_night_window(moment, config["sleep_after"], config["wake_at"]):
        return False
    if config.get("require_home_for_auto_sleep") and not at_home:
        return False
    starts = [t for t in (last_speech_at, listening_since) if t is not None]
    if not starts:
        return True
    return moment - max(starts) >= timedelta(minutes=config["quiet_minutes"])


class Store:
    """All files Harangue keeps. Text and numbers only."""

    def __init__(self, root, rollover_hour=DEFAULTS["day_rollover_hour"]):
        self.root = Path(root)
        self.days = self.root / "days"
        self.state_path = self.root / "state.json"
        self.status_path = self.root / "status.json"
        self.forget_path = self.root / "forget-windows.json"
        self.rollover_hour = rollover_hour

    def prepare(self):
        self.days.mkdir(parents=True, exist_ok=True)
        if (read_json(self.forget_path) or {}).get("pending"):
            with self.write_lock():
                self._finish_forget(read_json(self.forget_path))

    @contextmanager
    def write_lock(self):
        """Serialize short read-modify-write transactions from the three processes."""
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / ".write.lock").open("a+b") as lock:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX)
            # Closing the handle releases the OS lock, even on process exit.
            yield

    # ---- mode ----
    def get_state(self):
        state = read_json(self.state_path)
        if not state or state.get("mode") not in MODES:
            # First boot: do not listen until the wearer asks for it.
            state = {"mode": "muted", "since": iso(now()), "by": "first-boot"}
        return state

    def set_mode(self, mode, by, wake_at=None, expected=None):
        if mode not in MODES:
            raise ValueError("unknown mode " + repr(mode))
        with self.write_lock():
            previous = self.get_state()
            if expected is not None and previous != expected:
                return previous
            epoch = previous.get("mute_epoch", 0)
            state = {"mode": mode, "since": iso(now()), "by": by,
                     "mute_epoch": epoch + int(mode == "muted")}
            if mode == "sleeping" and wake_at is not None:
                state["wake_at"] = iso(wake_at)
            write_json(self.state_path, state)
        return state

    # ---- days ----
    def today(self, moment=None):
        return day_key(moment or now(), self.rollover_hour)

    def day_dir(self, day):
        return self.days / day

    def transcript_path(self, day):
        return self.day_dir(day) / "transcript.jsonl"

    def was_forgotten(self, start, end):
        """Called under write_lock when committing a possibly delayed ASR result."""
        windows = (read_json(self.forget_path) or {}).get("windows", [])
        return self._overlaps_forget(start.timestamp(), end.timestamp(), windows)

    @staticmethod
    def _overlaps_forget(start, end, windows):
        # Both intervals are half-open. Legacy subsecond lines can have two
        # identical second-resolution timestamps; treat those as a point.
        for lo, hi in reversed(windows):
            if start >= hi:
                break
            if end > lo or start == end == lo:
                return True
        return False

    def forget_recent(self, minutes, end=None):
        if type(minutes) is not int or not 1 <= minutes <= 60:
            raise ValueError("minutes must be an integer between 1 and 60")
        end = end or now()
        hi = end.timestamp()
        lo = hi - minutes * 60
        start = datetime.fromtimestamp(lo, end.tzinfo)
        # Transcripts are filed by utterance start. Even a window starting
        # just after rollover can overlap a segment filed under the prior day.
        days = {self.today(start - timedelta(days=1)), self.today(start), self.today(end)}
        with self.write_lock():
            journal = read_json(self.forget_path) or {}
            windows = []
            for first, last in sorted([*journal.get("windows", []), [lo, hi]]):
                if windows and first <= windows[-1][1]:
                    windows[-1][1] = max(windows[-1][1], last)
                else:
                    windows.append([first, last])
            journal = {"windows": windows, "pending": sorted(days | set(journal.get("pending", [])))}
            # Commit the exclusion before touching a transcript. If an
            # operation stops midway, prepare() or the next request resumes.
            write_json(self.forget_path, journal)
            self._finish_forget(journal)

    def _finish_forget(self, journal):
        if not journal or not journal.get("pending"):
            return
        for day in journal["pending"]:
            path = self.transcript_path(day)
            if not path.is_file():
                continue
            kept = []
            removed = False
            for line in path.read_bytes().splitlines(keepends=True):
                try:
                    record = json.loads(line)
                    t0 = parse_iso(record["t0"]).timestamp()
                    t1 = parse_iso(record["t1"]).timestamp()
                    discard = self._overlaps_forget(t0, t1, journal["windows"])
                except (ValueError, TypeError, KeyError):
                    discard = False  # Preserve records whose time cannot be determined.
                if discard:
                    removed = True
                else:
                    kept.append(line)
            if removed:
                # All Pi transcript writers share write_lock. The fixed
                # staging file is reused on a retry after an interrupted write.
                tmp = path.with_suffix(".forget.tmp")
                tmp.write_bytes(b"".join(kept))
                os.replace(tmp, path)
            closed = read_json(self.day_dir(day) / "closed.json")
            processed = read_json(self.day_dir(day) / "processed.json") or {}
            if closed and (closed.get("segments") != processed.get("segments")
                           or (self.day_dir(day) / "digest.json").exists()):
                # An existing export remains a snapshot. A pending export
                # must see the new count so its receipt matches the day.
                records = read_jsonl(path)
                closed.update(segments=len(records), speech_seconds=round(sum(r.get("dur", 0) for r in records), 1))
                write_json(self.day_dir(day) / "closed.json", closed)
        write_json(self.forget_path, {"windows": journal["windows"]})

    def forget_revision(self):
        try:
            return self.forget_path.stat().st_mtime_ns
        except FileNotFoundError:
            return 0

    def list_days(self):
        if not self.days.is_dir():
            return []
        return sorted(p.name for p in self.days.iterdir() if p.is_dir())

    def day_summary(self, day):
        folder = self.day_dir(day)
        lines = read_jsonl(self.transcript_path(day))
        closed = read_json(folder / "closed.json")
        processed = read_json(folder / "processed.json")
        candidates = read_json(folder / "candidates.json") or {}
        decisions = read_json(folder / "decisions.json") or {}
        items = candidates.get("candidates", [])
        decided = decisions.get("items", {})
        pending = [c for c in items if c.get("id") not in decided]
        return {
            "day": day,
            "segments": len(lines),
            "speech_seconds": round(sum(r.get("dur", 0) for r in lines), 1),
            "marks": len(read_jsonl(folder / "marks.jsonl")),
            "closed": bool(closed),
            "closed_at": (closed or {}).get("closed_at"),
            "processed": bool(processed) and bool(closed)
                         and processed.get("segments") == closed.get("segments"),
            "candidates": len(items),
            "pending_review": len(pending),
            "synthetic": bool(read_json(folder / "synthetic.json")),
        }

    def close_day(self, day, reason, summary=None):
        if summary is None:
            summary = self.day_summary(day)
        closed = {"closed_at": iso(now()), "reason": reason,
                  "segments": summary["segments"],
                  "speech_seconds": summary["speech_seconds"]}
        write_json(self.day_dir(day) / "closed.json", closed)
        return closed

    def reopen_day(self, day):
        """New speech on a closed day: the night run must look at the whole day again."""
        path = self.day_dir(day) / "closed.json"
        if path.exists():
            path.unlink()
            return True
        return False

    def add_mark(self, moment=None):
        moment = moment or now()
        day = self.today(moment)
        with self.write_lock():
            append_jsonl(self.day_dir(day) / "marks.jsonl", {"t": iso(moment)})
        return day

    # ---- memory notes and the morning review ----
    def candidates(self, day):
        data = read_json(self.day_dir(day) / "candidates.json") or {}
        return data.get("candidates", [])

    def decisions(self, day):
        data = read_json(self.day_dir(day) / "decisions.json") or {}
        return data.get("items", {})

    def pending(self, day):
        decided = self.decisions(day)
        return [c for c in self.candidates(day) if c.get("id") not in decided]

    def decide(self, day, note_id, decision, via, text=None):
        """Record keep or drop for one note. The wearer can change it later."""
        if decision not in ("keep", "drop"):
            raise ValueError("decision must be keep or drop")
        path = self.day_dir(day) / "decisions.json"
        with self.write_lock():
            known = {c.get("id") for c in self.candidates(day)}
            if note_id not in known:
                raise KeyError(note_id)
            data = read_json(path) or {"items": {}}
            entry = {"decision": decision, "at": iso(now()), "via": via}
            if text is not None and text.strip():
                entry["text"] = text.strip()
            data["items"][note_id] = entry
            data["updated_at"] = iso(now())
            write_json(path, data)
        return entry

    def latest_review_day(self):
        """Prefer the newest real day. Demo notes remain available when it is empty."""
        days = sorted(self.list_days(), key=lambda day: (not day.startswith("test-"), day),
                      reverse=True)
        for day in days:
            if self.pending(day):
                return day
        return None
