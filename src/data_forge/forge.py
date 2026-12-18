"""Run a generation end to end and write the output folder."""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .contract import Contract
from .defects import Defect, drift_file, plant
from .generate import TableData, generate_clean

ANSWER_KEY = "defects.csv"
MANIFEST = "manifest.json"
KEY_FIELDS = ["file", "table", "row", "kind", "column", "key", "original", "planted"]


class OutputError(RuntimeError):
    pass


@dataclass
class ForgeResult:
    out: Path
    seed: int
    tables: dict[str, TableData]
    defects: list[Defect] = field(default_factory=list)
    drift: list[Defect] = field(default_factory=list)
    files: dict[str, str] = field(default_factory=dict)  # relative path -> sha256

    @property
    def row_defects(self) -> list[Defect]:
        return [d for d in self.defects if d.row is not None]


def forge(
    contract: Contract,
    out: str | Path,
    *,
    seed: int | None = None,
    scale: float = 1.0,
    defects: bool = True,
    force: bool = False,
) -> ForgeResult:
    out = Path(out)
    _prepare(out, force)
    seed = contract.seed if seed is None else seed
    tables = generate_clean(contract, scale=scale, seed=seed)
    result = ForgeResult(out=out, seed=seed, tables=tables)
    drifted = {}
    if defects:
        for name, changes in contract.drift.items():
            drifted[name] = drift_file(tables[name], changes, seed)
        for name in contract.order():
            result.defects.extend(plant(tables[name], contract, tables, seed))
    for name in contract.order():
        data = tables[name]
        result.files[f"{name}.csv"] = _write_csv(out / f"{name}.csv", data.header, data.rows)
    if drifted:
        (out / "drift").mkdir(exist_ok=True)
        for name, (header, rows, found) in drifted.items():
            result.files[f"drift/{name}.csv"] = _write_csv(out / "drift" / f"{name}.csv", header, rows)
            result.drift.extend(found)
    all_defects = result.defects + result.drift
    _write_csv(out / ANSWER_KEY, KEY_FIELDS, [[str(d.as_dict()[k]) for k in KEY_FIELDS] for d in all_defects])
    manifest = {
        "tool": "synthetic-data-forge",
        "version": __version__,
        "contract": contract.name,
        "contract_sha256": contract.sha256,
        "seed": seed,
        "scale": scale,
        "defects_planted": defects,
        "tables": {n: {"rows": len(t.rows), "columns": t.header} for n, t in tables.items()},
        "defect_counts": _counts(all_defects),
        "files": result.files,
        "answer_key": ANSWER_KEY,
    }
    (out / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return result


def _counts(defects: list[Defect]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for d in defects:
        counts[d.kind] = counts.get(d.kind, 0) + 1
    return counts


def _prepare(out: Path, force: bool) -> None:
    if out.exists() and not out.is_dir():
        raise OutputError(f"{out} exists and is not a folder")
    if out.exists() and any(out.iterdir()) and not (out / MANIFEST).exists() and not force:
        raise OutputError(f"{out} is not empty and was not written by this tool; use --force to write into it")
    out.mkdir(parents=True, exist_ok=True)
    if (out / MANIFEST).exists():
        # Clear files from an earlier run so a smaller contract leaves nothing stale behind.
        old = json.loads((out / MANIFEST).read_text(encoding="utf-8")).get("files", {})
        for rel in list(old) + [ANSWER_KEY]:
            p = out / rel
            if p.is_file() and p.resolve().is_relative_to(out.resolve()):
                p.unlink()


def _write_csv(path: Path, header: list[str], rows: list[list[str]]) -> str:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_answer_key(folder: str | Path) -> list[dict[str, str]]:
    path = Path(folder) / ANSWER_KEY
    if not path.exists():
        raise OutputError(f"{path} not found; point at a folder written by 'data-forge generate'")
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))
