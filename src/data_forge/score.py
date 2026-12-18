"""Score a pipeline's rejected rows against the answer key."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

from .forge import read_answer_key

DRIFT = "schema_drift"


class CaughtFileError(RuntimeError):
    pass


@dataclass
class KindScore:
    kind: str
    planted: int = 0
    caught: int = 0

    @property
    def missed(self) -> int:
        return self.planted - self.caught


@dataclass
class ScoreResult:
    kinds: dict[str, KindScore]
    missed: list[dict[str, str]] = field(default_factory=list)
    false_alarms: list[tuple[str, str]] = field(default_factory=list)

    @property
    def planted(self) -> int:
        return sum(k.planted for k in self.kinds.values())

    @property
    def caught(self) -> int:
        return sum(k.caught for k in self.kinds.values())

    @property
    def recall(self) -> float:
        return 100.0 * self.caught / self.planted if self.planted else 100.0


def read_caught(path: str | Path) -> list[dict[str, str]]:
    path = Path(path)
    try:
        with path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            rows = list(reader)
            fields = set(reader.fieldnames or [])
    except (OSError, UnicodeDecodeError) as exc:
        raise CaughtFileError(f"can't read {path}: {exc}") from exc
    if not {"table", "row"} <= fields:
        raise CaughtFileError(f"{path} needs 'table' and 'row' columns (and 'column' for schema problems)")
    return rows


def score(folder: str | Path, caught_path: str | Path) -> ScoreResult:
    key = read_answer_key(folder)
    caught = read_caught(caught_path)
    caught_rows = {(c["table"].strip(), c["row"].strip()) for c in caught if c.get("row", "").strip()}
    caught_schema = {
        (c["table"].strip(), (c.get("column") or "").strip()) for c in caught if not c.get("row", "").strip()
    }
    kinds: dict[str, KindScore] = {}
    defect_rows = set()
    result = ScoreResult(kinds)
    for d in key:
        ks = kinds.setdefault(d["kind"], KindScore(d["kind"]))
        ks.planted += 1
        if d["kind"] == DRIFT:
            names = {d["column"]}
            if d["planted"].startswith("renamed to"):
                names.add(d["original"])
            hit = any((d["table"], n) in caught_schema for n in names)
        else:
            defect_rows.add((d["table"], d["row"]))
            hit = (d["table"], d["row"]) in caught_rows
        if hit:
            ks.caught += 1
        else:
            result.missed.append(d)
    result.false_alarms = sorted(caught_rows - defect_rows, key=lambda t: (t[0], int(t[1]) if t[1].isdigit() else 0))
    return result
