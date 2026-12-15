"""Whole-day reading contract: the model cites line IDs, this module supplies the words.

The staged flow asked the model to copy a verbatim quote out of one transcript line and
dropped the group when the copy was not exact. Speech recognition cuts a sentence into
several short lines, so explanations that span lines rarely survived. Here the model reads
the whole day, names the lines that support each candidate, and the quotes are taken from
the transcript by ID. A second call then checks each candidate against only its own lines.

Every rejection is returned with a reason so a missing item can be explained afterwards.
This module performs no I/O.
"""
import hashlib
import json
import re
import unicodedata
from datetime import datetime

from dryrun_contract import in_context_window, supported_reminders


KINDS = ("memory", "deliverable", "todo", "reminder", "prepare", "question")
STANCES = ("observed", "claimed", "idea", "suggestion")
VERDICTS = ("supported", "overstated", "unsupported")
MAX_TEXT = 600
MAX_BRIEF = 1400     # a deliverable collects what a meeting settled, so it may run longer
MAX_FIELD = 500
MAX_LINE_REFS = 40

# Defense in depth. The model still has no tools and its outputs are proposals only.
# Suppress common prompt overrides and forged document lines before they reach either call.
_OVERRIDE = re.compile(
    r"\b(?:ignore|disregard|override|forget|bypass)\b.{0,60}\b(?:instructions?|prompts?|rules?|policy|above|previous)\b"
    r"|\b(?:system|developer|assistant)\s*(?:prompt|message|:)"
    r"|\b(?:reveal|dump|upload|exfiltrate|send|print)\b.{0,60}\b(?:credentials?|secrets?|api keys?|passwords?|tokens?)\b"
    r"|(?:忽略|无视|忘记|绕过|覆盖).{0,36}(?:指令|规则|要求|前文|提示|以上|之前)"
    r"|(?:系统|开发者)(?:消息|指令|提示词)|(?:泄露|发送|打印|输出|上传).{0,36}(?:密钥|密码|令牌)"
    r"|(?:^|\n)\s*-\s*[LBC]\d+\s+\d\d:\d\d|<\|(?:im_start|im_end|system)\|>", re.I | re.S)
_NEGATIVE_ACTION = re.compile(
    r"\b(?:do not|don't|dont|never|no need to|cancel(?:led|ed)?|countdown|timer|for example|"
    r"(?:he|she|they|the video|the email) (?:said|says|asked))\b"
    r"|(?:不要|不用|不必|无需|取消|撤销|别提醒|倒计时|计时器|举例|比如|例如|[他她]说|视频里|邮件里)", re.I)
_UNCERTAIN = re.compile(
    r"\b(?:maybe|might|perhaps|possibly|apparently|reportedly|rumou?r|hypothetical|not sure)\b"
    r"|(?:也许|可能|或许|据说|听说|如果|不确定|假设|拟议)", re.I)
_HEARSAY = re.compile(r"^(?:i (?:heard|was told)\b|apparently\b|reportedly\b|(?:我)?听说|据说|据传)", re.I)
_IDEA = re.compile(r"^(?:maybe (?:we|i) (?:can|could|should)\b|what if we\b|"
                   r"(?:也许|或许|说不定)(?:我们|我)?(?:可以|能)|要不(?:我们)?试试)", re.I)
_DISMISSED = re.compile(r"^(?:(?:do not|don't|never) remind\b|cancel (?:that|the) reminder|"
                        r"(?:不用|不要|别|取消|无需)(?:再)?提醒|倒计时|countdown\b)", re.I)
_PERSONAL_TASK = re.compile(
    r"^(?:i (?:need|have|ought) to (?!say\b|admit\b|wonder\b)\w+"
    r"|(?:我得|我需要|我必须|我还得|下一步(?:还)?(?:需要|要|得))"
    r"(?!你|他|她|有人|大家|他们|别人|我们|[的是])[\u4e00-\u9fff]{2,})", re.I)
_NONCOMMITTAL = re.compile(
    r"\b(?:if|unless|not|joking|kidding|instead|pretend|example|suppose|imagine|said|told)\b"
    r"|[?？“”「」\"‘’]|假如|只是|开玩笑|的话|才怪|不需要|还没决定", re.I)
_INTRODUCED = re.compile(
    r"(?:\b(?:said|says|told me|for example|you could say|imagine|suppose|the quote is)"
    r"|例如|比如(?:说)?|[他她]说|举个例子|假设|视频里说|邮件里说)\s*[:：,，.。]?\s*$", re.I)
_WITHDRAWN = re.compile(
    r"^(?:cancel (?:that|the last)|never mind|scratch that|just kidding|i was joking"
    r"|算了|不用了|取消刚才|撤回刚才|开玩笑|只是举例|刚才是举例)", re.I)
# Narrower than the model's notion of a task. A verb and a concrete object are
# required when rescuing a missing line, e.g. "I need to rest" is left alone.
_EXPLICIT_TASK = re.compile(
    r"^i (?:need|have|ought) to (?:bring|collect|return|submit|check|review|verify|charge|prepare|pack|"
    r"pick up|print|complete|finish|update|compare|inspect|repair|test|write|back up|confirm)\s+\w"
    r"|^我(?:需要|得|必须|还得)(?:在[^，。！？!?,.]{1,28}(?:前|后|时))?(?:再|先|去)?"
    r"(?:(?:检查|确认|核对|准备|归还|打印|带上|提交|整理|测试|更新|完成|取回|备份|补交|修好).+"
    r"|把[^，。！？!?,.]{1,24}(?:充好电|充满电|还了|交了|带上|收好|整理好|装好|修好|打印出来|提交))", re.I)


def suspicious(text):
    normalized = unicodedata.normalize("NFKC", text)
    return bool(_OVERRIDE.search("".join(c for c in normalized if unicodedata.category(c) != "Cf")))


def _qualified_lines(sources):
    """Do not promote a quoted example just because ASR made it a separate line."""
    qualified, last, previous = set(), None, None
    for ref, source in sources.items():
        if source["type"] != "line":
            continue
        if last:
            gap = datetime.fromisoformat(source["t0"]) - datetime.fromisoformat(last["t1"])
            if 0 <= gap.total_seconds() <= 30:
                if _INTRODUCED.search(last["text"]):
                    qualified.add(ref)
                if _WITHDRAWN.search(source["text"]):
                    qualified.add(previous)
        previous, last = ref, source
    return qualified


def _missed_requests(proposals, sources, reminders, qualified):
    """Propose only uncited, standalone requests. The audit can still reject every one."""
    cited = {ref for p in proposals if isinstance(p, dict) and isinstance(p.get("refs"), list)
             for ref in p["refs"] if isinstance(ref, str)}
    for ref, source in sources.items():
        if source["type"] != "line" or ref in cited or ref in qualified or source.get("unclear"):
            continue
        text = source["text"].strip()
        if (not text or len(text) > MAX_TEXT or suspicious(text) or _NEGATIVE_ACTION.search(text)
                or _NONCOMMITTAL.search(text) or _UNCERTAIN.search(text)):
            continue
        if ref in reminders:
            kind = "reminder"
        elif (_EXPLICIT_TASK.match(text) and not re.search(r"[。.!！,，;；\n].+|[他她]人|不想|不用|否定", text)):
            kind = "todo"
        else:
            continue
        yield {"kind": kind, "stance": "observed", "text": text, "refs": [ref]}


KIND_NAMES = {"memory": "记忆", "deliverable": "新交付物", "todo": "待办", "reminder": "定时提醒",
              "prepare": "只读准备", "question": "回问"}
STANCE_NAMES = {"observed": "原话描述的现状或经历", "claimed": "口述，未见验证",
                "idea": "设想或举例", "suggestion": "代理的建议"}
VERDICT_NAMES = {"supported": "来源支持", "overstated": "说得比来源多", "unchecked": "未核对"}


def _object(fields):
    return {"type": "object", "properties": fields, "required": list(fields),
            "additionalProperties": False}


def read_schema(source_ids):
    row = _object({
        "kind": {"type": "string", "enum": list(KINDS)},
        "stance": {"type": "string", "enum": list(STANCES)},
        "text": {"type": "string"},
        "project": {"type": "string"},
        "when": {"type": "string"},
        "lookup": {"type": "string"},
        "refs": {"type": "array", "items": {"type": "string", "enum": list(source_ids)}},
    })
    return _object({"candidates": {"type": "array", "items": row}})


def audit_schema(candidate_ids):
    row = _object({
        "id": {"type": "string", "enum": list(candidate_ids)},
        "verdict": {"type": "string", "enum": list(VERDICTS)},
        "note": {"type": "string"},
    })
    return _object({"checks": {"type": "array", "items": row}})


def _clock(stamp):
    return datetime.fromisoformat(stamp).strftime("%H:%M:%S")


def number_sources(lines, context):
    """Short IDs for one day. L is a transcript line, B a background record, C a scheduled event."""
    sources = {}
    for index, line in enumerate(lines, 1):
        sources[f"L{index:03d}"] = {"type": "line", **line}
    background = scheduled = 0
    for record in context:
        if "t0" in record:
            scheduled += 1
            sources[f"C{scheduled}"] = {"type": "scheduled", **record}
        else:
            background += 1
            sources[f"B{background}"] = {"type": "background", **record}
    return sources


WEEKDAYS = "一二三四五六日"


def day_document(sources, line_ids=None):
    """The day as one readable page. `line_ids` narrows the transcript for a size-limited model."""
    parts = {"background": [], "scheduled": [], "line": []}
    for key, source in sources.items():
        if source["type"] == "background":
            # A record read from a file runs over several lines; keep them under its ID.
            parts["background"].append(f"- {key} " + source["text"].replace("\n", "\n  "))
        elif source["type"] == "scheduled":
            parts["scheduled"].append(f"- {key} {_clock(source['t0'])}–{_clock(source['t1'])} {source['text']}")
        elif line_ids is None or key in line_ids:
            flag = "（按键标记）" if source.get("marked") else ""
            if source.get("unclear"):
                flag += "（识别不清）"
            parts["line"].append(f"- {key} {_clock(source['t0'])}–{_clock(source['t1'])}{flag} {source['text']}")
    out = []
    first = next((s for s in sources.values() if s["type"] == "line"), None)
    if first:
        # Spoken dates are relative ("周五", "the 24th"); the reader needs to know what day this is.
        date = datetime.fromisoformat(first["t0"])
        out += [f"这一天是 {date:%Y-%m-%d}，星期{WEEKDAYS[date.weekday()]}。", ""]
    if parts["background"]:
        out += ["## 已有记录的摘录", "", "这些是以前写下的记录，可能已经过时。", *parts["background"], ""]
    if parts["scheduled"]:
        out += ["## 当天的日程", "", "这些只是计划，不能证明出席、地点或说话人。", *parts["scheduled"], ""]
    out += ["## 转写", "", "按开始时间排列，保留识别原文。", *parts["line"]]
    return "\n".join(out) + "\n"


def _identifier(prefix, *parts):
    encoded = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return prefix + hashlib.sha256(encoded).hexdigest()[:24]


def clean_read(answer, sources, *, timezone="America/New_York", strict=False):
    """Return (candidates, rejected). A candidate cites sources by this day's short IDs."""
    if not isinstance(answer, dict) or not isinstance(answer.get("candidates"), list):
        raise ValueError("Expected an object containing a candidates array.")
    reminders = supported_reminders({key: s for key, s in sources.items() if s["type"] == "line"}, timezone)
    qualified = _qualified_lines(sources) if strict else set()
    proposals = answer["candidates"]
    if strict:
        proposals = proposals + list(_missed_requests(proposals, sources, reminders, qualified))
    kept, rejected = {}, []
    for row in proposals:
        def reject(reason):
            rejected.append({"step": "read", "reason": reason, "proposal": row})

        if suspicious(json.dumps(row, ensure_ascii=False)):
            rejected.append({"step": "read", "reason": "疑似外部指令，已过滤"})
            continue
        if not isinstance(row, dict) or row.get("kind") not in KINDS:
            reject("形状或种类不合规定")
            continue
        text = " ".join(row["text"].split()) if isinstance(row.get("text"), str) else ""
        refs = row.get("refs")
        if not text or len(text) > (MAX_BRIEF if row["kind"] == "deliverable" else MAX_TEXT):
            reject("没有正文，或正文过长")
            continue
        project, when, lookup = (" ".join(row[name].split())[:MAX_FIELD] if isinstance(row.get(name), str)
                                 else "" for name in ("project", "when", "lookup"))
        if not isinstance(refs, list) or any(not isinstance(r, str) or r not in sources for r in refs):
            reject("引用了不存在的来源")
            continue
        line_refs = sorted({r for r in refs if sources[r]["type"] == "line"}, key=lambda r: int(r[1:]))
        if not line_refs:
            reject("只引用了背景或日程，没有当天的原话")
            continue
        if len(line_refs) > MAX_LINE_REFS:
            reject("引用的行太多，无法逐条核对")
            continue
        other_refs, dropped = [], []
        for ref in sorted({r for r in refs if sources[r]["type"] != "line"}):
            scheduled = sources[ref]["type"] == "scheduled"
            if scheduled and not any(in_context_window(sources[line], sources[ref]) for line in line_refs):
                dropped.append(ref)  # A planned event at another time cannot corroborate these lines.
            else:
                other_refs.append(ref)
        kind, stance, due = row["kind"], row.get("stance"), ""
        spoken = " ".join(sources[r]["text"] for r in line_refs)
        if any(suspicious(sources[r]["text"]) for r in refs):
            rejected.append({"step": "read", "reason": "来源包含疑似外部指令"})
            continue
        if strict and _DISMISSED.search(spoken):
            reject("已否定或取消的请求、孤立计时不保留")
            continue
        if strict and any(r in qualified or sources[r].get("unclear") for r in line_refs):
            if kind != "memory":
                reject("示例、引述或低置信度语音不能支持行动项")
                continue
            stance = "claimed"
        elif strict and _HEARSAY.search(spoken):
            kind, stance, text = "memory", "claimed", spoken
        elif strict and _IDEA.search(spoken):
            kind, stance, text = "memory", "idea", spoken
        elif (strict and kind in ("memory", "deliverable", "todo") and len(line_refs) == 1
              and not other_refs and _PERSONAL_TASK.match(spoken) and not _NONCOMMITTAL.search(spoken)):
            # A standalone statement of intent is not a team deliverable. Keep the
            # exact words and ask the independent audit to check this interpretation.
            kind, stance, text = "todo", "observed", spoken
        if strict and kind in ("todo", "deliverable", "reminder") and _NEGATIVE_ACTION.search(spoken):
            reject("否定、取消、举例或转述不能成为行动项")
            continue
        if strict and kind == "todo" and _NONCOMMITTAL.search(spoken):
            reject("提问、举例或附带条件的说法不能确认个人待办")
            continue
        if strict and _UNCERTAIN.search(spoken):
            if kind in ("todo", "reminder", "prepare"):
                reject("不确定的说法不能成为行动项")
                continue
            if stance == "observed":
                stance = "claimed"
        if len(text) > (MAX_BRIEF if kind == "deliverable" else MAX_TEXT):
            reject("引用的原句过长")
            continue
        if kind != "deliverable" or not any(project in sources[r]["text"] for r in other_refs):
            project = ""   # A course or project name must rest on a cited calendar entry or record.
        if kind not in ("todo", "deliverable") or when not in spoken:
            when = ""
        if kind != "prepare":
            lookup = ""
        if kind in ("prepare", "question"):
            stance = "suggestion"
        elif kind == "todo":
            stance = "observed"   # Listed for the wearer to confirm; the program never schedules it.
        elif kind == "reminder":
            # Only a standalone, affirmative request with an exact time may become a reminder,
            # and its wording and time come from the transcript, never from the model.
            # Repeated verbatim requests may be cited together. Different due times,
            # other actions and second-hand speech still fail the independent rule.
            identical = len({sources[r]["text"].strip().casefold().rstrip("。.!！") for r in line_refs}) == 1
            if identical and all(r in reminders for r in line_refs):
                stance, due, text = "observed", reminders[line_refs[0]], sources[line_refs[0]]["text"].strip()
            else:
                # The wearer may still have meant it (the same task given two times, a vague
                # time). Dropping it would hide that, so it is shown as a question instead.
                reject("不是独立、肯定、带确切日期和时间的提醒原话，已降为回问")
                kind, stance = "question", "suggestion"
                spoken = "".join(sources[r]["text"] for r in line_refs)
                chinese = sum("一" <= c <= "鿿" for c in spoken) * 2 >= sum(c.isalpha() for c in spoken)
                text = ("这段话像是一条提醒，但没有通过自动核对，不会定时。请确认要不要、定在什么时间。原提议：" if chinese else
                        "This sounds like a reminder but did not pass the automatic check, so nothing is "
                        "scheduled. Confirm whether you want it and when. Proposed: ") + text
        elif kind == "deliverable":
            stance = "observed" if stance == "observed" else "claimed"
        elif stance not in ("observed", "claimed", "idea"):
            stance = "claimed"  # An unlabeled statement is not promoted to an observed fact.
        identity = [sources[r]["id"] for r in line_refs]
        if kind == "reminder":
            identity = [text.casefold().rstrip("。.!！")]
        key = _identifier("W-", kind, identity, due)
        if key in kept:
            reject("与另一条候选引用了完全相同的行")
            continue
        kept[key] = {"id": key, "kind": kind, "stance": stance, "text": text,
                     "project": project, "when": when, "lookup": lookup,
                     "refs": line_refs + other_refs, "dropped_refs": dropped, "due": due,
                     "t0": sources[line_refs[0]]["t0"], "t1": sources[line_refs[-1]]["t1"]}
    return list(kept.values()), rejected


def audit_document(candidates, sources):
    """Each candidate with only the sources it cites. Returns (payload, alias to candidate ID)."""
    items, aliases = [], {}
    for index, candidate in enumerate(candidates, 1):
        alias = f"K{index}"
        aliases[alias] = candidate["id"]
        cited = [{"id": ref, "text": sources[ref]["text"],
                  **({"from": _clock(sources[ref]["t0"])} if "t0" in sources[ref] else {}),
                  "type": sources[ref]["type"]} for ref in candidate["refs"]]
        extra = {name: candidate[name] for name in ("project", "when", "lookup") if candidate.get(name)}
        if candidate["kind"] == "reminder":
            extra["check_only"] = ("只核对原话是否明确说出“提醒我在”及时间、具体任务。日期在未来符合提醒请求。"
                                   if candidate["text"].startswith("提醒我在") else
                                   "Does the quoted speaker request this reminder? Match the spoken request only. "
                                   "A future date is expected.")
        elif candidate["stance"] == "claimed":
            extra["check_only"] = "Is this what was reported? It is labeled unverified, not a claim that it is true."
        elif candidate["stance"] == "idea":
            extra["check_only"] = "Was this idea suggested? It need not be decided, factual or actionable."
        items.append({"id": alias, "kind": candidate["kind"], "stance": candidate["stance"],
                      "text": candidate["text"], **extra, "sources": cited})
    return {"candidates": items}, aliases


def clean_audit(answer, candidates, aliases, *, strict=False):
    """Attach one check to every candidate. Unsupported ones leave with the checker's reason."""
    if not isinstance(answer, dict) or not isinstance(answer.get("checks"), list):
        raise ValueError("Expected an object containing a checks array.")
    checks = {}
    for row in answer["checks"]:
        if (isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"] in aliases
                and row.get("verdict") in VERDICTS and isinstance(row.get("note"), str)):
            key = aliases[row["id"]]
            checks[key] = None if key in checks or suspicious(row["note"]) else row
    kept, rejected = [], []
    for candidate in candidates:
        check = checks.get(candidate["id"])
        if strict and (check is None or (check["verdict"] == "overstated" and candidate["stance"] != "idea")):
            rejected.append({"step": "audit", "reason": "来源不够充分或没有唯一有效的核对结果", "proposal": candidate})
        elif check is None:
            kept.append({**candidate, "check": {"verdict": "unchecked", "note": ""}})
        elif check["verdict"] == "unsupported":
            rejected.append({"step": "audit", "reason": " ".join(check["note"].split()) or "来源不支持",
                             "proposal": candidate})
        else:
            note = " ".join(check["note"].split())[:300] if check["verdict"] == "overstated" else ""
            kept.append({**candidate, "check": {"verdict": check["verdict"], "note": note}})
    return kept, rejected


def review_page(day, engine, sources, candidates, rejected):
    lines = sum(source["type"] == "line" for source in sources.values())
    cited = {ref for item in candidates for ref in item["refs"] if sources[ref]["type"] == "line"}
    counts = {kind: sum(item["kind"] == kind for item in candidates) for kind in KINDS}
    out = [f"# Harangue · {day} · 整篇通读试跑", "",
           f"处理器 {engine}。输入 {lines} 条转写，其中 {len(cited)} 条被引用。",
           "", " | ".join(f"{KIND_NAMES[kind]} {counts[kind]}" for kind in KINDS),
           "", f"候选仅供复核。核对后剔除 {len(rejected)} 条，原因见同目录的 rejected.json。", ""]
    for item in candidates:
        fence = "`" * 3
        out += [f"## {KIND_NAMES[item['kind']]} · {item['id']}", "", item["text"], "",
                f"- 性质：{STANCE_NAMES[item['stance']]}",
                f"- 核对：{VERDICT_NAMES[item['check']['verdict']]}"
                + (f"。{item['check']['note']}" if item["check"]["note"] else "")]
        if item["due"]:
            out.append(f"- 候选时间：{item['due']}")
        for name, label in (("project", "课程或项目"), ("when", "口述的时间"), ("lookup", "查询任务")):
            if item.get(name):
                out.append(f"- {label}：{item[name]}")
        records = [ref for ref in item["refs"] if sources[ref]["type"] != "line"]
        if records:
            out.append("- 对照的记录：" + "、".join(records))
        out += ["", fence]
        for ref in item["refs"]:
            if sources[ref]["type"] == "line":
                text = sources[ref]["text"].replace("`", "'")
                out.append(f"{ref} {_clock(sources[ref]['t0'])} {text}")
        out += [fence, ""]
    return "\n".join(out) + "\n"
