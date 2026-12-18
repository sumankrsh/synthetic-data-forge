"""Read CSV folders and work out what each column is for."""

from __future__ import annotations

import csv
import datetime as dt
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .contract import Table
from .values import parse

SKIP_FILES = {"defects.csv"}
IDENTIFIER_NAME = re.compile(r"(^|_)(name|first_name|last_name|surname|email|e_mail|phone|mobile|address|street)($|_)")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class DataError(RuntimeError):
    pass


@dataclass
class Frame:
    name: str
    header: list[str]
    rows: list[list[str]]

    def column(self, name: str) -> list[str]:
        j = self.header.index(name)
        return [r[j] if j < len(r) else "" for r in self.rows]


def read_csv(path: Path) -> Frame:
    try:
        with path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.reader(fh)
            header = next(reader, None)
            if header is None:
                raise DataError(f"{path} is empty")
            rows = [r for r in reader if r]
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise DataError(f"can't read {path}: {exc}") from exc
    return Frame(path.stem, [h.strip() for h in header], rows)


def read_folder(path: str | Path) -> dict[str, Frame]:
    path = Path(path)
    if path.is_file() and path.suffix.lower() == ".csv":
        f = read_csv(path)
        return {f.name: f}
    if not path.is_dir():
        raise DataError(f"{path} is not a folder of CSV files")
    frames = {p.stem: read_csv(p) for p in sorted(path.glob("*.csv")) if p.name not in SKIP_FILES}
    if not frames:
        raise DataError(f"no CSV files in {path}")
    return frames


def infer_type(values: list[str]) -> str:
    filled = [v for v in values if v != ""][:500]
    if not filled:
        return "string"
    for ctype in ("integer", "number", "date", "datetime", "boolean"):
        try:
            for v in filled:
                parse(v, ctype)
        except ValueError:
            continue
        if ctype == "datetime" and all(len(v) == 10 for v in filled):
            continue
        return ctype
    return "string"


def column_type(frame: Frame, col: str, table: Table | None) -> str:
    if table is not None and col in table.columns:
        return table.columns[col].type
    return infer_type(frame.column(col))


def typed_values(frame: Frame, col: str, ctype: str) -> list[Any]:
    """Values parsed as ctype; empty or unparseable values become None."""
    out = []
    for v in frame.column(col):
        try:
            out.append(parse(v, ctype))
        except ValueError:
            out.append(None)
    return out


def roles(frame: Frame, table: Table | None) -> dict[str, str]:
    """key, reference, identifier or value, from the contract when there is one."""
    out = {}
    for col in frame.header:
        spec = table.columns.get(col) if table is not None else None
        if spec is not None:
            if spec.identifying:
                out[col] = "identifier"
            elif spec.unique:
                out[col] = "key"
            elif spec.references:
                out[col] = "reference"
            else:
                out[col] = "value"
            continue
        values = frame.column(col)
        filled = [v for v in values if v]
        if col == "id" or col.endswith("_id") or col.endswith("_key"):
            out[col] = "key" if filled and len(set(filled)) == len(filled) else "reference"
        elif IDENTIFIER_NAME.search(col.lower()) or (filled and sum(bool(EMAIL.match(v)) for v in filled[:50]) > 25):
            out[col] = "identifier"
        else:
            out[col] = "value"
    return out


def as_date(v: Any) -> dt.date | None:
    if isinstance(v, dt.datetime):
        return v.date()
    return v if isinstance(v, dt.date) else None
