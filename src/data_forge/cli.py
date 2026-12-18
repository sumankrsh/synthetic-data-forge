"""Command line: data-forge generate | score | privacy | fidelity | report | kinds."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table as RichTable

from . import __version__
from .contract import DEFECT_KINDS, Contract, ContractError, load_contract
from .defects import DESCRIPTIONS
from .forge import ANSWER_KEY, OutputError, forge
from .frame import DataError, read_folder
from .privacy import PrivacyResult, check_privacy
from .report import collect, write_report
from .score import CaughtFileError, score

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Generate synthetic test tables from a data contract, with planted defects and an answer key.",
)
console = Console(highlight=False)
err = Console(stderr=True, highlight=False)


def _fail(message: str, code: int = 2) -> None:
    err.print(f"[red]error:[/red] {message}")
    raise typer.Exit(code)


def _contract(path: Path | None) -> Contract | None:
    if path is None:
        return None
    try:
        return load_contract(path)
    except ContractError as exc:
        _fail(str(exc))


def _version(value: bool) -> None:
    if value:
        console.print(f"synthetic-data-forge {__version__}")
        raise typer.Exit()


@app.callback()
def _main(
    version: bool = typer.Option(False, "--version", callback=_version, is_eager=True, help="Show the version."),
) -> None:
    pass


@app.command()
def generate(
    contract_path: Path = typer.Argument(..., metavar="CONTRACT", help="The data contract (YAML)."),
    out: Path = typer.Option(Path("out"), "--out", "-o", help="Folder to write the tables into."),
    seed: int | None = typer.Option(None, help="Override the contract's seed."),
    scale: float = typer.Option(1.0, help="Multiply every table's row count, e.g. 10 or 0.1."),
    no_defects: bool = typer.Option(False, "--no-defects", help="Clean data only: no planted defects or drift."),
    real: Path | None = typer.Option(
        None, help="A folder of real CSVs (same file names) to check privacy and fidelity against."
    ),
    report: Path | None = typer.Option(None, help="Also write a report (.html or .md)."),
    force: bool = typer.Option(False, help="Write into a non-empty folder this tool did not create."),
) -> None:
    """Generate the tables, plant defects and write the answer key."""
    contract = _contract(contract_path)
    if not 0 < scale <= 1000:
        _fail("--scale must be above 0 and at most 1000")
    try:
        result = forge(contract, out, seed=seed, scale=scale, defects=not no_defects, force=force)
    except (OutputError, ContractError) as exc:
        _fail(str(exc))
    console.print(f"Generated [bold]{contract.name}[/bold] (seed {result.seed}) into {out}/")
    per_table = Counter(d.table for d in result.row_defects)
    t = RichTable(show_edge=False, pad_edge=False, box=None)
    t.add_column("table")
    t.add_column("rows", justify="right")
    t.add_column("defects", justify="right")
    for name, data in result.tables.items():
        t.add_row(name, f"{len(data.rows):,}", str(per_table.get(name, 0)))
    console.print(t)
    if not no_defects:
        kinds = Counter(d.kind for d in result.row_defects)
        console.print(f"Planted {len(result.row_defects)} defects of {len(kinds)} kinds")
        for name in contract.drift:
            n = sum(1 for d in result.drift if d.table == name)
            console.print(f"Schema drift: {n} changes in drift/{name}.csv")
        console.print(f"Answer key: {out}/{ANSWER_KEY}")
    summary = collect(out, contract, real)
    v = len(summary.violations)
    console.print(
        f"Clean rows meet the contract: {v} violations"
        if not v
        else f"[red]Clean rows break the contract: {v} violations[/red]"
    )
    console.print(f"Fidelity to the contract: {summary.fit_contract.score} / 100")
    generic = [f"{tn}.{c.name}" for tn, tb in contract.tables.items() for c in tb.columns.values() if c.generic_text]
    if generic:
        console.print(f"[dim]Note: random letters for {', '.join(generic)}; add allowed, format or semantic.[/dim]")
    if summary.fit_reference is not None:
        console.print(f"Fidelity to {real}: {summary.fit_reference.score} / 100")
    if summary.privacy is not None:
        _privacy_line(summary.privacy)
    if report is not None:
        path = write_report(summary, report)
        console.print(f"Report: {path}")
    if summary.privacy is not None and summary.privacy.failed:
        raise typer.Exit(1)


def _privacy_line(p: PrivacyResult) -> None:
    t = p.totals()
    if p.failed:
        console.print(
            f"[red]Privacy check failed: {t['exact']} exact copies, {t['quasi']} quasi copies, "
            f"{t['identifiers']} copied identifiers[/red]"
        )
    else:
        console.print(f"Privacy: 0 of {t['rows']:,} rows copy a real row")


@app.command("score")
def score_cmd(
    folder: Path = typer.Argument(..., help="A folder written by 'data-forge generate'."),
    caught: Path = typer.Option(
        ..., help="CSV of what your pipeline rejected: table,row (and column for schema problems)."
    ),
    fail_under: float = typer.Option(0.0, help="Exit 1 if the share caught is below this percentage."),
    show: int = typer.Option(5, help="How many missed defects to list."),
) -> None:
    """Score a pipeline's rejected rows against the answer key."""
    try:
        result = score(folder, caught)
    except (OutputError, CaughtFileError) as exc:
        _fail(str(exc))
    console.print(f"Caught {result.caught} of {result.planted} planted defects ({result.recall:.1f}%)")
    t = RichTable(show_edge=False, pad_edge=False, box=None)
    t.add_column("kind")
    for h in ("planted", "caught", "missed"):
        t.add_column(h, justify="right")
    for k in sorted(result.kinds.values(), key=lambda k: DEFECT_KINDS.index(k.kind) if k.kind in DEFECT_KINDS else 99):
        style = "red" if k.caught == 0 else ""
        t.add_row(k.kind, str(k.planted), str(k.caught), str(k.missed), style=style)
    console.print(t)
    console.print(f"False alarms: {len(result.false_alarms)} clean rows rejected")
    if result.missed and show:
        console.print(
            f"Missed ({min(show, len(result.missed))} of {len(result.missed)} shown, one of each kind first):"
        )
        first_of_kind: dict[str, dict] = {}
        for d in result.missed:
            first_of_kind.setdefault(d["kind"], d)
        ordered = list(first_of_kind.values()) + [d for d in result.missed if d not in first_of_kind.values()]
        for d in ordered[:show]:
            where = f"{d['table']} row {d['row']}" if d["row"] else d["file"]
            planted = d["planted"] or "(empty)"
            console.print(f"  {where}: {d['kind']}, {d['column']} = {planted}")
    if result.recall < fail_under:
        console.print(f"[red]Below --fail-under {fail_under:g}%[/red]")
        raise typer.Exit(1)


@app.command()
def privacy(
    folder: Path = typer.Argument(..., help="Folder of test CSVs to check (or one CSV)."),
    real: Path = typer.Option(..., help="Folder of real CSVs with the same file names (or one CSV)."),
    contract_path: Path | None = typer.Option(
        None, "--contract", help="Contract that says which columns are ids and identifiers."
    ),
    near: float = typer.Option(0.01, help="Near-copy distance threshold (0 to 1)."),
) -> None:
    """Check that no test row copies or nearly copies a real row. Exits 1 on copies."""
    contract = _contract(contract_path)
    try:
        frames, reference = read_folder(folder), read_folder(real)
    except DataError as exc:
        _fail(str(exc))
    result = check_privacy(frames, reference, contract, near)
    if not result.tables:
        _fail(f"no file in {folder} has a match by name in {real}")
    for tp in result.tables:
        console.print(f"[bold]{tp.table}[/bold]: {tp.rows:,} rows vs {tp.reference_rows:,} real rows")
        console.print(f"  exact copies        {len(tp.exact):>5}{_rows(tp.exact)}")
        console.print(f"  quasi copies        {len(tp.quasi_copies):>5}{_rows(tp.quasi_copies)}")
        ids = sum(len(v) for v in tp.identifiers.values())
        cols = f"  ({', '.join(tp.identifiers)})" if ids else ""
        console.print(f"  copied identifiers  {ids:>5}{cols}")
        base = "" if tp.baseline_near_pct is None else f", real rows {tp.baseline_near_pct:.1f}%"
        console.print(f"  near copies         {len(tp.near):>5}  ({tp.near_pct:.1f}%{base})")
    _privacy_line(result)
    if result.failed:
        raise typer.Exit(1)


def _rows(rows: list[int]) -> str:
    if not rows:
        return ""
    shown = ", ".join(str(r) for r in rows[:4])
    return f"  (rows {shown}{', ...' if len(rows) > 4 else ''})"


@app.command()
def fidelity(
    folder: Path = typer.Argument(..., help="A folder written by 'data-forge generate' (or any folder of CSVs)."),
    contract_path: Path | None = typer.Option(
        None, "--contract", help="Compare with the distributions the contract asks for."
    ),
    real: Path | None = typer.Option(None, help="Compare with a folder of real CSVs with the same file names."),
) -> None:
    """Report how closely each column matches the contract or a real sample."""
    if contract_path is None and real is None:
        _fail("give --contract, --real or both")
    contract = _contract(contract_path)
    try:
        summary = collect(folder, contract, real)
    except DataError as exc:
        _fail(str(exc))
    for fit, label in ((summary.fit_contract, "the contract"), (summary.fit_reference, str(real))):
        if fit is None:
            continue
        console.print(f"Fidelity to {label}: [bold]{fit.score}[/bold] / 100")
        t = RichTable(show_edge=False, pad_edge=False, box=None)
        for h in ("table", "column", "test", "similarity"):
            t.add_column(h, justify="right" if h == "similarity" else "left")
        for c in fit.columns:
            if c.similarity is not None:
                t.add_row(
                    c.table, c.column, c.method, f"{100 * c.similarity:.1f}", style="red" if c.similarity < 0.8 else ""
                )
        console.print(t)
        for table, (gap, detail) in fit.correlations.items():
            console.print(f"Correlation gap in {table}: {gap} ({detail})")


@app.command()
def report(
    folder: Path = typer.Argument(..., help="A folder written by 'data-forge generate'."),
    out: Path = typer.Option(Path("report.html"), "--out", "-o", help="Report file (.html or .md)."),
    contract_path: Path | None = typer.Option(None, "--contract", help="The contract the folder was generated from."),
    real: Path | None = typer.Option(None, help="Folder of real CSVs to check privacy and fidelity against."),
    caught: Path | None = typer.Option(None, help="Your pipeline's rejects, to include its score."),
) -> None:
    """Write one report with every check: defects, contract, fidelity, privacy and pipeline score."""
    contract = _contract(contract_path)
    try:
        summary = collect(folder, contract, real, caught)
    except (DataError, OutputError, CaughtFileError) as exc:
        _fail(str(exc))
    console.print(f"Report: {write_report(summary, out)}")


@app.command()
def kinds() -> None:
    """List the defect kinds this tool plants."""
    for kind in DEFECT_KINDS + ("schema_drift",):
        console.print(f"[bold]{kind:<18}[/bold] {DESCRIPTIONS[kind]}")


def main() -> None:
    app()
