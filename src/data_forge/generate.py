"""Generate clean synthetic tables from a contract."""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field
from typing import Any

from .contract import Column, Contract, ContractError, Table
from .values import Rng, fill_format, format_capacity, semantic_value, to_text

CONSONANTS = "bcdfghklmnprstvz"
VOWELS = "aeiou"


@dataclass
class TableData:
    """One generated table: typed clean rows plus their CSV text."""

    table: Table
    typed: list[dict[str, Any]]
    header: list[str]
    rows: list[list[str]] = field(default_factory=list)
    unsatisfiable: int = 0  # rows where 'after' and min/max/batch could not all hold


def table_rows(table: Table, scale: float) -> int:
    return max(1, round(table.rows * scale))


def generate_clean(contract: Contract, scale: float = 1.0, seed: int | None = None) -> dict[str, TableData]:
    seed = contract.seed if seed is None else seed
    out: dict[str, TableData] = {}
    for name in contract.order():
        out[name] = _generate_table(contract.tables[name], table_rows(contract.tables[name], scale), seed, out)
    return out


def _column_order(table: Table) -> list[Column]:
    ordered: list[Column] = []
    pending = list(table.columns.values())
    while pending:
        progressed = False
        for col in list(pending):
            dep = col.after[1] if col.after and col.after[0] is None else None
            if dep is None or any(c.name == dep for c in ordered):
                ordered.append(col)
                pending.remove(col)
                progressed = True
        if not progressed:
            raise ContractError(f"tables.{table.name}: 'after' between columns forms a loop")
    return ordered


def _generate_table(table: Table, n: int, seed: int, done: dict[str, TableData]) -> TableData:
    rng = Rng(seed, table.name)
    order = _column_order(table)
    nulls = {c.name: set(rng.sample(n, round(c.null_pct * n / 100))) for c in order if c.null_pct}
    seen: dict[str, set] = {c.name: set() for c in order if c.unique}
    for c in order:
        if c.unique and c.format and format_capacity(c.format) < 2 * n:
            raise ContractError(
                f"tables.{table.name}.columns.{c.name}.format: '{c.format}' has {format_capacity(c.format):,}"
                f" possible values, too few for {n:,} unique rows; add # or ?"
            )
    parents: dict[str, list[dict[str, Any]]] = {}
    for c in table.foreign_keys():
        parents[c.name] = done[c.references[0]].typed
    data = TableData(table=table, typed=[], header=list(table.columns))
    for i in range(n):
        row: dict[str, Any] = {}
        parent_rows: dict[str, dict[str, Any]] = {}
        for col in order:
            if col.references:
                parent = rng.choice(parents[col.name])
                parent_rows[col.references[0]] = parent
                row[col.name] = None if i in nulls.get(col.name, ()) else parent[col.references[1]]
                continue
            if i in nulls.get(col.name, ()):
                row[col.name] = None
                continue
            value, ok = _value(col, table, rng, i, row, parent_rows, seen.get(col.name))
            if not ok:
                data.unsatisfiable += 1
            row[col.name] = value
        data.typed.append(row)
    data.rows = [[to_text(r[c.name], c.type, c.decimals) for c in table.columns.values()] for r in data.typed]
    return data


def _value(col: Column, table: Table, rng: Rng, i: int, row: dict, parent_rows: dict, seen: set | None):
    ctype = col.type
    if ctype == "integer" and col.unique:
        return col.start + i, True
    if col.allowed:
        return (rng.weighted(col.allowed, col.weights) if col.weights else rng.choice(col.allowed)), True
    if ctype == "boolean":
        return rng.random() < col.true_pct / 100, True
    if ctype in ("integer", "number"):
        return _number(col, rng), True
    if ctype in ("date", "datetime"):
        return _date(col, table, rng, row, parent_rows)
    return _string(col, rng, seen, table.name), True


def _number(col: Column, rng: Rng) -> float | int:
    lo = -math.inf if col.min is None else col.min
    hi = math.inf if col.max is None else col.max
    if col.distribution == "uniform":
        x = rng.between(col.min, col.max) if col.type == "integer" else rng.uniform(col.min, col.max)
    else:
        for _ in range(50):
            z = rng.gauss()
            x = col.mean + col.sd * z if col.distribution == "normal" else col.median * math.exp(col.sigma * z)
            if lo <= x <= hi:
                break
        x = min(max(x, lo), hi)
    if col.type == "integer":
        return int(round(x))
    return round(x, col.decimals)


def _date(col: Column, table: Table, rng: Rng, row: dict, parent_rows: dict):
    is_dt = col.type == "datetime"

    def norm(v: Any) -> Any:
        if v is None:
            return None
        if is_dt and not isinstance(v, dt.datetime):
            return dt.datetime.combine(v, dt.time())
        if not is_dt and isinstance(v, dt.datetime):
            return v.date()
        return v

    lows, highs = [norm(col.min)], [norm(col.max)]
    if col.after:
        t, c = col.after
        base = norm(row.get(c) if t is None else parent_rows.get(t, {}).get(c))
        if base is not None:
            lows.append(base + dt.timedelta(days=col.within_days[0]))
            highs.append(base + dt.timedelta(days=col.within_days[1]))
    if table.batch and table.batch.column == col.name:
        lows.append(norm(table.batch.start))
        end = table.batch.end
        highs.append(dt.datetime.combine(end, dt.time(23, 59, 59)) if is_dt else end)
    lows = [x for x in lows if x is not None]
    highs = [x for x in highs if x is not None]
    lo, hi = max(lows), min(highs)
    if lo > hi:
        return lo, False
    if is_dt:
        return lo + dt.timedelta(seconds=rng.between(0, int((hi - lo).total_seconds()))), True
    return lo + dt.timedelta(days=rng.between(0, (hi - lo).days)), True


def _string(col: Column, rng: Rng, seen: set | None, table: str) -> str:
    if col.format:
        for _ in range(1000):
            v = fill_format(col.format, rng)
            if seen is None or v not in seen:
                break
        else:
            raise ContractError(f"tables.{table}.columns.{col.name}: ran out of unique values for '{col.format}'")
    elif col.semantic:
        v = semantic_value(col.semantic, rng)
        if seen is not None and v in seen:
            local, domain = v.split("@")
            k = 2
            while f"{local}{k}@{domain}" in seen:
                k += 1
            v = f"{local}{k}@{domain}"
    else:
        v = "".join(rng.choice(CONSONANTS) + rng.choice(VOWELS) for _ in range(rng.between(2, 4)))
    if seen is not None:
        seen.add(v)
    return v
