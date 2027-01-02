"""Markdown relation parser and editor for Basic Memory notes."""

from __future__ import annotations

import re

RELATION_TYPE_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
RELATION_LINE_RE = re.compile(
    r"^\s*-\s+([a-z][a-z0-9_]{0,39})\s+\[\[([^\[\]\r\n]+)\]\](?:\s+\(([^)\r\n]+)\))?\s*$"
)
RELATIONS_HEADING_RE = re.compile(r"^##\s+relations\s*$", re.IGNORECASE)
H2_HEADING_RE = re.compile(r"^##\s+")
FENCE_RE = re.compile(r"^\s*(```|~~~)")


def _iter_body_lines(lines: list[str]):
    """Yield (index, line) skipping YAML frontmatter and fenced code blocks."""
    i = 0
    n = len(lines)
    if n >= 2 and lines[0].strip() == "---":
        for j in range(1, n):
            if lines[j].strip() == "---":
                i = j + 1
                break
    in_fence = False
    while i < n:
        line = lines[i]
        if FENCE_RE.match(line):
            in_fence = not in_fence
            i += 1
            continue
        if not in_fence:
            yield i, line
        i += 1


def sanitize_target(target: str) -> str:
    cleaned = re.sub(r"[\r\n\[\]]+", " ", target).strip()
    if not cleaned:
        raise ValueError("关联目标不能为空")
    return cleaned


def sanitize_context(context: str | None) -> str | None:
    if not context:
        return None
    cleaned = re.sub(r"[\r\n()]+", " ", context).strip()
    return cleaned[:120] or None


def parse_relations(content: str) -> list[dict]:
    """Parse outgoing Basic Memory relation lines from note Markdown."""
    lines = content.splitlines()
    found: list[dict] = []
    for idx, line in _iter_body_lines(lines):
        m = RELATION_LINE_RE.match(line)
        if m:
            found.append(
                {
                    "relation_type": m.group(1),
                    "target": m.group(2).strip(),
                    "context": (m.group(3) or "").strip() or None,
                    "line_index": idx,
                }
            )
    return found


def add_relation_line(
    content: str,
    relation_type: str,
    target: str,
    context: str | None = None,
) -> tuple[str, bool]:
    """Insert a Basic Memory relation line under `## Relations`, deduplicating first."""
    if not RELATION_TYPE_RE.match(relation_type):
        raise ValueError("关系类型只能包含小写字母、数字和下划线")
    clean_target = sanitize_target(target)
    clean_ctx = sanitize_context(context)

    existing = parse_relations(content)
    for rel in existing:
        if (
            rel["relation_type"] == relation_type
            and rel["target"].lower() == clean_target.lower()
        ):
            return content, False

    new_line = (
        f"- {relation_type} [[{clean_target}]] ({clean_ctx})"
        if clean_ctx
        else f"- {relation_type} [[{clean_target}]]"
    )

    lines = content.splitlines()
    rel_heading_idx: int | None = None
    next_h2_idx: int | None = None

    for idx, line in _iter_body_lines(lines):
        if rel_heading_idx is None:
            if RELATIONS_HEADING_RE.match(line.strip()):
                rel_heading_idx = idx
        elif H2_HEADING_RE.match(line.strip()):
            next_h2_idx = idx
            break

    if rel_heading_idx is not None:
        end_idx = next_h2_idx if next_h2_idx is not None else len(lines)
        # Insert after the last non-empty line inside the Relations section
        insert_at = end_idx
        while insert_at > rel_heading_idx + 1 and not lines[insert_at - 1].strip():
            insert_at -= 1
        lines.insert(insert_at, new_line)
        return "\n".join(lines).rstrip("\n") + "\n", True

    base = content.rstrip("\n")
    sep = "\n\n" if base else ""
    return f"{base}{sep}## Relations\n\n{new_line}\n", True


def remove_relation_line(
    content: str,
    relation_type: str,
    target: str,
) -> tuple[str, bool]:
    """Remove a matching Basic Memory relation line from note Markdown."""
    clean_target = target.strip().lower()
    lines = content.splitlines()
    target_idx: int | None = None
    for rel in parse_relations(content):
        if (
            rel["relation_type"] == relation_type
            and rel["target"].lower() == clean_target
        ):
            target_idx = rel["line_index"]
            break
    if target_idx is None:
        return content, False
    del lines[target_idx]
    return "\n".join(lines).rstrip("\n") + "\n", True
