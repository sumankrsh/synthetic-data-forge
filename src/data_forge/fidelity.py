"""How closely the generated data matches the contract, and a reference sample.

Two statistics, both between 0 (identical) and 1 (nothing in common):

* Kolmogorov-Smirnov (KS): the largest gap between two cumulative distributions.
  Used for numbers and dates.
* Total variation distance (TVD): half the sum of the differences in category shares.
  Used for categories and true/false columns.

A column's similarity is 1 minus the statistic. The overall score is the mean
similarity of every scored column, times 100.
"""

from __future__ import annotations

import bisect
import math
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from .contract import Column, Contract, Table
from .frame import Frame, column_type, roles, typed_values
from .values import ordinal


@dataclass
class ColumnFit:
    table: str
    column: str
    method: str  # KS, TVD, share, n/a
    statistic: float | None
    note: str = ""

    @property
    def similarity(self) -> float | None:
        return None if self.statistic is None else max(0.0, 1.0 - self.statistic)


@dataclass
class FidelityResult:
    against: str  # "contract" or "reference"
    columns: list[ColumnFit]
    correlations: dict[str, tuple[float, str]]  # table -> (mean abs difference, worst pair)

    @property
    def score(self) -> float | None:
        sims = [c.similarity for c in self.columns if c.similarity is not None]
        return round(100 * sum(sims) / len(sims), 1) if sims else None

    def worst(self, n: int = 3) -> list[ColumnFit]:
        scored = [c for c in self.columns if c.similarity is not None]
        return sorted(scored, key=lambda c: c.similarity)[:n]


def ks_two_sample(a: list[float], b: list[float]) -> float:
    if not a or not b:
        return 1.0
    a, b = sorted(a), sorted(b)
    gap = 0.0
    for x in set(a) | set(b):
        fa = bisect.bisect_right(a, x) / len(a)
        fb = bisect.bisect_right(b, x) / len(b)
        gap = max(gap, abs(fa - fb))
    return gap


def ks_one_sample(values: list[float], cdf: Callable[[float], float]) -> float:
    if not values:
        return 1.0
    xs = sorted(values)
    n = len(xs)
    gap = 0.0
    i = 0
    while i < n:
        j = i
        while j + 1 < n and xs[j + 1] == xs[i]:
            j += 1
        f = cdf(xs[i])
        gap = max(gap, abs(f - i / n), abs((j + 1) / n - f))
        i = j + 1
    return gap


def tvd(a: list, b_shares: dict) -> float:
    if not a:
        return 1.0
    counts = Counter(a)
    keys = set(counts) | set(b_shares)
    return 0.5 * sum(abs(counts.get(k, 0) / len(a) - b_shares.get(k, 0.0)) for k in keys)


def shares(values: list) -> dict:
    c = Counter(values)
    return {k: v / len(values) for k, v in c.items()} if values else {}


def _phi(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def contract_cdf(col: Column) -> Callable[[float], float] | None:
    """The cumulative distribution the contract asks for, truncated to min and max."""
    lo = None if col.min is None else ordinal(col.min)
    hi = None if col.max is None else ordinal(col.max)
    if col.distribution == "normal":
        base = lambda x: _phi((x - col.mean) / col.sd)  # noqa: E731
    elif col.distribution == "lognormal":
        base = lambda x: _phi((math.log(x) - math.log(col.median)) / col.sigma) if x > 0 else 0.0  # noqa: E731
    elif lo is not None and hi is not None and hi > lo:
        if col.type == "integer":
            lo, hi = lo - 0.5, hi + 0.5
        width = hi - lo
        return lambda x: min(1.0, max(0.0, (x - lo) / width))
    else:
        return None
    flo = base(lo) if lo is not None else 0.0
    fhi = base(hi) if hi is not None else 1.0
    if fhi - flo <= 1e-12:
        return None
    return lambda x: min(1.0, max(0.0, (base(x) - flo) / (fhi - flo)))


def against_contract(frames: dict[str, Frame], contract: Contract, skip: dict[str, set[int]]) -> FidelityResult:
    fits: list[ColumnFit] = []
    for name in contract.order():
        table, frame = contract.tables[name], frames.get(name)
        if frame is None:
            continue
        skipped = skip.get(name, set())
        clean = Frame(name, frame.header, [r for i, r in enumerate(frame.rows, 1) if i not in skipped])
        for col in table.columns.values():
            if col.name not in clean.header:
                continue
            fits.append(_fit_contract(table, col, clean))
    return FidelityResult("contract", fits, {})


def _fit_contract(table: Table, col: Column, frame: Frame) -> ColumnFit:
    raw = frame.column(col.name)
    values = [v for v in typed_values(frame, col.name, col.type) if v is not None]
    null_share = 100 * sum(1 for v in raw if v == "") / max(1, len(raw))
    note = f"empty {null_share:.1f}% (asked {col.null_pct:g}%)" if col.null_pct or null_share else ""
    if col.unique or col.references:
        return ColumnFit(table.name, col.name, "n/a", None, "key" if col.unique else "reference")
    if col.allowed:
        w = col.weights or [1.0] * len(col.allowed)
        target = {a: x / sum(w) for a, x in zip(col.allowed, w, strict=True)}
        return ColumnFit(table.name, col.name, "TVD", tvd(values, target), note)
    if col.type == "boolean":
        share = sum(values) / len(values) if values else 0.0
        return ColumnFit(table.name, col.name, "share", abs(share - col.true_pct / 100), note)
    if col.type in ("integer", "number", "date", "datetime"):
        if col.after or (table.batch and table.batch.column == col.name):
            return ColumnFit(table.name, col.name, "n/a", None, "shaped by 'after' or the batch window")
        cdf = contract_cdf(col)
        if cdf is None:
            return ColumnFit(table.name, col.name, "n/a", None, "no distribution to compare")
        return ColumnFit(table.name, col.name, "KS", ks_one_sample([ordinal(v) for v in values], cdf), note)
    return ColumnFit(table.name, col.name, "n/a", None, "made-up identity values" if col.semantic else "text")


def against_reference(
    frames: dict[str, Frame], reference: dict[str, Frame], contract: Contract | None, skip: dict[str, set[int]]
) -> FidelityResult:
    fits: list[ColumnFit] = []
    corr: dict[str, tuple[float, str]] = {}
    for name, frame in frames.items():
        ref = reference.get(name)
        if ref is None:
            continue
        table = contract.tables.get(name) if contract else None
        skipped = skip.get(name, set())
        frame = Frame(name, frame.header, [r for i, r in enumerate(frame.rows, 1) if i not in skipped])
        role = roles(frame, table)
        numeric_cols = []
        for col in frame.header:
            if col not in ref.header:
                continue
            if role[col] != "value":
                continue
            ctype = column_type(frame, col, table)
            a = typed_values(frame, col, ctype)
            b = typed_values(ref, col, ctype)
            na = 100 * sum(v is None for v in a) / max(1, len(a))
            nb = 100 * sum(v is None for v in b) / max(1, len(b))
            note = f"empty {na:.1f}% vs {nb:.1f}%" if na or nb else ""
            a = [v for v in a if v is not None]
            b = [v for v in b if v is not None]
            if ctype in ("integer", "number", "date", "datetime"):
                fits.append(
                    ColumnFit(name, col, "KS", ks_two_sample([ordinal(v) for v in a], [ordinal(v) for v in b]), note)
                )
                numeric_cols.append((col, ctype))
            elif ctype == "boolean" or len(set(b)) <= 50:
                fits.append(ColumnFit(name, col, "TVD", tvd(a, shares(b)), note))
            else:
                fits.append(ColumnFit(name, col, "n/a", None, "free text with many values"))
        if table is not None and contract is not None:
            for fk in table.foreign_keys():
                fits.append(_children_fit(name, fk, frame, ref, frames, reference))
        if len(numeric_cols) >= 2:
            corr[name] = _correlation_gap(frame, ref, numeric_cols)
    return FidelityResult("reference", fits, corr)


def _children_fit(name: str, fk: Column, frame: Frame, ref: Frame, frames: dict, reference: dict) -> ColumnFit:
    ptable, pcol = fk.references
    label = f"{fk.name} (rows per {ptable} row)"
    if ptable not in frames or ptable not in reference or fk.name not in ref.header:
        return ColumnFit(name, label, "n/a", None, "parent table missing")

    def per_parent(child: Frame, parent: Frame) -> list[float]:
        counts = Counter(child.column(fk.name))
        return [float(counts.get(k, 0)) for k in parent.column(pcol)] if pcol in parent.header else []

    return ColumnFit(
        name, label, "KS", ks_two_sample(per_parent(frame, frames[ptable]), per_parent(ref, reference[ptable]))
    )


def pearson(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    if n < 3:
        return 0.0
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    return sxy / math.sqrt(sxx * syy) if sxx > 0 and syy > 0 else 0.0


def _correlation_gap(frame: Frame, ref: Frame, cols: list[tuple[str, str]]) -> tuple[float, str]:
    def pairs(f: Frame) -> dict[tuple[str, str], float]:
        vals = {c: typed_values(f, c, t) for c, t in cols}
        out = {}
        for i, (c1, _) in enumerate(cols):
            for c2, _ in cols[i + 1 :]:
                both = [
                    (ordinal(x), ordinal(y))
                    for x, y in zip(vals[c1], vals[c2], strict=True)
                    if x is not None and y is not None
                ]
                out[(c1, c2)] = pearson([p[0] for p in both], [p[1] for p in both])
        return out

    a, b = pairs(frame), pairs(ref)
    diffs = {k: abs(a[k] - b[k]) for k in a}
    worst = max(diffs, key=diffs.get)
    detail = f"{worst[0]} and {worst[1]}: {a[worst]:+.2f} here, {b[worst]:+.2f} in the reference"
    return round(sum(diffs.values()) / len(diffs), 3), detail
