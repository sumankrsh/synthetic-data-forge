"""Load and validate a data contract.

Two layouts are accepted:

* a multi-table forge contract (``tables:`` with columns, relationships, a batch
  window, defect settings and schema drift), and
* a single-table contract in the enterprise-data-skills ``dq-contract`` format
  (``contract:`` + ``columns:``), which is read as one table.

Unknown keys are rejected so a typo can't silently switch something off.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

TYPES = ("integer", "number", "string", "date", "datetime", "boolean")
DISTRIBUTIONS = ("uniform", "normal", "lognormal")
SEMANTICS = (
    "person_name",
    "first_name",
    "last_name",
    "email",
    "phone",
    "postcode",
    "street_address",
    "city",
    "company",
    "text",
)
IDENTIFYING_SEMANTICS = {"person_name", "first_name", "last_name", "email", "phone", "street_address"}
DEFECT_KINDS = (
    "missing_required",
    "out_of_range",
    "not_allowed",
    "bad_format",
    "duplicate_key",
    "orphan_reference",
    "late_record",
)

COLUMN_KEYS = {
    "type",
    "description",
    "required",
    "unique",
    "min",
    "max",
    "allowed",
    "weights",
    "pattern",
    "max_null_pct",
    "null_pct",
    "distribution",
    "mean",
    "sd",
    "median",
    "sigma",
    "decimals",
    "start",
    "format",
    "semantic",
    "references",
    "after",
    "within_days",
    "true_pct",
    "pii",
}
TABLE_KEYS = {"rows", "owner", "description", "columns", "batch", "defects"}
TOP_KEYS = {"forge", "name", "owner", "description", "seed", "defects", "drift", "tables"}
DQ_TOP_KEYS = {
    "contract",
    "version",
    "owner",
    "description",
    "source",
    "allow_extra_columns",
    "row_count",
    "columns",
    "rows",
    "seed",
    "defects",
}
DRIFT_KEYS = {"rename", "add", "retype", "drop"}


class ContractError(ValueError):
    """The contract can't be used. The message names the offending field."""


@dataclass
class Column:
    name: str
    type: str
    required: bool = False
    unique: bool = False
    min: Any = None
    max: Any = None
    allowed: list[Any] | None = None
    weights: list[float] | None = None
    pattern: str | None = None
    null_pct: float = 0.0
    max_null_pct: float | None = None
    distribution: str = "uniform"
    mean: float | None = None
    sd: float | None = None
    median: float | None = None
    sigma: float | None = None
    decimals: int = 2
    start: int = 1
    format: str | None = None
    semantic: str | None = None
    references: tuple[str, str] | None = None
    after: tuple[str | None, str] | None = None  # (referenced table or None, column)
    within_days: tuple[int, int] = (0, 365)
    true_pct: float = 50.0
    pii: bool = False

    @property
    def identifying(self) -> bool:
        return self.pii or self.semantic in IDENTIFYING_SEMANTICS

    @property
    def generic_text(self) -> bool:
        return self.type == "string" and not (self.allowed or self.format or self.semantic or self.references)


@dataclass
class Batch:
    column: str
    start: dt.date
    end: dt.date


@dataclass
class Table:
    name: str
    rows: int
    columns: dict[str, Column]
    owner: str | None = None
    batch: Batch | None = None
    defects: dict[str, int] = field(default_factory=dict)

    @property
    def key(self) -> str | None:
        for col in self.columns.values():
            if col.unique:
                return col.name
        return None

    def foreign_keys(self) -> list[Column]:
        return [c for c in self.columns.values() if c.references]


@dataclass
class Contract:
    name: str
    seed: int
    tables: dict[str, Table]
    defect_rate: float = 0.01
    drift: dict[str, dict[str, Any]] = field(default_factory=dict)
    path: str = ""
    sha256: str = ""

    def order(self) -> list[str]:
        """Tables in an order where every referenced table comes first."""
        done: list[str] = []
        visiting: set[str] = set()

        def visit(name: str, trail: list[str]) -> None:
            if name in done:
                return
            if name in visiting:
                raise ContractError("tables reference each other in a cycle: " + " -> ".join(trail + [name]))
            visiting.add(name)
            for col in self.tables[name].foreign_keys():
                parent = col.references[0]
                if parent != name:
                    visit(parent, trail + [name])
            visiting.discard(name)
            done.append(name)

        for name in self.tables:
            visit(name, [])
        return done


def load_contract(path: str | Path) -> Contract:
    path = Path(path)
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ContractError(f"can't read {path}: {exc.strerror or exc}") from exc
    try:
        data = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ContractError(f"{path} is not valid YAML: {exc}") from exc
    contract = parse_contract(data)
    contract.path = str(path)
    contract.sha256 = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
    return contract


def parse_contract(data: Any) -> Contract:
    if not isinstance(data, dict):
        raise ContractError("the contract must be a YAML mapping")
    if "tables" not in data and "columns" in data:
        return _parse_dq_contract(data)
    _check_keys(data, TOP_KEYS, "contract")
    tables_raw = data.get("tables")
    if not isinstance(tables_raw, dict) or not tables_raw:
        raise ContractError("contract: 'tables' must map table names to table definitions")
    seed = _int(data.get("seed", 1), "seed")
    rate = _defect_rate(data.get("defects"), "defects")
    tables = {}
    for tname, traw in tables_raw.items():
        _check_name(tname, "table")
        tables[tname] = _parse_table(str(tname), traw)
    contract = Contract(name=str(data.get("name") or "contract"), seed=seed, tables=tables, defect_rate=rate)
    contract.drift = _parse_drift(data.get("drift"), tables)
    _resolve(contract)
    return contract


def _parse_dq_contract(data: dict) -> Contract:
    _check_keys(data, DQ_TOP_KEYS, "contract")
    name = str(data.get("contract") or "table")
    _check_name(name, "table")
    rows = data.get("rows")
    if rows is None:
        rc = data.get("row_count") or {}
        rows = rc.get("min") if isinstance(rc, dict) and rc.get("min", 0) > 100 else 1000
    table = _parse_table(name, {"rows": rows, "columns": data["columns"], "owner": data.get("owner")})
    rate = _defect_rate(data.get("defects"), "defects")
    contract = Contract(name=name, seed=_int(data.get("seed", 1), "seed"), tables={name: table}, defect_rate=rate)
    _resolve(contract)
    return contract


def _parse_table(name: str, raw: Any) -> Table:
    where = f"tables.{name}"
    if not isinstance(raw, dict):
        raise ContractError(f"{where}: must be a mapping")
    _check_keys(raw, TABLE_KEYS, where)
    rows = _int(raw.get("rows", 1000), f"{where}.rows")
    if rows < 1 or rows > 5_000_000:
        raise ContractError(f"{where}.rows: must be between 1 and 5,000,000")
    cols_raw = raw.get("columns")
    if not isinstance(cols_raw, dict) or not cols_raw:
        raise ContractError(f"{where}.columns: must map column names to column definitions")
    columns = {}
    for cname, craw in cols_raw.items():
        _check_name(cname, f"column in {where}")
        columns[str(cname)] = _parse_column(str(cname), craw, f"{where}.columns.{cname}")
    batch = None
    if raw.get("batch") is not None:
        b = raw["batch"]
        bw = f"{where}.batch"
        if not isinstance(b, dict):
            raise ContractError(f"{bw}: must be a mapping with column, from and to")
        _check_keys(b, {"column", "from", "to"}, bw)
        col = columns.get(b.get("column"))
        if col is None or col.type not in ("date", "datetime"):
            raise ContractError(f"{bw}.column: must name a date or datetime column of {name}")
        start, end = _date(b.get("from"), f"{bw}.from"), _date(b.get("to"), f"{bw}.to")
        if start > end:
            raise ContractError(f"{bw}: 'from' is after 'to'")
        batch = Batch(col.name, start, end)
    defects: dict[str, int] = {}
    if raw.get("defects") is not None:
        d = raw["defects"]
        if not isinstance(d, dict):
            raise ContractError(f"{where}.defects: must map defect kinds to counts")
        for kind, count in d.items():
            if kind not in DEFECT_KINDS:
                raise ContractError(f"{where}.defects: unknown defect kind '{kind}' (known: {', '.join(DEFECT_KINDS)})")
            defects[kind] = _int(count, f"{where}.defects.{kind}")
            if defects[kind] < 0:
                raise ContractError(f"{where}.defects.{kind}: must be 0 or more")
    return Table(name=name, rows=rows, columns=columns, owner=raw.get("owner"), batch=batch, defects=defects)


def _parse_column(name: str, raw: Any, where: str) -> Column:
    if not isinstance(raw, dict):
        raise ContractError(f"{where}: must be a mapping with at least a type")
    _check_keys(raw, COLUMN_KEYS, where)
    ctype = raw.get("type")
    if ctype not in TYPES:
        raise ContractError(f"{where}.type: must be one of {', '.join(TYPES)}")
    col = Column(name=name, type=ctype)
    col.required = bool(raw.get("required", False))
    col.unique = bool(raw.get("unique", False))
    col.pii = bool(raw.get("pii", False))
    col.pattern = raw.get("pattern")
    if col.pattern is not None:
        try:
            re.compile(col.pattern)
        except re.error as exc:
            raise ContractError(f"{where}.pattern: not a valid regular expression ({exc})") from exc
    for bound in ("min", "max"):
        if raw.get(bound) is not None:
            setattr(col, bound, _typed(raw[bound], ctype, f"{where}.{bound}"))
    if col.min is not None and col.max is not None and col.min > col.max:
        raise ContractError(f"{where}: min is greater than max")
    if raw.get("allowed") is not None:
        allowed = raw["allowed"]
        if not isinstance(allowed, list) or not allowed:
            raise ContractError(f"{where}.allowed: must be a non-empty list")
        col.allowed = [_typed(v, ctype, f"{where}.allowed") for v in allowed]
    if raw.get("weights") is not None:
        w = raw["weights"]
        if not col.allowed or not isinstance(w, list) or len(w) != len(col.allowed):
            raise ContractError(f"{where}.weights: needs one weight per allowed value")
        if any(not isinstance(x, int | float) or x < 0 for x in w) or sum(w) <= 0:
            raise ContractError(f"{where}.weights: weights must be numbers, 0 or more, not all 0")
        col.weights = [float(x) for x in w]
    col.null_pct = _pct(raw.get("null_pct", 0), f"{where}.null_pct")
    if raw.get("max_null_pct") is not None:
        col.max_null_pct = _pct(raw["max_null_pct"], f"{where}.max_null_pct")
        if col.null_pct > col.max_null_pct:
            raise ContractError(f"{where}: null_pct is above max_null_pct")
    if col.required and col.null_pct:
        raise ContractError(f"{where}: a required column can't have null_pct")
    col.distribution = raw.get("distribution", "uniform")
    if col.distribution not in DISTRIBUTIONS:
        raise ContractError(f"{where}.distribution: must be one of {', '.join(DISTRIBUTIONS)}")
    if col.distribution != "uniform" and ctype not in ("integer", "number"):
        raise ContractError(f"{where}.distribution: only integer and number columns take a distribution")
    for key in ("mean", "sd", "median", "sigma"):
        if raw.get(key) is not None:
            setattr(col, key, _num(raw[key], f"{where}.{key}"))
    if col.distribution == "normal" and (col.mean is None or col.sd is None or col.sd <= 0):
        raise ContractError(f"{where}: a normal distribution needs mean and a positive sd")
    if col.distribution == "lognormal" and (col.median is None or col.median <= 0 or not col.sigma or col.sigma <= 0):
        raise ContractError(f"{where}: a lognormal distribution needs a positive median and sigma")
    col.decimals = _int(raw.get("decimals", 2), f"{where}.decimals")
    col.start = _int(raw.get("start", 1), f"{where}.start")
    col.true_pct = _pct(raw.get("true_pct", 50), f"{where}.true_pct")
    if raw.get("format") is not None:
        if ctype != "string" or not isinstance(raw["format"], str) or not re.search(r"[#?]", raw["format"]):
            raise ContractError(f"{where}.format: string columns only, using # for a digit and ? for a letter")
        col.format = raw["format"]
    if raw.get("semantic") is not None:
        if raw["semantic"] not in SEMANTICS:
            raise ContractError(f"{where}.semantic: must be one of {', '.join(SEMANTICS)}")
        if ctype != "string":
            raise ContractError(f"{where}.semantic: only string columns take a semantic")
        col.semantic = raw["semantic"]
    if raw.get("references") is not None:
        ref = str(raw["references"])
        if ref.count(".") != 1:
            raise ContractError(f"{where}.references: must be 'table.column'")
        t, c = ref.split(".")
        col.references = (t, c)
    if raw.get("after") is not None:
        target = str(raw["after"])
        if ctype not in ("date", "datetime"):
            raise ContractError(f"{where}.after: only date and datetime columns take 'after'")
        col.after = tuple(target.split(".", 1)) if "." in target else (None, target)  # type: ignore[assignment]
    if raw.get("within_days") is not None:
        wd = raw["within_days"]
        if not (isinstance(wd, list) and len(wd) == 2 and all(isinstance(x, int) for x in wd) and wd[0] <= wd[1]):
            raise ContractError(f"{where}.within_days: must be [low, high] whole days, low <= high")
        col.within_days = (wd[0], wd[1])
    _check_generatable(col, where)
    return col


def _check_generatable(col: Column, where: str) -> None:
    if col.unique:
        ok = col.type == "integer" or (col.type == "string" and (col.format or col.semantic == "email"))
        if not ok:
            raise ContractError(
                f"{where}: unique values can be generated for integer columns (a sequence) and string columns"
                " with a format or semantic: email"
            )
    if col.references or col.allowed or col.unique:
        return
    if col.type in ("integer", "number") and col.distribution == "uniform" and (col.min is None or col.max is None):
        raise ContractError(f"{where}: needs min and max, allowed values or a distribution")
    if col.type in ("date", "datetime") and not col.after and (col.min is None or col.max is None):
        raise ContractError(f"{where}: needs min and max (or 'after' another date)")


def _parse_drift(raw: Any, tables: dict[str, Table]) -> dict[str, dict[str, Any]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ContractError("drift: must map table names to changes")
    out: dict[str, dict[str, Any]] = {}
    for tname, changes in raw.items():
        where = f"drift.{tname}"
        if tname not in tables:
            raise ContractError(f"{where}: no table called '{tname}'")
        if not isinstance(changes, dict):
            raise ContractError(f"{where}: must be a mapping")
        _check_keys(changes, DRIFT_KEYS, where)
        cols = tables[tname].columns
        rename = changes.get("rename") or {}
        add = changes.get("add") or []
        retype = changes.get("retype") or []
        drop = changes.get("drop") or []
        if not isinstance(rename, dict) or not all(isinstance(x, list) for x in (add, retype, drop)):
            raise ContractError(f"{where}: rename is a mapping; add, retype and drop are lists")
        for c in list(rename) + retype + drop:
            if c not in cols:
                raise ContractError(f"{where}: no column called '{c}' in {tname}")
        for c in retype:
            if cols[c].type not in ("integer", "number", "date", "datetime", "boolean"):
                raise ContractError(f"{where}.retype: '{c}' must be a number, date or boolean column")
        for c in add:
            if c in cols:
                raise ContractError(f"{where}.add: '{c}' already exists")
        out[tname] = {"rename": dict(rename), "add": list(add), "retype": list(retype), "drop": list(drop)}
    return out


def _resolve(contract: Contract) -> None:
    """Check references between columns and tables."""
    for table in contract.tables.values():
        fk_parents = [c.references[0] for c in table.foreign_keys()]
        for col in table.columns.values():
            where = f"tables.{table.name}.columns.{col.name}"
            if col.references:
                t, c = col.references
                parent = contract.tables.get(t)
                if parent is None or c not in parent.columns:
                    raise ContractError(f"{where}.references: no column {t}.{c}")
                if not parent.columns[c].unique:
                    raise ContractError(f"{where}.references: {t}.{c} must be unique to be referenced")
                if parent.columns[c].type != col.type:
                    raise ContractError(f"{where}.references: {t}.{c} is {parent.columns[c].type}, this is {col.type}")
                if t == table.name:
                    raise ContractError(f"{where}.references: a table can't reference itself")
            if col.after:
                t, c = col.after
                if t is None:
                    target = table.columns.get(c)
                    if target is None or target is col:
                        raise ContractError(f"{where}.after: no other column '{c}' in {table.name}")
                    if target.after and target.after == (None, col.name):
                        raise ContractError(f"{where}.after: {c} and {col.name} are each after the other")
                else:
                    if fk_parents.count(t) != 1:
                        raise ContractError(f"{where}.after: {table.name} needs exactly one reference to {t}")
                    target = contract.tables[t].columns.get(c)
                    if target is None:
                        raise ContractError(f"{where}.after: no column {t}.{c}")
                if target.type not in ("date", "datetime"):
                    raise ContractError(f"{where}.after: {c} is not a date")
    contract.order()


def _check_keys(raw: dict, allowed: set[str], where: str) -> None:
    unknown = sorted(str(k) for k in raw if k not in allowed)
    if unknown:
        raise ContractError(
            f"{where}: unknown key{'s' if len(unknown) > 1 else ''} {', '.join(repr(k) for k in unknown)}"
        )


def _check_name(name: Any, what: str) -> None:
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise ContractError(f"'{name}' is not a usable {what} name (letters, digits and _ only)")


def _int(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ContractError(f"{where}: must be a whole number")
    return value


def _num(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ContractError(f"{where}: must be a number")
    return float(value)


def _pct(value: Any, where: str) -> float:
    v = _num(value, where)
    if not 0 <= v <= 100:
        raise ContractError(f"{where}: must be between 0 and 100")
    return v


def _defect_rate(raw: Any, where: str) -> float:
    if raw is None:
        return 0.01
    if not isinstance(raw, dict):
        raise ContractError(f"{where}: must be a mapping such as {{rate: 0.01}}")
    _check_keys(raw, {"rate"}, where)
    rate = _num(raw.get("rate", 0.01), f"{where}.rate")
    if not 0 <= rate <= 0.2:
        raise ContractError(f"{where}.rate: must be between 0 and 0.2")
    return rate


def _date(value: Any, where: str) -> dt.date:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError as exc:
        raise ContractError(f"{where}: must be a date like 2026-11-30") from exc


def _typed(value: Any, ctype: str, where: str) -> Any:
    if ctype == "integer":
        return _int(value, where)
    if ctype == "number":
        return _num(value, where)
    if ctype == "date":
        return _date(value, where)
    if ctype == "datetime":
        if isinstance(value, dt.datetime):
            return value.replace(tzinfo=None)
        if isinstance(value, dt.date):
            return dt.datetime.combine(value, dt.time())
        try:
            return dt.datetime.fromisoformat(str(value)).replace(tzinfo=None)
        except ValueError as exc:
            raise ContractError(f"{where}: must be a date-time like 2026-11-30T09:00:00") from exc
    if ctype == "boolean":
        if not isinstance(value, bool):
            raise ContractError(f"{where}: must be true or false")
        return value
    return str(value)
