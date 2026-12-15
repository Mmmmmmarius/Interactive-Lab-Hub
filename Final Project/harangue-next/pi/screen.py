#!/usr/bin/env python3
"""Harangue on the 240 × 135 Mini PiTFT.

    Tap A to mute or explicitly start the mic. Tap B to mark while listening.
    Hold B to sleep or resume. Sleep from mute has no scheduled mic start.
    Hold A for Info. With night configured, B opens the latest review only
    if screen_review is explicitly true. Hold B refreshes the night summary.
    Older setups without night can still review local notes with hold A.
    A+B mutes, including during review. On a dark screen the first gesture
    only lights the display. Holds take 1.5 seconds.

    python screen.py --config config.json
    python screen.py --preview out_dir     # synthetic data, no hardware
"""
import argparse
import math
import queue
import signal
import threading
import time
import unicodedata
from itertools import groupby
from pathlib import Path
from typing import NamedTuple, Optional

from PIL import Image, ImageDraw, ImageFont

from buttons import Button, next_mode_for_a, next_mode_for_b_hold
from common import Store, is_stale, load_config, microphone_state, next_wake, now, parse_iso, read_json

WIDTH, HEIGHT = 240, 135
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
MIC_LABELS = {"on": "MIC ON", "off": "MIC OFF", "unknown": "MIC UNKNOWN"}
MIC_COLOURS = {"on": "#006C4E", "off": "#A4223F", "unknown": "#8B4C08"}
# Background, accent. Use distinct silhouettes as well as colour.
PALETTE = {
    "listening": ("#052B25", "#65F1BE"), "muted": ("#36131E", "#FF98AA"),
    "sleeping": ("#0D1429", "#A9BFFF"), "offline": ("#152235", "#B8CBE8"),
    "error": ("#35230F", "#FFCD71"), "review": ("#0C1926", "#8DD9FF"),
    "night": ("#111C33", "#AAD6FF"),
}
WHITE, SOFT = "#FFFFFF", "#CFD9E2"
REVIEW_LINES = 4


def load_fonts():
    regular, bold = FONT, BOLD
    if not Path(regular).is_file() and Path("C:/Windows/Fonts/segoeui.ttf").is_file():
        regular, bold = "C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/segoeuib.ttf"
    sizes = {"title": (bold, 27), "compact": (bold, 22), "body": (regular, 15),
             "small": (regular, 12), "key": (bold, 12), "label": (bold, 13),
             "note": (regular, 13)}
    fonts = {}
    for name, (face, size) in sizes.items():
        try:
            fonts[name] = ImageFont.truetype(face, size)
        except OSError:
            try:
                fonts[name] = ImageFont.load_default(size=size)
            except TypeError:  # Older Pillow without scalable fallback fonts
                fonts[name] = ImageFont.load_default()
    for path in ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                 "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
                 "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
                 "C:/Windows/Fonts/msyh.ttc", "/System/Library/Fonts/PingFang.ttc"):
        if Path(path).is_file():
            fonts["cjk"] = ImageFont.truetype(path, 13)
            break
    return fonts


def note_span(draw, text, font, cjk=None, position=None):
    """Measure or draw the same glyph runs, including mixed Latin and CJK text."""
    length = 0
    for wide, chars in groupby(text, key=lambda c: unicodedata.east_asian_width(c) in ("W", "F")):
        run = "".join(chars)
        face = cjk if wide and cjk else font
        if position is not None:
            _text(draw, (position[0] + length, position[1]), run, face)
        length += draw.textlength(run, font=face)
    return length


def wrap(draw, text, font, width, cjk=None):
    lines, current = [], ""
    for word in text.split():
        trial = (current + " " + word).strip()
        if len(trial) <= width and note_span(draw, trial, font, cjk) <= width:
            current = trial
        else:
            if current:
                lines.append(current)
            current = ""
            for char in word:
                if current and note_span(draw, current + char, font, cjk) > width:
                    lines.append(current)
                    current = ""
                current += char
    if current:
        lines.append(current)
    return lines


def minutes_label(seconds):
    minutes = int(seconds // 60)
    return f"{minutes} min" if minutes else f"{int(seconds)} s"


def _text(draw, xy, text, face, fill=WHITE, width=None, right=False):
    """Fit into an explicit cell, positioning even fallback fonts by ink bounds."""
    x, y = xy
    text = str(text)
    if width is not None:
        text = text[:width] + "..." if len(text) > width else text
        if draw.textlength(text, font=face) > width:
            while text and draw.textlength(text + "...", font=face) > width:
                text = text[:-1]
            text += "..."
    left, top, end, bottom = draw.textbbox((0, 0), text, font=face)
    draw.text((round(x - (end if right else left)), y - (top + bottom) // 2),
              text, font=face, fill=fill)


def _strip(draw, mic, label, fonts):
    draw.rectangle((0, 0, WIDTH - 1, 18), fill=MIC_COLOURS[mic])
    if mic == "on":
        draw.ellipse((9, 5, 17, 13), fill=WHITE)
    elif mic == "off":
        for x in (9, 15):
            draw.rectangle((x, 5, x + 2, 13), fill=WHITE)
    else:
        draw.polygon([(8, 14), (14, 3), (20, 14)], fill=WHITE)
        draw.line((14, 7, 14, 10), fill=MIC_COLOURS[mic])
        draw.point((14, 12), fill=MIC_COLOURS[mic])
    _text(draw, (25, 9), MIC_LABELS[mic], fonts["label"])
    _text(draw, (231, 9), label, fonts["label"], width=94, right=True)


def _symbol(draw, kind, colour, bg):
    # Draw directly on the pixel grid. No dependency on an icon font.
    if kind in ("listening", "muted"):
        draw.rounded_rectangle((205, 26, 218, 46), radius=6, fill=colour)
        draw.arc((199, 30, 224, 52), 0, 180, fill=colour, width=3)
        draw.line((211, 52, 211, 56), fill=colour, width=3)
        draw.line((205, 57, 218, 57), fill=colour, width=2)
        if kind == "muted":
            draw.line((197, 28, 226, 56), fill=bg, width=7)
            draw.line((197, 28, 226, 56), fill=colour, width=3)
    elif kind == "sleeping":
        draw.ellipse((195, 26, 226, 57), fill=colour)
        draw.ellipse((205, 20, 230, 46), fill=bg)
    elif kind == "error":
        draw.polygon([(193, 55), (211, 26), (229, 55)], fill=colour)
        draw.line((211, 36, 211, 45), fill=bg, width=3)
        draw.ellipse((209, 48, 213, 52), fill=bg)
    else:
        draw.ellipse((196, 26, 226, 56), outline=colour, width=3)
        draw.line([(211, 32), (211, 42), (219, 46)], fill=colour, width=3)


def _controls(draw, controls, fonts, accent):
    draw.rectangle((0, 95, WIDTH - 1, HEIGHT - 1), fill="#081018")
    for row, (label, y) in enumerate((("Tap", 105), ("Hold", 124))):
        if not any(controls[2 * row:2 * row + 2]):
            continue
        _text(draw, (8, y), label, fonts["small"], SOFT)
        for col, (key, x) in enumerate((("A", 46), ("B", 142))):
            action = controls[2 * row + col]
            if not action:
                continue
            draw.rounded_rectangle((x, y - 7, x + 15, y + 7), 3, fill=accent)
            _text(draw, (x + 3, y), key, fonts["key"], "#081018")
            face = fonts["label"] if draw.textlength(action, font=fonts["label"]) <= 71 else fonts["key"]
            _text(draw, (x + 20, y), action, face, width=71)


def _meter(draw, level, fonts, accent):
    # Map the reported level to 26 segments. Silence lights zero segments.
    span = max(0.0, min(1.0, (level + 60) / 50))
    for i in range(26):
        x = 9 + 6 * i
        draw.rectangle((x, 80, x + 3, 87), fill=accent if i < round(span * 26) else "#42665F")
    _text(draw, (231, 83), f"{level:.0f} dB", fonts["key"], accent, width=64, right=True)


def render(view, fonts):
    """Draw one frame from a plain dictionary, so previews and tests need no hardware."""
    kind = view["kind"]
    bg, accent = PALETTE[kind]
    frame = Image.new("RGB", (WIDTH, HEIGHT), bg)
    draw = ImageDraw.Draw(frame)
    review = kind == "review"
    label = "A+B mute" if kind in ("review", "night") else view.get("clock", "")
    _strip(draw, view.get("mic", "unknown"), label, fonts)
    if review:
        lines = wrap(draw, view["text"], fonts["note"], WIDTH - 16, fonts.get("cjk"))
        pages = max(1, (len(lines) + REVIEW_LINES - 1) // REVIEW_LINES)
        page = view.get("page", 0) % pages
        _text(draw, (8, 28), view["header"], fonts["small"], accent, width=163 if pages > 1 else 224)
        if pages > 1:
            _text(draw, (232, 28), f"{page + 1}/{pages}", fonts["key"], accent, width=58, right=True)
        # Four compact lines leave room for real keep/drop/exit/page controls.
        for index, line in enumerate(lines[page * REVIEW_LINES:(page + 1) * REVIEW_LINES]):
            note_span(draw, line, fonts["note"], fonts.get("cjk"), (8, 43 + index * 15))
        controls = ("Keep", "Drop", "Exit", "Next page" if pages > 1 else "")
    else:
        if kind == "night":
            _text(draw, (231, 38), view.get("day", "")[5:], fonts["label"], accent, width=45, right=True)
        else:
            _symbol(draw, kind, accent, bg)
        title_font = fonts["title"]
        if kind == "night" or draw.textlength(view["title"], font=title_font) > 179:
            title_font = fonts["compact"]
        _text(draw, (8, 38), view["title"], title_font, width=180)
        _text(draw, (9, 64), view["line"], fonts["body"], width=222)
        if view.get("flash"):
            draw.rounded_rectangle((8, 75, 231, 91), radius=3, fill=accent)
            _text(draw, (13, 83), view["flash"], fonts["label"], bg, width=214)
        elif view.get("level") is not None:
            _meter(draw, view["level"], fonts, accent)
        else:
            _text(draw, (9, 83), view.get("second", ""), fonts["label"], accent, width=222)
        controls = view.get("controls", ("", "", "", ""))
    _controls(draw, controls, fonts, accent)
    return frame


def _safe_number(value):
    return isinstance(value, (int, float)) and math.isfinite(value)


def build_view(state, status, pending, flash, address, stale):
    """Only a fresh stream heartbeat can advertise a mic start or a mark."""
    mode = state["mode"]
    mic = microphone_state(status, stale)
    hold_a = f"Review {min(pending, 99)}" if pending else "Info"
    base = {"mic": mic, "clock": now().strftime("%H:%M"), "flash": flash,
            "controls": ("Mute" if mode != "muted" else "", "", hold_a, "")}
    if stale:
        return {**base, "kind": "offline", "title": "No update",
                "line": "Listener not responding", "second": "Mic may still be on"}
    if mic == "unknown":
        return {**base, "kind": "error", "title": "Check mic",
                "line": "Check the USB microphone", "second": "Mic state unavailable"}
    if mode != "listening" and mic == "on":
        return {**base, "kind": "listening", "title": "Stopping mic",
                "line": "Waiting for mic to close", "second": "Mic is still on"}
    if mode == "listening" and mic == "off":
        return {**base, "kind": "offline", "title": "Starting mic",
                "line": "Waiting for mic to open", "second": "Mic is still off"}
    seconds, count = status.get("speech_seconds_today"), status.get("segments_today")
    stats = "Speech totals unavailable"
    if _safe_number(seconds) and _safe_number(count):
        unit = "line" if count == 1 else "lines"
        stats = f"Today   {minutes_label(seconds)}   ·   {count} {unit}"
    if mode == "listening":
        level = status.get("level_db")
        if status.get("dropped") or status.get("overflows"):
            stats = f"{status.get('dropped', 0)} dropped   ·   {status.get('overflows', 0)} overflows"
        return {**base, "kind": "listening", "title": "Listening", "line": stats,
                "level": level if _safe_number(level) else None, "second": "Level unavailable",
                "controls": ("Mute", "Mark", hold_a, "Sleep")}
    if mode == "muted":
        return {**base, "kind": "muted", "title": "Muted", "line": stats,
                "second": "No automatic restart", "controls": ("Mic on", "", hold_a, "Sleep")}
    wake = state.get("wake_at")
    restart = "No automatic restart"
    if wake:
        try:
            restart = "Mic starts at " + parse_iso(wake).strftime("%H:%M")
        except (TypeError, ValueError):
            restart = "Check wake time"
    return {**base, "kind": "sleeping", "title": "Sleeping", "line": stats,
            "clock": "A+B mute" if wake else base["clock"],
            "second": restart, "controls": ("Mic on", "", hold_a, "Wake mic")}


def review_view(store, day):
    waiting = store.pending(day)
    if not waiting:
        return None
    total = len(store.candidates(day))
    note = waiting[0]
    date_label = "Demo " + day[5:] if day.startswith("test-") else day
    header = f"{date_label}   {total - len(waiting) + 1}/{total}   {note.get('kind', '')}"
    return {"kind": "review", "header": header, "text": note.get("text", ""), "id": note["id"]}


def night_page(result, config, review=False):
    """Keep private text, file locations and error details off the summary page."""
    memory, notes = result["memory"], result["notes"]
    state = result["night"]["state"]
    pending = []
    if config.get("screen_review") is True and state == "ready":
        pending = [n for n in notes if not n["decision"] and not n.get("auto")]
    if review and pending:
        note = pending[0]
        header = (f"{len(notes) - len(pending) + 1}/{len(notes)}   "
                  f"{note['kind']}   {note['check']['verdict']}")
        return {"kind": "review", "day": result["day"], "id": note["id"],
                "header": header, "text": note["text"]}
    labels = {"ready": "Night ready", "waiting": "Night waiting",
              "running": "Night running", "error": "Night error"}
    line = {"waiting": "No result yet", "running": "Processing",
            "error": "Check dashboard"}.get(state, "Status unavailable")
    if state == "ready":
        saved = f"{memory['count']} saved" if memory["enabled"] else "Sync off"
        if memory["error"]:
            saved = "Sync pending"
        line = f"{len(result['brief'])} important  ·  {saved}"
    return {"kind": "night", "day": result["day"], "title": labels.get(state, "Night status"),
            "line": line, "second": config.get("display_address", ""),
            "controls": ("Exit", "Review" if pending else "", "", "Refresh")}


def _read_night(store, config, reply, review, decision):
    """Fetch on demand off the GPIO thread. A large snapshot must not delay mute."""
    try:
        import night

        if decision:
            day, ident, choice = decision
            # A web reviewer may have handled this item since it was shown.
            night.decide(store, config, day, ident, choice, pending_only=True)
            result = night.view(store, config, selected=day)
        else:
            result = night.view(store, config)
        page = night_page(result, config, review)
    except (ImportError, OSError, RuntimeError, ValueError, LookupError, TypeError, AttributeError):
        page = {"kind": "night", "title": "Check night run", "line": "Refresh before retry",
                "second": config.get("display_address", ""), "controls": ("Exit", "", "", "Refresh")}
    reply.put(page)


class PanelButtons:
    """Consume both releases after waking the display or using the mute shortcut."""

    def __init__(self):
        self.a, self.b = Button(), Button()
        self.wait_for_release = False

    def update(self, a_down, b_down, stamp, dark):
        if self.wait_for_release:
            self.wait_for_release = a_down or b_down
            return None, None
        if (dark and (a_down or b_down)) or (a_down and b_down):
            self.wait_for_release = True
            self.a.update(False, stamp)
            self.b.update(False, stamp)
            return (None, None) if dark else ("mute", None)
        return self.a.update(a_down, stamp), self.b.update(b_down, stamp)


class _Target(NamedTuple):
    mode: str
    revision: Optional[str]
    epoch: Optional[int]
    mic: str
    night: Optional[dict]
    review_day: Optional[str]
    note_id: Optional[str]


class Panel:
    """One hardware-independent controller for both the GPIO loop and simulation."""

    def __init__(self, store, config):
        self.store, self.config = store, config
        self.buttons = PanelButtons()
        self.has_night = isinstance(config.get("night"), dict)
        self.review_enabled = config.get("screen_review") is True and not self.has_night
        self.night = self.reply = None
        self.review_day = self.pending_day = None
        self.pending = self.page = 0
        self.refresh_pending_at = self.flash_until = 0
        self.flash = ""
        self.shown = self.pressed = None
        self.last_draw = -1

    def _request_night(self, review=False, decision=None):
        self.page = 0
        self.night = {"kind": "night", "title": "Night status",
                      "line": "Saving..." if decision else "Checking...",
                      "controls": ("Exit", "", "", "")}
        self.reply = queue.SimpleQueue()
        threading.Thread(target=_read_night, daemon=True,
                         args=(self.store, self.config, self.reply, review, decision)).start()

    def _night_action(self, a, b):
        if self.night["kind"] == "review":
            if a == "long":
                self._request_night()
            elif b == "long":
                self.page += 1
            else:
                decision = (self.night["day"], self.night["id"], "keep" if a else "drop")
                self._request_night(review=True, decision=decision)
        elif a:
            self.night = self.reply = None
        elif not self.reply:
            if b == "long":
                self._request_night()
            elif b == "press" and self.night["controls"][1]:
                self._request_night(review=True)

    def _act(self, a, b, state, mic, note, stamp):
        mode = state["mode"]
        self.flash = ""
        if a == "mute":
            if mode != "muted":
                self.store.set_mode("muted", "button")
            return
        if self.night:
            self._night_action(a, b)
            return
        if note:
            if a == "long":
                self.review_day = None
            elif b == "long":
                self.page += 1
            else:
                self.store.decide(self.review_day, note["id"], "keep" if a else "drop", "screen")
                self.page = 0
            self.refresh_pending_at = 0
            return
        if a == "long":
            if self.has_night:
                self._request_night()
            elif self.pending_day:
                self.review_day, self.page = self.pending_day, 0
            else:
                self.flash = self.config.get("display_address") or "Address not set"
                self.flash_until = stamp + 7
            return
        # Always allow a requested capture or scheduled start to be cancelled.
        if a == "press" and (mode == "listening" or mic != "off"):
            if mode != "muted":
                self.store.set_mode("muted", "button", expected=state)
            return
        if mic != ("on" if mode == "listening" else "off"):
            return
        if a == "press":
            self.store.set_mode(next_mode_for_a(mode), "button", expected=state)
        elif b == "press" and mode == "listening":
            moment = now()
            self.store.add_mark(moment)
            self.flash, self.flash_until = "Marked at " + moment.strftime("%H:%M"), stamp + 2
        elif b == "long":
            # Sleeping while muted must not silently opt in to a morning mic start.
            wake = next_wake(now(), self.config["wake_at"]) if mode == "listening" else None
            self.store.set_mode(next_mode_for_b_hold(mode), "button", wake, expected=state)

    def update(self, a_down, b_down, stamp, dark=False):
        """Poll buttons frequently, refresh the store at 4 Hz and on every action."""
        if (a_down or b_down) and self.pressed is None:
            self.pressed = self.shown
        pressed = self.pressed
        a, b = self.buttons.update(a_down, b_down, stamp, dark or self.shown is None)
        if not (a_down or b_down):
            self.pressed = None
        if not (a or b or dark and (a_down or b_down)) and stamp - self.last_draw < 0.25:
            return None
        self.last_draw = stamp
        if self.reply and not self.reply.empty():
            self.night = self.reply.get_nowait()
            self.reply = None
        status = read_json(self.store.status_path) or {}
        if not isinstance(status, dict) or not isinstance(status.get("mic"), str):
            status = {}
        stale = is_stale(status) or status.get("mode") == "stopped"
        mic = microphone_state(status, stale)
        state = self.store.get_state()
        note = review_view(self.store, self.review_day) if self.review_day else None

        def target():
            # A first-boot state is synthesized with a new timestamp on each read.
            revision = None if state.get("by") == "first-boot" else state.get("since")
            return _Target(state["mode"], revision, state.get("mute_epoch"), mic, self.night,
                           self.review_day, note["id"] if note else None)

        # A web mute or a changed review item must not invert an in-flight press.
        # A displayed mute shortcut still applies across live mic transitions.
        if (a == "press" and pressed and pressed.mode == "listening"
                and not pressed.night and not pressed.review_day):
            a = "mute"
        if a == "mute" or ((a or b) and pressed == self.shown == target()):
            self._act(a, b, state, mic, note, stamp)
            state = self.store.get_state()
            note = review_view(self.store, self.review_day) if self.review_day else None
        if not note and self.review_day:
            self.review_day = None
            self.refresh_pending_at = 0
            self.flash, self.flash_until = "Review complete", stamp + 2
        previous, self.shown = self.shown, target()
        if self.night:
            return {**self.night, "mic": mic, "page": self.page}
        if note:
            if not previous or previous.note_id != note["id"]:
                self.page = 0
            return {**note, "mic": mic, "page": self.page}
        if self.review_enabled and stamp >= self.refresh_pending_at:
            self.pending_day = self.store.latest_review_day()
            self.pending = len(self.store.pending(self.pending_day)) if self.pending_day else 0
            self.refresh_pending_at = stamp + 10
        if stamp >= self.flash_until:
            self.flash = ""
        return build_view(state, status, self.pending, self.flash, self.config.get("display_address"), stale)


def write_previews(folder):
    """Store only synthetic examples, never load a config, device or existing store."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    fonts = load_fonts()
    status = {"mic": "open", "speech_seconds_today": 2520, "segments_today": 128, "level_db": -32}

    def sample(mode, mic, flash="", stale=False, wake=None, **extra):
        view = build_view({"mode": mode, "wake_at": wake}, {**status, "mic": mic, **extra},
                          0, flash, "", stale)
        return {**view, "clock": "14:02" if not wake else view["clock"]}

    samples = {
        "listening": sample("listening", "open"),
        "muted": sample("muted", "closed"),
        "sleeping": sample("sleeping", "closed", wake="2030-01-02T07:00:00+00:00"),
        "marked": sample("listening", "open", "Marked at 14:02"),
        "offline": sample("listening", None, stale=True),
        "error": sample("listening", "error"),
        "starting": sample("listening", "closed"),
        "stopping": sample("muted", "open"),
        "quiet": sample("listening", "open", level_db=-120),
        "review": {"kind": "review", "mic": "on", "header": "Jan 1   1/3   Event",
                   "text": "Bring the sketchbook to the library after lunch."},
        "review-zh": {"kind": "review", "mic": "off", "header": "Jan 1   2/3   Note",
                      "text": "周五三点归还 USB 麦克风。请先确认设备清单，最后去实验室交接。"
                              "把接收器、备用电池和充电线一起装好，再核对标签和归还时间。"
                              "归还后记得拿回自己的转接头。"},
    }
    for name, state, pending in (("info", "ready", False), ("sync", "ready", True),
                                 ("night-running", "running", False), ("night-error", "error", False)):
        result = {"day": "2030-01-01", "night": {"state": state},
                  "memory": {"count": 1, "enabled": True, "error": pending},
                  "notes": [{"decision": ""}], "brief": ["one", "two"]}
        config = {"display_address": "raspberrypi.local", "screen_review": pending}
        samples[name] = {**night_page(result, config), "mic": "off"}
    for name, view in samples.items():
        render(view, fonts).save(folder / f"screen-{name}.png")
    print("wrote", len(samples), "previews to", folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--preview", help="write PNG previews to this folder and exit")
    args = parser.parse_args()
    if args.preview:
        write_previews(args.preview)
        return
    config = load_config(args.config)
    store = Store(config["store"], config["day_rollover_hour"])
    store.prepare()

    import board
    import digitalio
    from adafruit_rgb_display import st7789

    stopped = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stopped.set())
    pins, spi = [], None
    display = light = fonts = None
    try:
        cs, dc = digitalio.DigitalInOut(board.D5), digitalio.DigitalInOut(board.D25)
        pins.extend([cs, dc])
        spi = board.SPI()
        display = st7789.ST7789(spi, cs=cs, dc=dc, rst=None, baudrate=64000000,
                                width=135, height=240, x_offset=53, y_offset=40)
        light = digitalio.DigitalInOut(board.D22)
        # A restarted process must not briefly illuminate the previous framebuffer.
        light.switch_to_output(value=False)
        pin_a, pin_b = digitalio.DigitalInOut(board.D23), digitalio.DigitalInOut(board.D24)
        pins.extend([light, pin_a, pin_b])
        pin_a.switch_to_input(pull=digitalio.Pull.UP)
        pin_b.switch_to_input(pull=digitalio.Pull.UP)
        fonts = load_fonts()
        panel = Panel(store, config)
        last_view = None
        last_touch = time.monotonic()
        print("Harangue screen ready. Tap A for mic, B to mark. Hold B to sleep.", flush=True)
        while not stopped.is_set():
            stamp = time.monotonic()
            a_down, b_down = not pin_a.value, not pin_b.value
            view = panel.update(a_down, b_down, stamp, dark=not light.value)
            if a_down or b_down:
                last_touch = stamp
            if view is not None:
                if view != last_view:
                    display.image(render(view, fonts), 90)
                    last_view = view
                light.value = not (view["kind"] == "sleeping" and view["mic"] == "off"
                                   and stamp - last_touch > 30)
            stopped.wait(0.02)
    finally:
        if display is not None and light is not None and fonts is not None:
            try:
                display.image(render({"kind": "offline", "mic": "unknown", "title": "Screen off",
                                      "line": "Buttons unavailable", "second": "Mic may still be on"}, fonts), 90)
                light.value = True
            except (OSError, RuntimeError) as error:
                print("Could not refresh the stopped display:", error, flush=True)
        for pin in reversed(pins):
            try:
                pin.deinit()
            except Exception:
                pass
        if spi is not None:
            spi.deinit()


if __name__ == "__main__":
    main()
