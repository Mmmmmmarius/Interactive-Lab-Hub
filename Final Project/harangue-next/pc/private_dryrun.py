"""Read-only Harangue analysis of one day. Writes only a private review directory.

Two flows share the input checks. `whole` reads the entire day in one call, cites
transcript lines by ID and then audits each candidate against its own lines.
`staged` is the earlier evidence-then-classify flow, kept for comparison.
"""

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from dryrun_contract import STAGE1_SCHEMA, STAGE2_SCHEMA, clean_stage1, clean_stage2, in_context_window
from dryrun_model import WHOLE, BatchTooLarge, ask, ask_whole
from nightly import atomic_text, sync_lock
from whole_contract import (audit_document, audit_schema, clean_audit, clean_read, day_document,
                            number_sources, read_schema)
from whole_contract import review_page as whole_review_page
import workspace_context


VERSION = "private-review-1"
DEMO_DAY = "2030-05-19"
DEMO_LINES = (
    ("10:05", "演示时，小屏能显示正在监听和已记录的行数。"),
    ("10:06", "也许以后可以做一个仪表板，现在没决定。"),
    ("10:07", "提醒我在 2030-05-20 15:00 带样件去试装。"),
    ("10:08", "不用提醒我在 2030-05-20 16:00 取旧盒子。"),
    ("10:09", "倒计时20分钟。"),
)
# Fictional day for the whole-day flow: sentences cut across lines, a spoken claim that
# disagrees with an older record, an example request, a negated request and a bare timer.
WHOLE_VERSION = "whole-read-1"
WHOLE_DEMO_LINES = (
    ("10:05:00", "Okay 所以这个浇水器的原型现在"),
    ("10:05:04", "是用一块小太阳能板"),
    ("10:05:08", "给水泵供电的。"),
    ("10:05:15", "上周那个塑料支架"),
    ("10:05:18", "在窗台上晒了几天"),
    ("10:05:22", "就变形了，所以我换成了铝的。"),
    ("10:06:00", "然后每天晚上十点"),
    ("10:06:03", "它会自动把湿度数据传到电脑上。"),
    ("10:06:30", "它能听懂这种话，举个例子"),
    ("10:06:33", "提醒我在 2030-05-21 09:00 给兰花浇水。"),
    ("10:07:10", "也许以后可以加一个手机上的图表，还没决定。"),
    ("10:08:00", "提醒我在 2030-05-20 15:00 带样件去试装。"),
    ("10:08:40", "不用提醒我在 2030-05-20 16:00 取旧盒子。"),
    ("10:09:00", "倒计时20分钟。"),
    ("10:09:30", "嗯。"),
)
WHOLE_DEMO_CONTEXT = (
    {"id": "project-note", "text": "浇水器项目记录，5 月 18 日。湿度数据目前靠手动导出，自动上传尚未实现。"},
    {"id": "check", "text": "原型检查 · 计划", "t0": f"{DEMO_DAY}T10:00:00-04:00", "t1": f"{DEMO_DAY}T10:15:00-04:00"},
)


def digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def inside(root, path):
    path = path.resolve()
    if not path.is_relative_to(root):
        raise ValueError("Path is outside the selected LOCAL_ONLY directory.")
    return path


def demo_rows(flow="staged"):
    if flow == "whole":
        return [{"t0": f"{DEMO_DAY}T{clock}-04:00", "t1": f"{DEMO_DAY}T{clock[:6]}{int(clock[6:]) + 2:02d}-04:00",
                 "text": text} for clock, text in WHOLE_DEMO_LINES]
    return [{"t0": f"{DEMO_DAY}T{clock}:00-04:00", "t1": f"{DEMO_DAY}T{clock}:03-04:00",
             "text": text} for clock, text in DEMO_LINES]


def read_lines(rows, day):
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("A transcript row is not an object.")
        if row.get("muted") is True or row.get("mode") == "muted" or row.get("capture_enabled") is False:
            continue
        try:
            t0, t1 = (datetime.fromisoformat(row[k]) for k in ("t0", "t1"))
            text = row["text"]
        except (KeyError, ValueError, TypeError) as exc:
            raise ValueError("A transcript row is missing valid timestamps or text.") from exc
        if not isinstance(text, str) or t0.utcoffset() is None or t1.utcoffset() is None or t1 < t0:
            raise ValueError("Invalid transcript text, offset or time interval.")
        # Pi capture days extend into the following calendar day until 04:00.
        if (t0 - timedelta(hours=4)).date() != day:
            raise ValueError("Transcript contains a row outside the selected day.")
        if text.strip():
            item = {"t0": row["t0"], "t1": row["t1"], "text": text}
            key = "L-" + digest(item)[:20]
            result[key] = {"id": key, **item}
    return sorted(result.values(), key=lambda x: (datetime.fromisoformat(x["t0"]), x["id"]))


def read_context(root, file, lines):
    if file is None:
        return []
    supplied = json.loads(inside(root, root / file).read_text(encoding="utf-8-sig"))
    if not isinstance(supplied, list):
        raise ValueError("Context must be a JSON array of id/text records.")
    taken = {line["id"] for line in lines}
    allowed = []
    for row in supplied:
        if not isinstance(row, dict) or set(row) not in ({"id", "text"}, {"id", "text", "t0", "t1"}):
            raise ValueError("Context records need id/text and optionally both t0 and t1.")
        key, text = row["id"], row["text"]
        if not isinstance(key, str) or not key.strip() or key in taken or not isinstance(text, str):
            raise ValueError("Invalid or repeated context ID or invalid text.")
        taken.add(key)
        if "t0" in row:
            try:
                t0, t1 = (datetime.fromisoformat(row[k]) for k in ("t0", "t1"))
                if t0.utcoffset() is None or t1.utcoffset() is None or t0 >= t1:
                    raise ValueError
            except (ValueError, TypeError) as exc:
                raise ValueError("A scheduled context needs an offset-aware start and end.") from exc
        allowed.append(dict(row))
    return allowed


def checkpoint(path, key, field, produce, metadata=None):
    """Resume only a complete stage for this exact input and upstream result."""
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data[field]
        if data.get("input_hash") != key or data.get("output_hash") != digest(items):
            raise ValueError(f"Invalid private checkpoint: {path.name}")
        print(f"Reused {path.name}", flush=True)
        return {field: items}
    result = produce()
    items = result[field]
    record = {field: items, "input_hash": key, "output_hash": digest(items)}
    if metadata:
        record["scheduled_windows"] = metadata
    atomic_text(path, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    return result


def review_page(day, engine, lines, evidence, result):
    candidates = result["candidates"]
    counts = Counter(item["kind"] for item in candidates)
    cited = {ref for item in evidence["evidence"] for ref in item["refs"]}
    referenced = sum(line["id"] in cited for line in lines)
    out = [f"# Harangue · {day} · 私有试跑", "",
           f"处理器 {engine}。输入 {len(lines)} 条转写，其中 {referenced} 条被引用，共保留 {len(evidence['evidence'])} 组证据。",
           "", " | ".join(f"{name} {counts[kind]}" for kind, name in
                          (("memory", "记忆"), ("reminder", "提醒"), ("prepare", "只读准备"), ("ignore", "忽略"))),
           "", "候选仅供复核。时间和原话见同目录的 01_evidence.json。", ""]
    for item in candidates:
        text = item["text"]
        fence = "`" * max([3] + [len(m) + 1 for m in re.findall(r"`+", text)])
        out.extend([f"## {item['kind']} · {item['id']}", "", fence, text, fence, "",
                    "证据 " + ", ".join(item["refs"]), ""])
        if item.get("due"):
            out.extend(["候选时间 " + item["due"], ""])
    return "\n".join(out) + "\n"


def halving(items, call):
    """Call once with everything. Only a model that reports its input as too large gets halves."""
    try:
        return [call(items)]
    except BatchTooLarge:
        if len(items) < 2:
            raise
        middle = len(items) // 2
        return halving(items[:middle], call) + halving(items[middle:], call)


def run_whole(day, engine, lines, context, output, key, ask_model):
    """Read the day, take quotes by line ID, audit each candidate, keep every rejection."""
    sources = number_sources(lines, context)
    line_ids = [name for name, source in sources.items() if source["type"] == "line"]
    record_ids = [name for name in sources if name not in line_ids]

    def save_raw(name, replies):
        atomic_text(output / name, json.dumps([raw for _, raw in replies], ensure_ascii=False, indent=2) + "\n")

    def read():
        if not line_ids:
            return {"read": {"candidates": [], "rejected": []}}
        print(f"Reading the whole day: calling {engine}", flush=True)
        replies = halving(line_ids, lambda part: ask_model(
            engine, "read", day_document(sources, set(part)), read_schema(part + record_ids)))
        save_raw("01_read_raw.json", replies)
        proposed = [row for answer, _ in replies for row in answer.get("candidates", [])] \
            if all(isinstance(answer, dict) and isinstance(answer.get("candidates"), list)
                   for answer, _ in replies) else None
        candidates, rejected = clean_read({"candidates": proposed}, sources)
        return {"read": {"candidates": candidates, "rejected": rejected}}
    first = checkpoint(output / "01_read.json", key, "read", read)["read"]

    def audit():
        kept, rejected = [], []
        if not first["candidates"]:
            return {"audit": {"candidates": kept, "rejected": rejected}}
        print(f"Checking each candidate against its lines: calling {engine}", flush=True)

        def check(part):
            payload, aliases = audit_document(part, sources)
            answer, raw = ask_model(engine, "audit", json.dumps(payload, ensure_ascii=False, indent=1),
                                    audit_schema(list(aliases)))
            passed, failed = clean_audit(answer, part, aliases)
            kept.extend(passed)
            rejected.extend(failed)
            return answer, raw
        save_raw("02_audit_raw.json", halving(first["candidates"], check))
        return {"audit": {"candidates": kept, "rejected": rejected}}
    second = checkpoint(output / "02_audit.json", digest([key, first]), "audit", audit)["audit"]

    rejected = first["rejected"] + second["rejected"]
    atomic_text(output / "rejected.json", json.dumps(rejected, ensure_ascii=False, indent=2) + "\n",
                skip_unchanged=True)
    atomic_text(output / "03_review.md", whole_review_page(day, engine, sources, second["candidates"], rejected),
                skip_unchanged=True)
    return output / "03_review.md"


def run(day, root, *, demo=False, engine="codex", context_file=None, allow_codex_day=None, ask_model=None,
        flow="staged", workspace_sources=None):
    """Return the output directory. With flow="whole" the review page is 03_review.md inside it."""
    if engine not in {"local", "codex"}:
        raise ValueError("Choose local or codex.")
    if flow not in {"staged", "whole"}:
        raise ValueError("Choose the whole or the staged flow.")
    if engine == "codex" and not demo and allow_codex_day != day:
        raise ValueError("To send this real day and its selected context to Codex, set --allow-codex-day to the same date as --day.")
    if workspace_sources is not None and flow != "whole":
        raise ValueError("Workspace records are read only by the whole flow.")
    if demo and (day != DEMO_DAY or context_file is not None or workspace_sources is not None):
        raise ValueError(f"The synthetic demo requires {DEMO_DAY} and no external context.")
    if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", day):
        raise ValueError("Use a date in YYYY-MM-DD form.")
    selected = date.fromisoformat(day)
    root = Path(root).resolve()
    if root.name != "LOCAL_ONLY":
        raise ValueError("The private root must be named LOCAL_ONLY.")

    if demo:
        rows = demo_rows(flow)
    else:
        source = inside(root, root / "days" / day / "transcript.jsonl")
        rows = [json.loads(s) for s in source.read_text(encoding="utf-8-sig").splitlines() if s.strip()]
    lines = read_lines(rows, selected)
    context = read_context(root, context_file, lines)
    if workspace_sources is not None:
        # The list itself stays inside the private root; it names what may be read outside it.
        records = workspace_context.load(inside(root, root / workspace_sources))
        taken = {record["id"] for record in context} | {line["id"] for line in lines}
        if taken & {record["id"] for record in records}:
            raise ValueError("A workspace source shares an ID with the transcript or the context file.")
        context = records + context
    if demo and flow == "whole":
        context = [dict(record) for record in WHOLE_DEMO_CONTEXT]
    inputs = {"lines": lines, "context": context}
    if ask_model is None:
        ask_model = ask_whole if flow == "whole" else ask
    # A changed prompt is a different experiment, so it must not reuse an earlier answer.
    version = [WHOLE_VERSION, WHOLE] if flow == "whole" else VERSION
    key = digest([version, engine, demo, day, inputs])
    output = root / "dryrun" / ("demo" if demo else "days") / day / key
    if output.resolve() != output:
        raise ValueError("Redirected output directories are not supported.")
    for filename in (".nightly-sync.lock", "01_evidence.json", "02_candidates.json", "02_review.md",
                     "01_read.json", "01_read_raw.json", "02_audit.json", "02_audit_raw.json",
                     "rejected.json", "03_review.md", "00_context.json"):
        if (output / filename).resolve() != output / filename:
            raise ValueError("Redirected output files are not supported.")
    with sync_lock({"local_days": str(output)}):
        if flow == "whole":
            # Exactly what this run showed the model besides the transcript.
            atomic_text(output / "00_context.json", json.dumps(context, ensure_ascii=False, indent=2) + "\n",
                        skip_unchanged=True)
            run_whole(day, engine, lines, context, output, key, ask_model)
            return output

        def extract():
            if not lines:
                return {"evidence": []}
            print(f"Stage 1: calling {engine}", flush=True)
            return clean_stage1(ask_model(engine, 1, inputs, STAGE1_SCHEMA), inputs)
        windows = [{"id": c["id"], "t0": c["t0"], "t1": c["t1"],
                    "overlapping_lines": sum(in_context_window(line, c) for line in lines)}
                   for c in inputs["context"] if "t0" in c]
        evidence = checkpoint(output / "01_evidence.json", key, "evidence", extract, windows)

        def classify():
            if not evidence["evidence"]:
                return {"candidates": []}
            print(f"Stage 2: calling {engine}", flush=True)
            return clean_stage2(ask_model(engine, 2, evidence, STAGE2_SCHEMA), evidence)
        result = checkpoint(output / "02_candidates.json", digest([key, evidence]), "candidates", classify)
        atomic_text(output / "02_review.md", review_page(day, engine, lines, evidence, result),
                    skip_unchanged=True)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choose = parser.add_mutually_exclusive_group(required=True)
    choose.add_argument("--demo", action="store_true", help="use built-in fictional input only")
    choose.add_argument("--day", help="one local Pi capture day, YYYY-MM-DD")
    parser.add_argument("--root", type=Path, help="private LOCAL_ONLY directory containing days/")
    parser.add_argument("--context", type=Path, help="one explicit id/text JSON list within --root")
    parser.add_argument("--workspace-sources", type=Path,
                        help="a JSON list within --root naming the workspace files the model may see")
    parser.add_argument("--engine", choices=["codex", "local"], default="codex")
    parser.add_argument("--flow", choices=["whole", "staged"], default="whole",
                        help="whole reads the entire day at once; staged is the earlier two-stage flow")
    parser.add_argument("--allow-codex-day", metavar="YYYY-MM-DD",
                        help="allow Codex to process this one real day and the supplied --context")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):  # The result path contains non-ASCII folder names.
        sys.stdout.reconfigure(encoding="utf-8")
    if not args.demo and args.root is None:
        parser.error("--day requires an explicit --root")
    try:
        folder = run(DEMO_DAY if args.demo else args.day, args.root or Path.cwd() / "LOCAL_ONLY",
                     demo=args.demo, engine=args.engine, context_file=args.context,
                     allow_codex_day=args.allow_codex_day, flow=args.flow,
                     workspace_sources=args.workspace_sources)
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        print(f"Dry run did not finish: {exc}", file=sys.stderr)
        return 1
    print(folder / ("03_review.md" if args.flow == "whole" else "02_review.md"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
