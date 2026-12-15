"""Read the records named in a source list from a workspace folder. Read-only.

The list is the whole permission: only the files it names are opened, each must lie inside
the workspace it names, and only the selected part of each file is returned. The night run
has no other way to see the workspace.

    {"workspace": "D:/example/workspace",
     "max_chars": 9000,
     "sources": [
       {"id": "card", "label": "Project card", "path": "projects/timer/card.md"},
       {"id": "memory", "label": "Notes that mention the timer", "path": "MEMORY.md", "keep_lines": "timer"},
       {"id": "task", "label": "Task progress", "path": "board/T1.md", "until": "^## "}]}

`keep_lines` keeps the lines a regular expression matches. `until` stops before the first
line it matches. A source longer than `max_chars` is cut and says so.
"""
import json
import re
from pathlib import Path

DEFAULT_MAX_CHARS = 9000


def select(text, keep_lines=None, until=None, max_chars=DEFAULT_MAX_CHARS):
    lines = text.splitlines()
    if until:
        stop = re.compile(until)
        lines = lines[:next((n for n, line in enumerate(lines) if stop.search(line)), len(lines))]
    if keep_lines:
        keep = re.compile(keep_lines, re.I)
        lines = [line for line in lines if keep.search(line)]
    chosen = "\n".join(line.rstrip() for line in lines).strip()
    if len(chosen) > max_chars:
        chosen = chosen[:max_chars].rstrip() + "\n（此处截断，原文更长）"
    return chosen


def load(source_list):
    """Return id/text records in the shape the dry run accepts as background context."""
    spec = json.loads(Path(source_list).read_text(encoding="utf-8-sig"))
    if not isinstance(spec, dict) or not isinstance(spec.get("sources"), list) \
            or not isinstance(spec.get("workspace"), str):
        raise ValueError("The source list needs a workspace path and a sources array.")
    workspace = Path(spec["workspace"]).resolve()
    if not workspace.is_dir():
        raise ValueError("The workspace in the source list is not a directory on this computer.")
    limit = spec.get("max_chars", DEFAULT_MAX_CHARS)
    if type(limit) is not int or limit < 1:
        raise ValueError("max_chars must be a positive whole number.")
    records, seen = [], set()
    for source in spec["sources"]:
        if not isinstance(source, dict) or not {"id", "path"} <= source.keys() <= \
                {"id", "label", "path", "keep_lines", "until"}:
            raise ValueError("Each source needs an id and a path; label, keep_lines and until are optional.")
        key, relative = source["id"], source["path"]
        if not isinstance(key, str) or not key.strip() or key in seen or not isinstance(relative, str):
            raise ValueError("Source ids must be distinct, non-empty text.")
        seen.add(key)
        path = (workspace / relative).resolve()
        if not path.is_relative_to(workspace) or not path.is_file():
            raise ValueError(f"Source {key} is missing or lies outside the workspace.")
        chosen = select(path.read_text(encoding="utf-8-sig"), source.get("keep_lines"),
                        source.get("until"), limit)
        if chosen:  # A filter that matches nothing contributes nothing, not an empty record.
            label = source.get("label") or relative
            records.append({"id": key, "text": f"{label}。读取自工作区文件，可能已经过时。\n{chosen}"})
    return records
