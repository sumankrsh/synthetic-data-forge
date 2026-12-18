"""Plant known defects into generated tables and record every one in an answer key."""

from __future__ import annotations

import datetime as dt
from dataclasses import asdict, dataclass

from .contract import DEFECT_KINDS, Column, Contract, Table
from .generate import TableData
from .values import Rng, fill_format, parse, to_text

DESCRIPTIONS = {
    "missing_required": "A required value is empty",
    "out_of_range": "A number or date outside the contract's min and max",
    "not_allowed": "A category value the contract does not allow: other casing, a typo, N/A or unknown",
    "bad_format": "A value in the wrong format (date as dd/mm/yyyy, email without @, number with a comma)",
    "duplicate_key": "The same record delivered twice: a full copy of another row, key included",
    "orphan_reference": "A reference to a parent row that does not exist",
    "late_record": "A record dated before the batch window it arrived in",
    "schema_drift": "The file's columns changed: renamed, added, dropped, or written as a different type",
}


@dataclass
class Defect:
    file: str
    table: str
    row: int | None  # 1-based data row in the file; None for file-level drift
    kind: str
    column: str
    key: str
    original: str
    planted: str

    def as_dict(self) -> dict:
        d = asdict(self)
        d["row"] = "" if self.row is None else self.row
        return d


def applicable_columns(table: Table, kind: str) -> list[Column]:
    cols = [c for c in table.columns.values() if not c.unique]
    batch_col = table.batch.column if table.batch else None
    if kind == "missing_required":
        return [c for c in cols if c.required and not c.references]
    if kind == "out_of_range":
        return [
            c
            for c in cols
            if c.type in ("integer", "number", "date", "datetime")
            and (c.min is not None or c.max is not None)
            and not c.allowed
            and c.name != batch_col
        ]
    if kind == "not_allowed":
        return [c for c in cols if c.allowed and c.type == "string"]
    if kind == "bad_format":
        return [
            c
            for c in cols
            if not c.references and (c.type in ("date", "datetime", "number") or c.semantic == "email" or c.format)
        ]
    if kind == "orphan_reference":
        return [c for c in cols if c.references]
    if kind == "late_record":
        return [table.columns[batch_col]] if batch_col else []
    if kind == "duplicate_key":
        return [table.columns[table.key]] if table.key else []
    return []


def planned_counts(table: Table, n_rows: int, rate: float) -> dict[str, int]:
    counts = {}
    for kind in DEFECT_KINDS:
        if not applicable_columns(table, kind):
            continue
        counts[kind] = table.defects.get(kind, max(1, round(rate * n_rows)) if rate > 0 else 0)
    return counts


def plant(data: TableData, contract: Contract, all_data: dict[str, TableData], seed: int) -> list[Defect]:
    """Mutate data.rows in place. Each defect goes on its own row, never on a key column."""
    table = data.table
    rng = Rng(seed, f"defects:{table.name}")
    counts = planned_counts(table, len(data.rows), contract.defect_rate)
    n = len(data.rows)
    total = sum(counts.values())
    if total > n // 2:
        scale = (n // 2) / total
        counts = {k: int(v * scale) for k, v in counts.items()}
    picks = rng.sample(n, sum(counts.values()))
    key_idx = data.header.index(table.key) if table.key else None
    # (row index in the clean rows, kind, column, original, planted)
    planted: list[tuple[int, str, str, str, str]] = []
    duplicates: list[int] = []
    pos = 0
    for kind in DEFECT_KINDS:
        for _ in range(counts.get(kind, 0)):
            i = picks[pos]
            pos += 1
            if kind == "duplicate_key":
                duplicates.append(i)
                continue
            col = rng.choice(applicable_columns(table, kind))
            j = data.header.index(col.name)
            original = data.rows[i][j]
            value = _mutate(kind, col, table, original, rng, all_data)
            data.rows[i][j] = value
            planted.append((i, kind, col.name, original, value))
    # Insert duplicate rows after their source, then number every row as it will appear in the file.
    rows = [(r, None) for r in data.rows]
    for src in duplicates:
        copy = list(data.rows[src])
        at = rng.between(src + 1, len(rows))
        rows.insert(at, (copy, src))
    final_index = {}
    dup_rows = []
    for pos_in_file, (row, src) in enumerate(rows, start=1):
        if src is None:
            final_index[id(row)] = pos_in_file
        else:
            dup_rows.append((pos_in_file, row, src))
    file = f"{table.name}.csv"
    defects = []
    for i, kind, column, original, value in planted:
        row = data.rows[i]
        key = row[key_idx] if key_idx is not None else ""
        defects.append(Defect(file, table.name, final_index[id(row)], kind, column, key, original, value))
    for pos_in_file, row, src in dup_rows:
        key = row[key_idx] if key_idx is not None else ""
        original_row = final_index[id(data.rows[src])]
        defects.append(
            Defect(file, table.name, pos_in_file, "duplicate_key", table.key or "", key, f"row {original_row}", key)
        )
    data.rows = [r for r, _ in rows]
    defects.sort(key=lambda d: d.row or 0)
    return defects


def _mutate(kind: str, col: Column, table: Table, original: str, rng: Rng, all_data: dict[str, TableData]) -> str:
    if kind == "missing_required":
        return ""
    if kind == "out_of_range":
        return _out_of_range(col, original, rng)
    if kind == "not_allowed":
        base = original or str(col.allowed[0])
        cut = 1 + rng.below(max(1, len(base) - 2))
        typo = base[:cut] + base[cut + 1 :]
        variants = [base.replace("_", " ").title(), base.upper(), typo, "N/A", "unknown"]
        start = rng.below(len(variants))
        for k in range(len(variants)):
            candidate = variants[(start + k) % len(variants)]
            if candidate and candidate not in col.allowed:
                return candidate
        return base + "?"
    if kind == "bad_format":
        return _bad_format(col, original, rng)
    if kind == "orphan_reference":
        ptable, pcol = col.references
        existing = {r[all_data[ptable].header.index(pcol)] for r in all_data[ptable].rows}
        parent_col = all_data[ptable].table.columns[pcol]
        for k in range(1000):
            if parent_col.type == "integer":
                candidate = str(max(int(v) for v in existing if v) + 1000 + rng.below(9000))
            elif parent_col.format:
                candidate = fill_format(parent_col.format, rng)
            else:
                candidate = f"{original or 'missing'}-{k}"
            if candidate not in existing:
                return candidate
        return original + "-orphan"
    if kind == "late_record":
        value = parse(original, col.type) if original else None
        late = table.batch.start - dt.timedelta(days=rng.between(20, 400))
        if col.type == "datetime":
            t = value.time() if isinstance(value, dt.datetime) else dt.time(9)
            late = dt.datetime.combine(late, t)
        return to_text(late, col.type)
    raise ValueError(kind)


def _out_of_range(col: Column, original: str, rng: Rng) -> str:
    above = col.max is not None and (col.min is None or rng.random() < 0.6)
    if col.type in ("date", "datetime"):
        days = dt.timedelta(days=rng.between(30, 900))
        value = col.max + days if above else col.min - days
        return to_text(value, col.type)
    span = (col.max - col.min) if (col.min is not None and col.max is not None) else max(abs(col.max or col.min), 1)
    if above:
        value = col.max + span * rng.uniform(0.2, 2.0) + 1
    else:
        value = col.min - span * rng.uniform(0.05, 0.5) - 1
    if col.type == "integer":
        return str(int(round(value)))
    return to_text(value, col.type, col.decimals)


def _bad_format(col: Column, original: str, rng: Rng) -> str:
    if not original:
        original = "0" if col.type == "number" else "x"
    if col.type == "date":
        d = dt.date.fromisoformat(original)
        return d.strftime("%d/%m/%Y")
    if col.type == "datetime":
        d = dt.datetime.fromisoformat(original)
        return d.strftime("%d/%m/%Y %H:%M")
    if col.type == "number":
        value = float(original)
        if abs(value) < 1000:
            return f"£{value:.{col.decimals}f}"
        return f"{value:,.{col.decimals}f}"
    if col.semantic == "email" and "@" in original:
        return original.replace("@", " at ")
    if col.format:
        return original.lower().replace("-", "") + " "
    return original + "?"


def drift_file(data: TableData, changes: dict, seed: int) -> tuple[list[str], list[list[str]], list[Defect]]:
    """Next delivery of a table with its schema changed, and a record of each change.

    Call it before planting row defects, so the drifted file has only the schema changes."""
    table = data.table
    rng = Rng(seed, f"drift:{table.name}")
    header = list(data.header)
    typed = data.typed
    rows = [list(r) for r in data.rows]
    file = f"drift/{table.name}.csv"
    found: list[Defect] = []
    for c in changes["retype"]:
        col = table.columns[c]
        j = header.index(c)
        for r, t in zip(rows, typed, strict=False):
            v = t.get(c)
            if v is None:
                continue
            if col.type == "number":
                r[j] = f"{v:,.{col.decimals}f}"
            elif col.type == "integer":
                r[j] = f"{v:.1f}"
            elif col.type == "date":
                r[j] = v.strftime("%d/%m/%Y")
            elif col.type == "datetime":
                r[j] = v.strftime("%d/%m/%Y %H:%M")
            elif col.type == "boolean":
                r[j] = "Y" if v else "N"
        example = next((r[j] for r in rows if r[j]), "")
        found.append(
            Defect(
                file,
                table.name,
                None,
                "schema_drift",
                c,
                "",
                f"{col.type} as in the contract",
                f"retyped, e.g. {example}",
            )
        )
    for c in changes["drop"]:
        j = header.index(c)
        header.pop(j)
        for r in rows:
            r.pop(j)
        found.append(Defect(file, table.name, None, "schema_drift", c, "", "column present", "column dropped"))
    for old, new in changes["rename"].items():
        if old in header:
            header[header.index(old)] = new
        found.append(Defect(file, table.name, None, "schema_drift", new, "", old, f"renamed to {new}"))
    for c in changes["add"]:
        header.append(c)
        for r in rows:
            r.append(fill_format("??-###", rng))
        found.append(Defect(file, table.name, None, "schema_drift", c, "", "", "new column"))
    return header, rows, found
