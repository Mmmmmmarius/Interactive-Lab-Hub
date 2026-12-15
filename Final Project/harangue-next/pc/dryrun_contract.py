"""Ground two model responses in local source records. This module performs no I/O."""
import hashlib
import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


EVIDENCE_KINDS = ("fact", "idea", "commitment", "noise")
CANDIDATE_KINDS = ("memory", "reminder", "prepare", "ignore")
SCENES = ("demo", "meeting", "class", "call", "game", "unknown")
BASES = ("speech", "speech_and_context", "unknown")


def _schema(group, kinds, extra_field):
    fields = {
        "kind": {"type": "string", "enum": list(kinds)},
        "text": {"type": "string"},
        "refs": {"type": "array", "items": {"type": "string"}},
        extra_field: {"type": "string"},
    }
    if group == "evidence":
        fields["scene"] = {"type": "string", "enum": list(SCENES)}
        fields["basis"] = {"type": "string", "enum": list(BASES)}
    item = {"type": "object", "properties": fields, "required": list(fields),
            "additionalProperties": False}
    return {"type": "object", "properties": {group: {"type": "array", "items": item}},
            "required": [group], "additionalProperties": False}


STAGE1_SCHEMA = _schema("evidence", EVIDENCE_KINDS, "quote")
STAGE2_SCHEMA = _schema("candidates", CANDIDATE_KINDS, "due")


def _rows(response, field):
    if not isinstance(response, dict) or set(response) != {field} or not isinstance(response[field], list):
        raise ValueError(f"Expected an object containing a {field} array.")
    return response[field]


def _index(records):
    if not isinstance(records, list):
        raise ValueError("Source records must form an array.")
    by_id = {}
    for row in records:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"].strip():
            raise ValueError("Missing source identifier.")
        if row["id"] in by_id or not isinstance(row.get("text"), str):
            raise ValueError("Duplicate source identifier or invalid source text.")
        by_id[row["id"]] = row
    return by_id


def _refs(row, known, kinds, extra_field):
    required = {"kind", "text", "refs", extra_field}
    optional = {"scene", "basis"} if extra_field == "quote" else set()
    if not isinstance(row, dict) or not required <= row.keys() <= required | optional:
        return None
    if row["kind"] not in kinds or not isinstance(row["text"], str) or not row["text"].strip():
        return None
    refs = row["refs"]
    if not isinstance(refs, list) or not refs or not isinstance(row[extra_field], str):
        return None
    if any(not isinstance(ref, str) or ref not in known for ref in refs):
        return None
    return sorted(set(refs))


def _id(prefix, *parts):
    encoded = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return prefix + hashlib.sha256(encoded).hexdigest()[:24]


_DATE = r"(?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2})"
_CLOCK = r"(?P<clock>[0-9]{2}:[0-9]{2})"
_TASK = r"(?P<task>[^。！？!?;；，,\n\r]+?)[。.!！]?"
_REQUESTS = (
    re.compile(r"提醒我在\s*" + _DATE + r"\s+" + _CLOCK + r"\s*" + _TASK),
    re.compile(r"remind me on\s+" + _DATE + r"\s+at\s+" + _CLOCK + r"\s+to\s+" + _TASK, re.I),
)
_AMBIGUOUS = re.compile(
    r"""[“”「」『』"'‘’]|不要|不用|不必|取消|算了|才怪|开玩笑|别提醒|倒计时|定时器|计时|如果|假如|也许|可能|或者|改成|改为|转述|举例|提醒[他她]|替[他她]|[0-9]+:[0-9]+"""
    r"|\b(?:not|never|no|if|unless|maybe|instead|or|cancel|timer|countdown|example|quote|kidding|joking)\b",
    re.I,
)
_OFFSET_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2})?(?:Z|[+-][0-9]{2}:[0-9]{2})")
_REPORTED = re.compile(
    r"(?:[他她你]说|例如|举个例子|引用|台词|假设|不是说|不要说|(?:he|she|they|you) said|"
    r"for example|the example|the quote|"
    # An example often ends on the verb, not on the cue: "比如你以后可以直接说", "you could say".
    r"(?:比如|比方|譬如|例如|像是)[^。.!?！？]{0,20}[说讲]|"
    r"(?:could|can|might|would) (?:just )?(?:say|tell it)(?: something like)?|something like)\s*[:：,，]?\s*$", re.I,
)
_CANCEL_PREFIX = re.compile(r"^(?:(?:不用|不要|别|不必)(?:再)?(?=提醒我在)|(?:do not|don't)\s+(?=remind me on))", re.I)
_CANCEL_LAST = re.compile(
    r"(?:取消|撤销)(?:刚才|上面|上一条|那个|这个|这条|那条|的|提醒)+[。.!！]?|"
    r"cancel (?:that|the last|the previous) reminder[.!]?", re.I,
)
_SCENE_CUES = {
    "demo": r"演示|展示|\bdemo(?:nstration)?\b",
    "meeting": r"会议|开会|组会|会议纪要|\b(?:meeting|standup)\b",
    "class": r"上课|下课|课堂|这节课|\b(?:class|lecture|seminar)\b",
    "call": r"电话|通话|听得到我|\b(?:call|on the line)\b",
    "game": r"游戏|这局|开黑|\b(?:game|round|match)\b",
}
_NONCURRENT = re.compile(r"明天|计划|下次|以后|假如|听说|取消|昨天|尚未|没有|不是|没去|[他她]说|\b(?:later|tomorrow|next|yesterday|cancelled|planning|not|said)\b", re.I)


def _scene(row, quote, line, context_texts):
    scene, basis = row.get("scene", "unknown"), row.get("basis", "unknown")
    if scene not in SCENES or basis not in BASES or scene == "unknown" or basis == "unknown":
        return "unknown", "unknown"
    cues = _SCENE_CUES[scene]
    if _NONCURRENT.search(line) or not re.search(cues, quote, re.I):
        return "unknown", "unknown"
    if basis == "speech_and_context" and not any(re.search(cues, c, re.I) for c in context_texts):
        basis = "speech"
    return scene, basis


def _direct_request(quote, spoken_at, timezone="America/New_York"):
    """Resolve wall time in the configured IANA zone, excluding DST gaps and folds."""
    for grammar in _REQUESTS:
        match = grammar.fullmatch(quote)
        if not match:
            continue
        task = match["task"].strip()
        if not task or not any(c.isalpha() for c in task) or _AMBIGUOUS.search(task) or "." in task:
            return None
        try:
            zone = ZoneInfo(timezone)
            wall = datetime.fromisoformat(match["date"] + "T" + match["clock"])
            if spoken_at.astimezone(zone).utcoffset() != spoken_at.utcoffset():
                return None
            due = wall.replace(tzinfo=zone)
            if due.utcoffset() != due.replace(fold=1).utcoffset() or due <= spoken_at:
                return None
            return due.isoformat(), " ".join(task.casefold().split())
        except (ValueError, OverflowError, ZoneInfoNotFoundError):
            return None
    return None


def _request_key(text):
    return " ".join(text.casefold().rstrip("。.!！").split())


def _supported_reminders(lines, timezone="America/New_York"):
    chronology = []
    for key, line in lines.items():
        try:
            t0, t1 = (datetime.fromisoformat(line[k]) for k in ("t0", "t1"))
            if t0.utcoffset() is None or t1.utcoffset() is None or t1 < t0:
                raise ValueError
        except (TypeError, ValueError, KeyError) as exc:
            raise ValueError("Invalid transcript interval.") from exc
        chronology.append((t0, t1, key, line["text"].strip()))
    active = {}
    previous, previous_end = "", None
    for t0, t1, key, utterance in sorted(chronology):
        recent = previous_end is not None and 0 <= (t0 - previous_end).total_seconds() <= 30
        cancelled, count = _CANCEL_PREFIX.subn("", utterance)
        if count:
            active.pop(_request_key(cancelled), None)
        elif recent and _CANCEL_LAST.fullmatch(utterance):
            active.pop(_request_key(previous), None)
        elif not (recent and _REPORTED.search(previous)):
            request = _direct_request(utterance, t0, timezone)
            if request:
                active.setdefault(_request_key(utterance), []).append((key, *request))
        previous, previous_end = utterance, t1
    # If one action was given two different times without an explicit cancellation,
    # leave both for review rather than choosing a time from conversation order.
    by_task = {}
    for entries in active.values():
        for _, due, task in entries:
            by_task.setdefault(task, set()).add(due)
    return {key: due for entries in active.values() for key, due, task in entries if len(by_task[task]) == 1}


supported_reminders = _supported_reminders  # Shared with the whole-day flow.


def in_context_window(line, context):
    if "t0" not in context:
        return True
    return (datetime.fromisoformat(line["t0"]) < datetime.fromisoformat(context["t1"])
            and datetime.fromisoformat(line["t1"]) >= datetime.fromisoformat(context["t0"]))


def clean_stage1(response, inputs):
    """Preserve one verbatim transcript anchor per group, never a context-only quote."""
    if not isinstance(inputs, dict):
        raise ValueError("Invalid stage one input.")
    lines = _index(inputs.get("lines"))
    context = _index(inputs.get("context", []))
    if lines.keys() & context.keys():
        raise ValueError("Transcript and context share an identifier.")
    reminders = _supported_reminders(lines)
    result = {}
    known = lines.keys() | context.keys()
    for row in _rows(response, "evidence"):
        refs = _refs(row, known, EVIDENCE_KINDS, "quote")
        if not refs:
            continue
        quote = row["quote"].strip()
        matches = [lines[r] for r in refs if r in lines and quote and quote in lines[r]["text"]]
        if not matches or not any(c.isalnum() for c in quote):
            continue
        source = matches[0]
        if any(not in_context_window(source, context[r]) for r in refs if r in context):
            continue  # A planned event outside the quoted time cannot corroborate this group.
        kind = row["kind"]
        scene, basis = _scene(row, quote, source["text"], [context[r]["text"] for r in refs if r in context])
        key = _id("E-", kind, refs, quote, source["t0"])
        item = {"id": key, "kind": kind, "text": row["text"].strip(), "refs": refs,
                "quote": quote, "t0": source["t0"], "t1": source["t1"],
                "scene": scene, "basis": basis}
        if (kind == "commitment" and source["id"] in reminders and quote == source["text"].strip()
                and sum(r in lines for r in refs) == 1):
            item["explicit_due"] = reminders[source["id"]]
        result.setdefault(key, item)
    return {"evidence": list(result.values())}


def _confirmed_due(claim, evidence):
    """The model must match the spoken local clock and New York's offset on the due date."""
    if len(evidence) != 1 or not _OFFSET_TIME.fullmatch(claim):
        return ""
    source = evidence[0]
    if source.get("kind") != "commitment" or not source.get("explicit_due"):
        return ""
    try:
        proposed = datetime.fromisoformat(claim.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if proposed.isoformat() != source["explicit_due"]:
        return ""
    return proposed.isoformat()


def clean_stage2(response, evidence):
    """Return proposals for review. A reminder always shows the direct source request."""
    items = evidence.get("evidence") if isinstance(evidence, dict) else evidence
    known = _index(items)
    result = {}
    for row in _rows(response, "candidates"):
        refs = _refs(row, known, CANDIDATE_KINDS, "due")
        if not refs:
            continue
        sources = [known[r] for r in refs]
        kind = row["kind"]
        if kind != "ignore" and any(s.get("kind") not in ("fact", "idea", "commitment") for s in sources):
            continue
        text, due = row["text"].strip(), ""
        if kind == "reminder":
            due = _confirmed_due(row["due"], sources)
            if not due:
                continue
            text = sources[0]["quote"]
        elif row["due"]:
            continue
        key = _id("C-", kind, _request_key(text) if kind == "reminder" else refs, due)
        if key in result:
            result[key]["refs"] = sorted(set(result[key]["refs"]) | set(refs))
        else:
            result[key] = {"id": key, "kind": kind, "text": text, "refs": refs, "due": due}
    return {"candidates": list(result.values())}
