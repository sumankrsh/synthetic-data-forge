"""Check rows against the contract.

Used two ways: to confirm that the clean rows the tool generated meet the contract
(the answer should be zero problems), and to confirm that every planted defect
really breaks it.
"""

from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from dataclasses import dataclass

from .contract import Contract
from .frame import Frame
from .values import parse


@dataclass
class Violation:
    table: str
    row: int | None  # 1-based data row; None for whole-file problems
    column: str
    rule: str
    detail: str


def check_frames(
    frames: dict[str, Frame], contract: Contract, skip: dict[str, set[int]] | None = None
) -> list[Violation]:
    """Check every row except those listed in skip (table -> row numbers)."""
    skip = skip or {}
    out: list[Violation] = []
    keys: dict[tuple[str, str], set[str]] = {}
    for name in contract.order():
        frame = frames.get(name)
        table = contract.tables[name]
        if frame is None:
            out.append(Violation(name, None, "", "file", f"{name}.csv is missing"))
            continue
        missing = [c for c in table.columns if c not in frame.header]
        extra = [c for c in frame.header if c not in table.columns]
        for c in missing:
            out.append(Violation(name, None, c, "schema", "column missing"))
        for c in extra:
            out.append(Violation(name, None, c, "schema", "column not in the contract"))
        skipped = skip.get(name, set())
        idx = {c: frame.header.index(c) for c in table.columns if c in frame.header}
        seen_keys: dict[str, set[str]] = {c.name: set() for c in table.columns.values() if c.unique}
        nulls: Counter[str] = Counter()
        checked = 0
        for i, raw in enumerate(frame.rows, start=1):
            if i in skipped:
                continue
            checked += 1
            for cname, j in idx.items():
                col = table.columns[cname]
                text = raw[j] if j < len(raw) else ""
                if text == "":
                    nulls[cname] += 1
                    if col.required:
                        out.append(Violation(name, i, cname, "required", "empty"))
                    continue
                try:
                    value = parse(text, col.type)
                except ValueError:
                    out.append(Violation(name, i, cname, "type", f"'{text}' is not a {col.type}"))
                    continue
                if col.min is not None and value < col.min:
                    out.append(Violation(name, i, cname, "range", f"{text} is below {col.min}"))
                if col.max is not None and value > col.max:
                    out.append(Violation(name, i, cname, "range", f"{text} is above {col.max}"))
                if col.allowed and value not in col.allowed:
                    out.append(Violation(name, i, cname, "allowed", f"'{text}' is not allowed"))
                if col.pattern and not re.fullmatch(col.pattern, text):
                    out.append(Violation(name, i, cname, "pattern", f"'{text}' does not match"))
                if col.format and not _matches_format(text, col.format):
                    out.append(Violation(name, i, cname, "format", f"'{text}' does not match {col.format}"))
                if col.semantic == "email" and "@" not in text:
                    out.append(Violation(name, i, cname, "format", f"'{text}' is not an email address"))
                if col.unique:
                    if text in seen_keys[cname]:
                        out.append(Violation(name, i, cname, "unique", f"{text} appears more than once"))
                    seen_keys[cname].add(text)
                if col.references:
                    parent = keys.get(col.references)
                    if parent is not None and text not in parent:
                        out.append(
                            Violation(name, i, cname, "reference", f"{text} is not in {'.'.join(col.references)}")
                        )
                if table.batch and table.batch.column == cname:
                    day = value.date() if isinstance(value, dt.datetime) else value
                    if not table.batch.start <= day <= table.batch.end:
                        out.append(Violation(name, i, cname, "batch", f"{text} is outside the batch window"))
        for cname, cnt in nulls.items():
            col = table.columns[cname]
            if col.max_null_pct is not None and checked and 100 * cnt / checked > col.max_null_pct:
                out.append(Violation(name, None, cname, "max_null_pct", f"{100 * cnt / checked:.1f}% empty"))
        for c in seen_keys:
            # References may point at any delivered row, including rows skipped above.
            keys[(name, c)] = set(frame.column(c)) if c in frame.header else set()
    return out


def _matches_format(text: str, fmt: str) -> bool:
    if len(text) != len(fmt):
        return False
    for ch, f in zip(text, fmt, strict=True):
        if f == "#" and not ch.isdigit():
            return False
        if f == "?" and not ("A" <= ch <= "Z"):
            return False
        if f not in "#?" and ch != f:
            return False
    return True
