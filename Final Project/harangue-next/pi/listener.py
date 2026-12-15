#!/usr/bin/env python3
"""Harangue listener: microphone -> voice activity detection -> speech to text.

Audio exists only in memory. Each detected utterance is transcribed on the Pi
and written as one line of text with its time; the samples are then dropped.

The pattern comes from Lab 3 listen.py: Silero VAD (sherpa-onnx) cuts the
stream into utterances and a speech model transcribes each one. Lab 3 used
faster-whisper; since 2026-11-15 the default is SenseVoice Small. Added here:

  * a mode read from state.json (listening, muted, sleeping); the microphone
    stream is closed in every mode except listening
  * a worker thread, so a slow transcription never blocks audio capture
  * a day log, an end-of-day close, and a night condition that puts the device
    to sleep and wakes it in the morning

Run from the application folder:   python pi/listener.py --config config.json
Feed a test file:   python listener.py --config ... --source clip.wav \
                        --day test-2026-11-11 --start 2026-11-11T10:00:00-05:00
"""
import argparse
import math
import queue
import signal
import subprocess
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path

import numpy as np

from audio import TARGET_RATE, Decimator3, level_dbfs, resample_linear
from common import (Store, append_jsonl, clean_tag, has_words, iso, load_config, next_wake,
                    now, parse_iso, read_json, read_jsonl, should_auto_sleep, in_night_window,
                    speech_record, write_json)


def log(message):
    print(time.strftime("%H:%M:%S"), message, flush=True)


# --------------------------------------------------------------------------- models

def raise_level(samples, peak=0.7, most=40.0):
    """Scale a quiet utterance up. SenseVoice normalises features with fixed statistics, so
    speech far below the level it was trained on is misread. `most` (dB) keeps a nearly
    silent segment from being turned into loud noise."""
    top = float(np.max(np.abs(samples))) if len(samples) else 0.0
    if top <= 0.0 or top >= peak:
        return samples
    return samples * min(peak / top, 10 ** (most / 20))


def written_in(text, language):
    """True when the text is in the script of a language this device is set to keep."""
    kana_or_hangul = any("\u3040" <= c <= "\u30ff" or "\uac00" <= c <= "\ud7af" for c in text)
    han = any("\u4e00" <= c <= "\u9fff" for c in text)
    if kana_or_hangul:
        return False
    if language in ("zh", "yue"):
        return han
    if language == "en":
        return not han and any(c.isascii() and c.isalpha() for c in text)
    return True


class Recognizer:
    """Speech to text on the Pi, loaded on demand and released while the device sleeps.

    SenseVoice Small, through sherpa-onnx (the library the voice detector already
    uses), is the default engine: one pass per utterance, in Chinese, Cantonese,
    English, Japanese or Korean, and its cost grows with the length of the audio.
    faster-whisper stays as the fallback. It pads every utterance to 30 seconds, so
    on the Pi a two-second remark cost as much as a long one.
    """

    def __init__(self, config):
        self.threads = int(config["cpu_threads"])
        self.engine = config.get("asr_engine", "whisper")
        self.sense_dir = Path(config.get("sensevoice_dir") or ".")
        self.sense_language = config.get("asr_language") or "auto"
        # The languages the wearer speaks. Empty means any language the model reports.
        self.spoken = [str(tag) for tag in config.get("asr_languages") or []]
        self.forced = {}  # one recogniser per spoken language, for the second reading
        if self.engine == "sensevoice" and not self._sense_files():
            if config.get("require_sensevoice"):
                raise RuntimeError("Missing local SenseVoice model or tokens. Microphone has not started.")
            log(f"SenseVoice files not found in {self.sense_dir}; falling back to faster-whisper")
            self.engine = "whisper"
        self.whisper_name = config["whisper_model"]
        self.whisper_language = ("en" if self.whisper_name.endswith(".en")
                                 else config.get("language"))
        self.name = "sensevoice-small" if self.engine == "sensevoice" else self.whisper_name
        self.model = None

    def _sense_files(self):
        models = sorted(self.sense_dir.glob("model*.onnx"))
        tokens = self.sense_dir / "tokens.txt"
        return (models[0], tokens) if models and tokens.is_file() else None

    def load(self):
        if self.model is not None:
            return
        started = time.perf_counter()
        if self.engine == "sensevoice":
            import sherpa_onnx
            model, tokens = self._sense_files()
            def recogniser(language):
                return sherpa_onnx.OfflineRecognizer.from_sense_voice(
                    model=str(model), tokens=str(tokens), num_threads=self.threads,
                    use_itn=True, language=language)

            self.model = recogniser(self.sense_language)
            if self.sense_language == "auto":
                self.forced = {tag: recogniser(tag) for tag in self.spoken}
        else:
            from faster_whisper import WhisperModel
            self.model = WhisperModel(self.whisper_name, device="cpu", compute_type="int8",
                                      cpu_threads=self.threads)
        log(f"speech model {self.name} loaded in {time.perf_counter() - started:.1f}s")

    def unload(self):
        if self.model is not None:
            self.model, self.forced = None, {}
            log("speech model released")

    def transcribe(self, samples):
        """Returns {'text', ...} or None when there is nothing worth keeping."""
        self.load()
        if self.engine == "sensevoice":
            return self._sense_voice(samples)
        return self._whisper(samples)

    def _read(self, model, samples):
        stream = model.create_stream()
        stream.accept_waveform(TARGET_RATE, samples)
        model.decode_stream(stream)
        result = stream.result
        text = " ".join(result.text.split())
        if not has_words(text):
            return None
        out = {"text": text}
        for key in ("lang", "emotion", "event"):
            tag = clean_tag(getattr(result, key, ""))
            if tag:
                out[key] = tag
        return out

    def _sense_voice(self, samples):
        samples = raise_level(samples)
        out = self._read(self.model, samples)
        if out is None or not self.forced or out.get("lang") in self.forced:
            return out
        # A short or quiet remark is often heard as Japanese, Korean or Cantonese. Read it
        # again as each language the wearer speaks and keep the first reading that is
        # written in that language. A reading in neither is dropped, not stored as noise.
        heard = out.get("lang", "?")
        for tag, model in self.forced.items():
            again = self._read(model, samples)
            if again and written_in(again["text"], tag):
                log(f"heard as {heard}, kept the {tag} reading")
                return {**again, "lang": tag}
        log(f"heard as {heard}; no reading in {', '.join(self.forced)}, line dropped")
        return None

    def _whisper(self, samples):
        segments, _ = self.model.transcribe(samples, beam_size=1, language=self.whisper_language,
                                            condition_on_previous_text=False,
                                            without_timestamps=True)
        segments = list(segments)
        text = " ".join(s.text.strip() for s in segments).strip()
        if not text:
            return None
        logprob = sum(s.avg_logprob for s in segments) / len(segments)
        no_speech = max(s.no_speech_prob for s in segments)
        if no_speech > 0.9 and logprob < -0.8:
            return None  # the model itself says this was not speech
        return {"text": text, "conf": round(math.exp(logprob), 2)}


def build_vad(config):
    import sherpa_onnx
    settings = sherpa_onnx.VadModelConfig()
    settings.silero_vad.model = str(config["vad_model"])
    settings.silero_vad.min_silence_duration = float(config["min_silence"])
    settings.silero_vad.min_speech_duration = float(config["min_speech"])
    settings.silero_vad.max_speech_duration = float(config["max_speech"])
    settings.sample_rate = TARGET_RATE
    detector = sherpa_onnx.VoiceActivityDetector(settings, buffer_size_in_seconds=60)
    return detector, settings.silero_vad.window_size


# --------------------------------------------------------------------------- microphone

class Microphone:
    """Owns the input stream. Open means the microphone is live; closed means it is not."""

    def __init__(self, config):
        self.wanted = config.get("input_device") or ""
        self.stream = None
        self.chunks = queue.Queue(maxsize=600)  # about one minute of 0.1 s blocks
        self.decimator = None
        self.description = "closed"
        self.overflows = 0

    def _callback(self, indata, frames, when, status):
        try:
            self.chunks.put_nowait(indata[:, 0].copy())
        except queue.Full:
            self.overflows += 1

    def open(self):
        import sounddevice as sd
        attempts = [(None, TARGET_RATE)]  # the system default source resamples for us
        for index, device in enumerate(sd.query_devices()):
            if device["max_input_channels"] > 0 and self.wanted and self.wanted in device["name"]:
                attempts.append((index, 48000))  # direct ALSA at the native rate
        last_error = None
        for device, rate in attempts:
            try:
                stream = sd.InputStream(device=device, channels=1, dtype="float32",
                                        samplerate=rate, blocksize=rate // 10,
                                        callback=self._callback)
                stream.start()
            except Exception as error:  # PortAudio raises its own types
                last_error = error
                continue
            self.stream = stream
            self.decimator = Decimator3() if rate == 48000 else None
            name = sd.query_devices(stream.device, "input")["name"]
            self.description = f"{name} at {rate} Hz"
            return
        raise RuntimeError(f"no usable microphone: {last_error}")

    def close(self):
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            finally:
                self.stream = None
                self.description = "closed"
        self.drain()

    def drain(self):
        while True:
            try:
                self.chunks.get_nowait()
            except queue.Empty:
                return

    @property
    def is_open(self):
        return self.stream is not None

    def read(self, timeout=0.1):
        """Next block at 16 kHz, or None when nothing arrived in time."""
        try:
            chunk = self.chunks.get(timeout=timeout)
        except queue.Empty:
            return None
        return self.decimator.process(chunk) if self.decimator else chunk


# --------------------------------------------------------------------------- listener

def wifi_name():
    """Name of the connected Wi-Fi network, or '' when there is none."""
    try:
        out = subprocess.run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "dev"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    for line in out.splitlines():
        parts = line.split(":", 3)
        if len(parts) == 4 and parts[1] == "wifi" and parts[2] == "connected":
            return parts[3]
    return ""


def cpu_temperature():
    try:
        return round(int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000, 1)
    except (OSError, ValueError):
        return None


class Listener:
    def __init__(self, config):
        self.config = config
        self.store = Store(config["store"], config["day_rollover_hour"])
        self.store.prepare()
        self.recognizer = Recognizer(config)
        self.microphone = Microphone(config)
        self.vad, self.window = build_vad(config)
        self.pending = np.empty(0, dtype=np.float32)
        self.stream_started = None      # wall-clock time of VAD sample 0
        self.jobs = queue.Queue()       # (mute_epoch, start, end, samples)
        self.pending_jobs = 0           # queued and in-flight utterances
        self.backlog = 0.0              # seconds of audio waiting for transcription
        self.mute_epoch = 0             # persisted by the process requesting mute
        self.busy = False
        self.stopping = threading.Event()
        self.lock = threading.Lock()
        self.mode = None
        self.closing = None             # (day, reason) while the queue drains before a close
        self.mic_error = None
        self.next_mic_attempt = 0.0
        self.level = -120.0
        self.dropped = 0
        self.last_speech_at = None
        self.rtf = None
        self.home_check = (0.0, False)
        self.day = self.store.today()
        self.forget_revision = self.store.forget_revision()
        self.segments, self.speech_seconds = self._count_day(self.day)

    def _count_day(self, day):
        lines = read_jsonl(self.store.transcript_path(day))
        return len(lines), sum(r.get("dur", 0) for r in lines)

    # ---- transcription worker ----
    def worker(self):
        while not self.stopping.is_set():
            try:
                epoch, start, end, samples = self.jobs.get(timeout=0.2)
            except queue.Empty:
                continue
            duration = len(samples) / TARGET_RATE
            with self.lock:
                self.backlog = max(0.0, self.backlog - duration)
            try:
                if epoch != self.mute_epoch:
                    continue  # muted since this audio was captured
                self.busy = True
                began = time.perf_counter()
                result = self.recognizer.transcribe(samples)
                took = time.perf_counter() - began
                if result:
                    self.write_line(epoch, start, end, duration, samples, result, took)
            except Exception as error:
                log(f"transcription failed: {error!r}")
            finally:
                del samples
                with self.lock:
                    self.pending_jobs -= 1
                    self.busy = False

    def write_line(self, epoch, start, end, duration, samples, result, took):
        day = self.store.today(start)
        record = speech_record(start, end, duration, result, level_dbfs(samples),
                               self.recognizer.name, took)
        # A persisted line and an ASR result still in flight must get the
        # same decision at a subsecond forget-window boundary.
        record.update(t0=start.isoformat(), t1=end.isoformat())
        # set_mode and this commit must agree on the same side of a mute.
        # A rapid mute/unmute can finish before the capture loop polls again.
        with self.store.write_lock():
            state = self.store.get_state()
            if (self.stopping.is_set() or state["mode"] == "muted"
                    or epoch != state.get("mute_epoch", 0) or self.store.was_forgotten(start, end)):
                return
            if self.store.reopen_day(day):
                log(f"{day} reopened by new speech")
            append_jsonl(self.store.transcript_path(day), record)
            with self.lock:
                if day != self.day:
                    self.day = day
                    self.segments, self.speech_seconds = 0, 0.0
                self.segments += 1
                self.speech_seconds += duration
                self.last_speech_at = end
                ratio = took / max(duration, 0.1)
                self.rtf = ratio if self.rtf is None else 0.8 * self.rtf + 0.2 * ratio

    # ---- audio path ----
    def feed(self, block):
        self.level = level_dbfs(block)
        self.pending = np.concatenate([self.pending, block])
        while len(self.pending) > self.window:
            self.vad.accept_waveform(self.pending[:self.window])
            self.pending = self.pending[self.window:]
        self.collect()

    def collect(self):
        while not self.vad.empty():
            segment = self.vad.front
            samples = np.array(segment.samples, dtype=np.float32)
            offset = segment.start / TARGET_RATE
            self.vad.pop()
            start = self.stream_started + timedelta(seconds=offset)
            end = start + timedelta(seconds=len(samples) / TARGET_RATE)
            duration = len(samples) / TARGET_RATE
            with self.lock:
                if self.backlog + duration > self.config["max_backlog_seconds"]:
                    self.dropped += 1
                    continue
                self.backlog += duration
                self.pending_jobs += 1
            self.jobs.put((self.mute_epoch, start, end, samples))

    def open_microphone(self):
        if self.microphone.is_open or time.monotonic() < self.next_mic_attempt:
            return
        try:
            self.microphone.open()
        except Exception as error:
            self.mic_error = str(error)[:160]
            self.next_mic_attempt = time.monotonic() + 5
            return
        self.mic_error = None
        self.vad.reset()
        self.pending = np.empty(0, dtype=np.float32)
        self.stream_started = now()
        log(f"microphone open: {self.microphone.description}")

    def close_microphone(self, keep_tail):
        if not self.microphone.is_open:
            return
        self.microphone.close()
        if keep_tail:
            self.vad.flush()
            self.collect()
        self.vad.reset()
        self.pending = np.empty(0, dtype=np.float32)
        self.level = -120.0
        log("microphone closed")

    # ---- mode changes ----
    def apply_mode(self, mode, epoch):
        if mode == self.mode and epoch == self.mute_epoch:
            return
        if epoch != self.mute_epoch or mode == "muted":
            self.mute_epoch = epoch
            self.close_microphone(keep_tail=False)
            self.mic_error = None
            while True:
                try:
                    _, _, _, discarded = self.jobs.get_nowait()
                except queue.Empty:
                    break
                with self.lock:
                    self.backlog = max(0.0, self.backlog - len(discarded) / TARGET_RATE)
                    self.pending_jobs -= 1
        previous, self.mode = self.mode, mode
        log(f"mode {previous} -> {mode}")
        if mode == "listening":
            self.closing = None
            self.next_mic_attempt = 0.0
        elif mode == "sleeping":
            self.close_microphone(keep_tail=True)
            self.closing = (self.store.today(), "sleep")

    def finish_closing(self):
        with self.lock:
            if not self.closing or self.pending_jobs:
                return
        day, reason = self.closing
        if self.close_if_unchanged(day, reason):
            self.closing = None
            self.recognizer.unload()

    def close_if_unchanged(self, day, reason):
        """Read the day outside the mute lock, then commit if its text is still current."""
        def revision(path):
            try:
                info = path.stat()
            except FileNotFoundError:
                return None
            return info.st_ino, info.st_size, info.st_mtime_ns

        marker = self.store.day_dir(day) / "closed.json"
        if read_json(marker):
            return True
        transcript = self.store.transcript_path(day)
        before = revision(transcript)
        summary = self.store.day_summary(day)
        with self.store.write_lock():
            if revision(transcript) != before:
                return False
            if summary["segments"] and not read_json(marker):
                closed = self.store.close_day(day, reason, summary)
                log(f"{day} closed: {closed['segments']} lines, {closed['speech_seconds']}s of speech")
        return True

    def close_stale_days(self):
        """A day that ended without a sleep (away from home, power cut) still gets closed."""
        today = self.store.today()
        for day in self.store.list_days():
            if not day.startswith("test-") and day < today:
                self.close_if_unchanged(day, "rollover")

    @property
    def home(self):
        if not self.config.get("home_ssids"):
            return True
        checked, matched = self.home_check
        return matched and time.monotonic() - checked <= 75

    def maintain(self):
        """Wi-Fi and historical files can be slow. Leave the mute control loop free."""
        last_scan = float("-inf")
        while not self.stopping.is_set():
            names = self.config.get("home_ssids")
            if names:
                matched = wifi_name() in names
                self.home_check = (time.monotonic(), matched)
            if time.monotonic() - last_scan >= 600:
                last_scan = time.monotonic()
                try:
                    self.close_stale_days()
                except OSError as error:
                    log(f"day rollover check failed: {error}")
            if self.stopping.wait(60):
                break

    def schedule(self):
        moment = now()
        state = self.store.get_state()
        mode = state["mode"]
        if mode == "listening":
            since = parse_iso(state["since"])
            if should_auto_sleep(moment, self.last_speech_at, self.config, self.home, since):
                self.store.set_mode("sleeping", "schedule",
                                    next_wake(moment, self.config["wake_at"]), expected=state)
        elif mode == "sleeping":
            wake = state.get("wake_at")
            if wake and moment >= parse_iso(wake):
                self.store.set_mode("listening", "schedule", expected=state)
        elif mode == "muted":
            # Muted through the evening: the day still has to be closed for the night run.
            day = self.store.today(moment)
            night = in_night_window(moment, self.config["sleep_after"], self.config["wake_at"])
            if night and self.home and not self.closing:
                closed = read_json(self.store.day_dir(day) / "closed.json")
                if not closed and self.store.transcript_path(day).is_file():
                    self.closing = (day, "night-while-muted")

    def write_status(self):
        if self.store.forget_revision() != self.forget_revision:
            with self.store.write_lock(), self.lock:
                self.segments, self.speech_seconds = self._count_day(self.day)
                self.forget_revision = self.store.forget_revision()
        with self.lock:
            status = {
                "updated_at": iso(now()), "mode": self.mode,
                "mic": "error" if self.mic_error else ("open" if self.microphone.is_open else "closed"),
                "mic_error": self.mic_error, "device": self.microphone.description,
                "level_db": self.level, "queue": self.jobs.qsize(),
                "backlog_seconds": round(self.backlog, 1), "busy": self.busy,
                "day": self.day, "segments_today": self.segments,
                "speech_seconds_today": round(self.speech_seconds, 1),
                "last_speech_at": iso(self.last_speech_at) if self.last_speech_at else None,
                "dropped": self.dropped, "overflows": self.microphone.overflows,
                "model": self.recognizer.name, "model_loaded": self.recognizer.model is not None,
                "rtf": round(self.rtf, 2) if self.rtf is not None else None,
                "temp_c": cpu_temperature(), "closing": bool(self.closing),
                "at_home": self.home,
            }
        write_json(self.store.status_path, status)

    # ---- main loop ----
    def run(self):
        for name in (signal.SIGTERM, signal.SIGINT):
            signal.signal(name, lambda *_: self.stopping.set())
        threading.Thread(target=self.worker, daemon=True).start()
        threading.Thread(target=self.maintain, daemon=True).start()
        last_status = last_schedule = 0.0
        last_capture = None
        log("listener ready")
        while not self.stopping.is_set():
            state = self.store.get_state()
            self.apply_mode(state["mode"], state.get("mute_epoch", 0))
            if self.mode == "listening":
                self.open_microphone()
            capture = (self.mode, self.microphone.is_open, self.mic_error)
            stamp = time.monotonic()
            if capture != last_capture or stamp - last_status >= 1:
                self.write_status()
                last_capture, last_status = capture, stamp
            if self.microphone.is_open:
                block = self.microphone.read(0.1)
                if block is not None:
                    self.feed(block)
            else:
                self.finish_closing()
                time.sleep(0.1)
            today = self.store.today()
            if today != self.day:
                with self.lock:
                    if not self.pending_jobs:
                        self.day = today
                        self.segments, self.speech_seconds = self._count_day(today)
            stamp = time.monotonic()
            if stamp - last_schedule >= 20:
                last_schedule = stamp
                self.schedule()
        self.close_microphone(keep_tail=False)
        self.mode = "stopped"
        self.write_status()
        log("listener stopped")


# --------------------------------------------------------------------------- test source

def run_file(config, source, day, start, close):
    """Push a recording through the same VAD and recognizer, into a labelled test day."""
    import soundfile
    store = Store(config["store"], config["day_rollover_hour"])
    store.prepare()
    samples, rate = soundfile.read(str(source), dtype="float32", always_2d=True)
    samples = resample_linear(samples[:, 0], rate)
    # A microphone stream always has sound before and after speech; a clip cut tight
    # to the first word does not, and the detector then clips that word.
    lead = np.zeros(TARGET_RATE // 2, dtype=np.float32)
    samples = np.concatenate([lead, samples, lead, lead])
    start = start - timedelta(seconds=0.5)
    recognizer = Recognizer(config)
    vad, window = build_vad(config)
    began = time.perf_counter()
    written = 0

    def collect():
        nonlocal written
        while not vad.empty():
            segment = vad.front
            piece = np.array(segment.samples, dtype=np.float32)
            offset = segment.start / TARGET_RATE
            vad.pop()
            t0 = start + timedelta(seconds=offset)
            duration = len(piece) / TARGET_RATE
            clock = time.perf_counter()
            result = recognizer.transcribe(piece)
            took = time.perf_counter() - clock
            if result:
                record = speech_record(t0, t0 + timedelta(seconds=duration), duration, result,
                                       level_dbfs(piece), recognizer.name, took)
                record["source"] = Path(source).name
                append_jsonl(store.transcript_path(day), record)
                written += 1

    for index in range(0, len(samples) - window, window):
        vad.accept_waveform(samples[index:index + window])
        collect()
    vad.flush()
    collect()
    write_json(store.day_dir(day) / "synthetic.json",
               {"note": "Test recording fed from a file. Not heard by the microphone.",
                "updated_at": iso(now())})
    elapsed = time.perf_counter() - began
    audio_seconds = len(samples) / TARGET_RATE
    print(f"{Path(source).name}: {audio_seconds:.1f}s of audio, {written} lines, "
          f"{elapsed:.1f}s to process, real-time factor {elapsed / max(audio_seconds, 0.1):.2f}, "
          f"cpu {cpu_temperature()} C")
    if close:
        closed = store.close_day(day, "test-file")
        print(f"{day} closed with {closed['segments']} lines")


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--source", type=Path, help="transcribe a recording instead of the microphone")
    parser.add_argument("--day", help="day folder for --source, for example test-2026-11-11")
    parser.add_argument("--start", help="ISO time given to the first sample of --source")
    parser.add_argument("--no-close", action="store_true", help="leave the test day open")
    args = parser.parse_args()
    config = load_config(args.config)
    if args.source:
        if not args.day or not args.day.startswith("test-") or not args.day[5:].replace("-", "").isalnum():
            sys.exit("--source needs --day test-<name>, so test lines never mix with real days")
        start = parse_iso(args.start) if args.start else now()
        run_file(config, args.source, args.day, start, close=not args.no_close)
        return
    Listener(config).run()


if __name__ == "__main__":
    main()
