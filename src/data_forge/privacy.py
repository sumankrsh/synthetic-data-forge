"""Check that no test row copies, or nearly copies, a row from a real sample.

Columns are sorted into roles first: keys (unique ids), references (ids of
other tables), identifiers (names, emails, phone numbers, addresses) and
everything else. Ids are left out of the comparison, because sequences overlap
by chance.

* exact copy: every compared column equals a real row.
* quasi copy: every non-identifier column equals a real row. Masking the name
  and email of a real record leaves this, and it can still point to a person.
* copied identifier: a name, email, phone or address that appears in the real data.
* near copy: closer to one real row than the near-copy threshold (default 0.01),
  by the mean per-column distance: numbers and dates by the gap between their
  ranks in the real data (0 to 1), other values 0 if equal and 1 if not.

The first three fail the check. Near copies are a warning to look at, shown next
to how often real rows are that close to each other: in a table with few columns,
rows are close by chance.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field

from .contract import Contract
from .frame import Frame, column_type, roles, typed_values
from .values import ordinal

MAX_DISTANCE_ROWS = 2000
BASELINE_ROWS = 500


@dataclass
class TablePrivacy:
    table: str
    rows: int
    reference_rows: int
    compared: list[str]
    quasi: list[str]
    exact: list[int] = field(default_factory=list)
    quasi_copies: list[int] = field(default_factory=list)
    identifiers: dict[str, list[str]] = field(default_factory=dict)  # column -> copied values
    near: list[tuple[int, float]] = field(default_factory=list)
    distance_sampled: int = 0
    median_distance: float | None = None
    baseline_near_pct: float | None = None  # share of real rows this close to another real row

    @property
    def near_pct(self) -> float:
        return 100.0 * len(self.near) / self.distance_sampled if self.distance_sampled else 0.0

    @property
    def failed(self) -> bool:
        return bool(self.exact or self.quasi_copies or any(self.identifiers.values()))


@dataclass
class PrivacyResult:
    tables: list[TablePrivacy]
    near_threshold: float

    @property
    def failed(self) -> bool:
        return any(t.failed for t in self.tables)

    def totals(self) -> dict[str, int]:
        return {
            "exact": sum(len(t.exact) for t in self.tables),
            "quasi": sum(len(t.quasi_copies) for t in self.tables),
            "identifiers": sum(len(v) for t in self.tables for v in t.identifiers.values()),
            "near": sum(len(t.near) for t in self.tables),
            "rows": sum(t.rows for t in self.tables),
        }


def check_privacy(
    frames: dict[str, Frame],
    reference: dict[str, Frame],
    contract: Contract | None = None,
    near_threshold: float = 0.01,
) -> PrivacyResult:
    out = []
    for name, frame in frames.items():
        ref = reference.get(name)
        if ref is None:
            continue
        table = contract.tables.get(name) if contract else None
        role = roles(frame, table)
        ref_role = roles(ref, table)
        common = [c for c in frame.header if c in ref.header]
        compared = [
            c for c in common if role[c] not in ("key", "reference") and ref_role[c] not in ("key", "reference")
        ]
        quasi = [c for c in compared if role[c] != "identifier" and ref_role[c] != "identifier"]
        tp = TablePrivacy(name, len(frame.rows), len(ref.rows), compared, quasi)
        if compared:
            ref_full = {_tuple(ref, r, compared) for r in ref.rows}
            ref_quasi = {_tuple(ref, r, quasi) for r in ref.rows} if len(quasi) >= 2 else set()
            for i, r in enumerate(frame.rows, start=1):
                if _tuple(frame, r, compared) in ref_full:
                    tp.exact.append(i)
                elif ref_quasi and _tuple(frame, r, quasi) in ref_quasi:
                    tp.quasi_copies.append(i)
        for c in compared:
            if role[c] == "identifier" or ref_role[c] == "identifier":
                real = {v.strip().lower() for v in ref.column(c) if v.strip()}
                copied = sorted({v for v in frame.column(c) if v.strip() and v.strip().lower() in real})
                if copied:
                    tp.identifiers[c] = copied
        if quasi:
            _near_copies(tp, frame, ref, quasi, table, near_threshold)
        out.append(tp)
    return PrivacyResult(out, near_threshold)


def _tuple(frame: Frame, row: list[str], cols: list[str]) -> tuple:
    idx = [frame.header.index(c) for c in cols]
    return tuple((row[j] if j < len(row) else "").strip().lower() for j in idx)


def _near_copies(tp: TablePrivacy, frame: Frame, ref: Frame, cols: list[str], table, threshold: float) -> None:
    """Distance to the closest reference row, on the quasi columns.

    Numbers and dates are compared by their rank in the reference data (0 to 1), so one
    extreme value doesn't squash every other difference to nothing. Other values count 0
    when equal and 1 when not. A row's distance is the mean over the columns.
    """
    encoders = []
    for c in cols:
        ctype = column_type(ref, c, table)
        if ctype in ("integer", "number", "date", "datetime"):
            ref_sorted = sorted(ordinal(v) for v in typed_values(ref, c, ctype) if v is not None)
            encoders.append((c, ctype, ref_sorted))
        else:
            encoders.append((c, None, None))

    def vectors(f: Frame) -> list[tuple]:
        columns = []
        for c, ctype, ref_sorted in encoders:
            if ctype is None:
                columns.append([v.strip().lower() for v in f.column(c)])
                continue
            n = len(ref_sorted) or 1
            col = []
            for v in typed_values(f, c, ctype):
                if v is None:
                    col.append(None)
                else:
                    x = ordinal(v)
                    col.append((bisect.bisect_left(ref_sorted, x) + bisect.bisect_right(ref_sorted, x)) / (2 * n))
            columns.append(col)
        return list(zip(*columns, strict=True))

    numeric = [ctype is not None for _, ctype, _ in encoders]
    syn = vectors(frame)[:MAX_DISTANCE_ROWS]
    real = vectors(ref)[:MAX_DISTANCE_ROWS]
    already = set(tp.exact) | set(tp.quasi_copies)
    distances = []
    for i, s in enumerate(syn, start=1):
        best = _closest(s, real, numeric)
        distances.append(best)
        if best < threshold and i not in already:
            tp.near.append((i, round(best, 4)))
    tp.distance_sampled = len(syn)
    if distances:
        tp.median_distance = round(sorted(distances)[len(distances) // 2], 4)
    # Baseline: how often a real row is this close to another real row. In a table with
    # few columns, rows are close by chance, and near copies at that rate are not a leak.
    sample = real[:BASELINE_ROWS]
    if len(real) > 1:
        close = sum(1 for k, r in enumerate(sample) if _closest(r, real[:k] + real[k + 1 :], numeric) < threshold)
        tp.baseline_near_pct = round(100.0 * close / len(sample), 1)


def _closest(s: tuple, real: list[tuple], numeric: list[bool]) -> float:
    m = len(numeric)
    best = float(m)
    for r in real:
        d = 0.0
        for k in range(m):
            a, b = s[k], r[k]
            if a is None or b is None:
                d += 0.0 if a is b else 1.0
            elif numeric[k]:
                d += abs(a - b)
            elif a != b:
                d += 1.0
            if d >= best:
                break
        else:
            best = d
            if d == 0:
                break
    return best / m
