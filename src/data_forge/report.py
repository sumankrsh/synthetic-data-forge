"""Collect every check on an output folder and write it as Markdown or single-file HTML."""

from __future__ import annotations

import html
import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .contract import Contract
from .defects import DESCRIPTIONS
from .fidelity import FidelityResult, against_contract, against_reference
from .forge import MANIFEST, OutputError, read_answer_key
from .frame import Frame, read_folder
from .privacy import PrivacyResult, check_privacy
from .quality import Violation, check_frames
from .score import ScoreResult, score


@dataclass
class Summary:
    folder: str
    contract: Contract | None
    manifest: dict
    frames: dict[str, Frame]
    answer_key: list[dict[str, str]]
    violations: list[Violation] = field(default_factory=list)
    fit_contract: FidelityResult | None = None
    fit_reference: FidelityResult | None = None
    privacy: PrivacyResult | None = None
    pipeline: ScoreResult | None = None
    reference: str | None = None

    @property
    def row_defects(self) -> list[dict[str, str]]:
        return [d for d in self.answer_key if d["row"]]

    @property
    def drift(self) -> list[dict[str, str]]:
        return [d for d in self.answer_key if not d["row"]]


def defect_rows(answer_key: list[dict[str, str]]) -> dict[str, set[int]]:
    skip: dict[str, set[int]] = {}
    for d in answer_key:
        if d["row"]:
            skip.setdefault(d["table"], set()).add(int(d["row"]))
    return skip


def collect(
    folder: str | Path,
    contract: Contract | None,
    real: str | Path | None = None,
    caught: str | Path | None = None,
    near: float = 0.01,
) -> Summary:
    folder = Path(folder)
    frames = read_folder(folder)
    try:
        key = read_answer_key(folder)
    except OutputError:
        key = []  # any folder of CSVs works; only generated ones have an answer key
    manifest = {}
    if (folder / MANIFEST).exists():
        manifest = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    s = Summary(str(folder), contract, manifest, frames, key)
    skip = defect_rows(key)
    if contract is not None:
        s.violations = check_frames(frames, contract, skip)
        s.fit_contract = against_contract(frames, contract, skip)
    if real is not None:
        reference = read_folder(real)
        s.reference = str(real)
        s.fit_reference = against_reference(frames, reference, contract, skip)
        s.privacy = check_privacy(frames, reference, contract, near)
    if caught is not None:
        s.pipeline = score(folder, caught)
    return s


# ---------------------------------------------------------------- Markdown


def to_markdown(s: Summary) -> str:
    out = []
    name = s.manifest.get("contract") or (s.contract.name if s.contract else Path(s.folder).name)
    out.append(f"# Synthetic test data report: {name}\n")
    out.append(
        "All data in this report is synthetic, generated from a data contract. "
        f"Made by synthetic-data-forge {__version__}.\n"
    )
    out.append("## At a glance\n")
    for label, value in _glance(s):
        out.append(f"- **{label}:** {value}")
    out.append("")
    out.append("## Tables\n")
    out.append("| Table | Rows | Planted defects |")
    out.append("|---|---:|---:|")
    per_table = Counter(d["table"] for d in s.row_defects)
    for name_, frame in s.frames.items():
        out.append(f"| {name_} | {len(frame.rows):,} | {per_table.get(name_, 0)} |")
    out.append("")
    if s.answer_key:
        out.append("## Planted defects (the answer key)\n")
        out.append(
            "Every defect is listed in `defects.csv` with its file, row and column, so a pipeline's rejects can be scored.\n"
        )
        out.append("| Kind | Count | What it is |")
        out.append("|---|---:|---|")
        for kind, n in sorted(Counter(d["kind"] for d in s.answer_key).items()):
            out.append(f"| {kind} | {n} | {DESCRIPTIONS.get(kind, '')} |")
        out.append("")
        out.append("First rows of the answer key:\n")
        out.append("| File | Row | Kind | Column | Original | Planted |")
        out.append("|---|---:|---|---|---|---|")
        for d in s.row_defects[:12]:
            out.append(
                f"| {d['file']} | {d['row']} | {d['kind']} | {d['column']} | {_md(d['original'])} | {_md(d['planted'])} |"
            )
        out.append("")
        if s.drift:
            out.append("Schema drift in the next delivery:\n")
            for d in s.drift:
                out.append(f"- `{d['file']}`: `{d['column']}` {d['planted']}")
            out.append("")
    if s.contract is not None:
        out.append("## Clean rows against the contract\n")
        if not s.violations:
            out.append("Every row that is not a planted defect meets the contract: 0 violations.\n")
        else:
            out.append(f"{len(s.violations)} violations in rows that are not planted defects:\n")
            for v in s.violations[:20]:
                out.append(f"- {v.table} row {v.row or '-'} `{v.column}` {v.rule}: {v.detail}")
            out.append("")
    for fit, title in (
        (s.fit_contract, "Fidelity to the contract"),
        (s.fit_reference, "Fidelity to the reference sample"),
    ):
        if fit is None:
            continue
        out.append(f"## {title}\n")
        out.append(
            f"Score **{fit.score}** out of 100: the mean similarity of the scored columns (1 minus KS for numbers and dates, 1 minus TVD for categories).\n"
        )
        out.append("| Table | Column | Method | Similarity | Note |")
        out.append("|---|---|---|---:|---|")
        for c in fit.columns:
            sim = "" if c.similarity is None else f"{100 * c.similarity:.1f}"
            out.append(f"| {c.table} | {c.column} | {c.method} | {sim} | {c.note} |")
        out.append("")
        for t, (gap, detail) in fit.correlations.items():
            out.append(f"- Correlations in {t}: mean gap {gap}. Largest: {detail}.")
        if fit.correlations:
            out.append("")
    if s.privacy is not None:
        out.append(f"## Privacy against `{s.reference}`\n")
        out.append(
            "| Table | Rows | Exact copies | Quasi copies | Copied identifiers | Near copies | Real rows that close to each other |"
        )
        out.append("|---|---:|---:|---:|---:|---:|---:|")
        for t in s.privacy.tables:
            ids = sum(len(v) for v in t.identifiers.values())
            base = "" if t.baseline_near_pct is None else f"{t.baseline_near_pct:.1f}%"
            out.append(
                f"| {t.table} | {t.rows:,} | {len(t.exact)} | {len(t.quasi_copies)} | {ids} | {len(t.near)} ({t.near_pct:.1f}%) | {base} |"
            )
        out.append("")
        out.append(
            f"Result: **{'failed' if s.privacy.failed else 'passed'}**. Exact copies, quasi copies and copied identifiers fail the check; near copies (distance below {s.privacy.near_threshold}) are shown next to how often real rows are that close to each other.\n"
        )
    if s.pipeline is not None:
        p = s.pipeline
        out.append("## Pipeline score\n")
        out.append(
            f"The pipeline caught **{p.caught} of {p.planted}** planted defects ({p.recall:.1f}%), with {len(p.false_alarms)} false alarms.\n"
        )
        out.append("| Kind | Planted | Caught | Missed |")
        out.append("|---|---:|---:|---:|")
        for k in p.kinds.values():
            out.append(f"| {k.kind} | {k.planted} | {k.caught} | {k.missed} |")
        out.append("")
    return "\n".join(out) + "\n"


def _md(text: str) -> str:
    return text.replace("|", "\\|") if text else "(empty)"


def _glance(s: Summary) -> list[tuple[str, str]]:
    rows = sum(len(f.rows) for f in s.frames.values())
    items = [("Tables", f"{len(s.frames)} with {rows:,} rows")]
    if s.manifest:
        items.append(("Seed", f"{s.manifest.get('seed')} (same contract and seed give the same files)"))
    if s.answer_key:
        items.append(("Planted defects", f"{len(s.row_defects)} in rows, {len(s.drift)} schema changes"))
    if s.contract is not None:
        items.append(("Clean rows against the contract", f"{len(s.violations)} violations"))
    if s.fit_contract is not None:
        items.append(("Fidelity to the contract", f"{s.fit_contract.score} / 100"))
    if s.fit_reference is not None:
        items.append(("Fidelity to the reference", f"{s.fit_reference.score} / 100"))
    if s.privacy is not None:
        t = s.privacy.totals()
        items.append(
            (
                "Privacy",
                f"{'failed' if s.privacy.failed else 'passed'}: {t['exact']} exact copies, {t['quasi']} quasi copies, {t['identifiers']} copied identifiers",
            )
        )
    if s.pipeline is not None:
        items.append(
            (
                "Pipeline",
                f"caught {s.pipeline.caught} of {s.pipeline.planted} planted defects ({s.pipeline.recall:.1f}%)",
            )
        )
    return items


# ---------------------------------------------------------------- HTML

CSS = """
:root{--bg:#faf8f4;--fg:#1f1d1a;--muted:#6b665e;--line:#e2ddd3;--card:#fff;--accent:#b4532a;--ok:#2f7a4a;--bad:#b3261e}
@media (prefers-color-scheme:dark){:root{--bg:#171614;--fg:#ece8e1;--muted:#a39d93;--line:#34312c;--card:#1f1e1b;--accent:#e08a5f;--ok:#6cc08b;--bad:#f2817a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.55 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:1040px;margin:0 auto;padding:32px 16px 64px}h1{font-size:26px;margin:0 0 4px}h2{font-size:19px;margin:36px 0 10px}
p.lead{color:var(--muted);margin:0 0 20px}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 14px}.card b{display:block;font-size:22px}
.card span{color:var(--muted);font-size:13px}.ok{color:var(--ok)}.bad{color:var(--bad)}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;background:var(--card);border:1px solid var(--line);font-size:14px}
th,td{padding:6px 10px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}th{font-weight:600;color:var(--muted)}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}code{font-size:13px}.bar{height:8px;background:var(--line);border-radius:4px;min-width:80px}
.bar i{display:block;height:8px;background:var(--accent);border-radius:4px}footer{margin-top:40px;color:var(--muted);font-size:13px}
"""


def to_html(s: Summary) -> str:
    e = html.escape
    name = s.manifest.get("contract") or (s.contract.name if s.contract else Path(s.folder).name)
    parts = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>",
        f"<title>Test data report: {e(name)}</title><style>{CSS}</style></head><body><main>",
        f"<h1>Synthetic test data: {e(name)}</h1>",
        "<p class='lead'>All data here is synthetic, generated from a data contract, with known defects planted for pipeline tests.</p>",
        "<div class='cards'>",
    ]
    for label, value in _cards(s):
        parts.append(f"<div class='card'><b class='{value[1]}'>{e(value[0])}</b><span>{e(label)}</span></div>")
    parts.append("</div>")
    per_table = Counter(d["table"] for d in s.row_defects)
    parts.append("<h2>Tables</h2>")
    parts.append(
        _table(
            ["Table", "Rows", "Planted defects"],
            [[t, f"{len(f.rows):,}", str(per_table.get(t, 0))] for t, f in s.frames.items()],
            numeric={1, 2},
        )
    )
    if s.answer_key:
        parts.append(
            "<h2>Planted defects</h2><p>Each one is in <code>defects.csv</code> with its file, row and column: the answer key a pipeline is scored against.</p>"
        )
        rows = [
            [k, str(n), DESCRIPTIONS.get(k, "")] for k, n in sorted(Counter(d["kind"] for d in s.answer_key).items())
        ]
        parts.append(_table(["Kind", "Count", "What it is"], rows, numeric={1}))
        sample = [
            [d["file"], d["row"], d["kind"], d["column"], d["original"] or "(empty)", d["planted"] or "(empty)"]
            for d in s.row_defects[:12]
        ]
        parts.append("<p>First rows of the answer key:</p>")
        parts.append(_table(["File", "Row", "Kind", "Column", "Original", "Planted"], sample, numeric={1}))
        if s.drift:
            parts.append("<p>Schema drift in the next delivery:</p><ul>")
            parts.extend(
                f"<li><code>{e(d['file'])}</code>: <code>{e(d['column'])}</code> {e(d['planted'])}</li>"
                for d in s.drift
            )
            parts.append("</ul>")
    if s.contract is not None:
        parts.append("<h2>Clean rows against the contract</h2>")
        if not s.violations:
            parts.append("<p class='ok'>Every row that is not a planted defect meets the contract: 0 violations.</p>")
        else:
            parts.append(
                _table(
                    ["Table", "Row", "Column", "Rule", "Detail"],
                    [[v.table, str(v.row or "-"), v.column, v.rule, v.detail] for v in s.violations[:50]],
                )
            )
    for fit, title in (
        (s.fit_contract, "Fidelity to the contract"),
        (s.fit_reference, "Fidelity to the reference sample"),
    ):
        if fit is None:
            continue
        parts.append(f"<h2>{title}: {fit.score} / 100</h2>")
        parts.append(
            "<p>Similarity is 1 minus the Kolmogorov-Smirnov statistic for numbers and dates, and 1 minus the total variation distance for categories. The score is the mean over scored columns.</p>"
        )
        rows = []
        for c in fit.columns:
            if c.similarity is None:
                bar = ""
            else:
                bar = f"<div class='bar'><i style='width:{100 * c.similarity:.0f}%'></i></div>"
            rows.append(
                [
                    c.table,
                    c.column,
                    c.method,
                    "" if c.similarity is None else f"{100 * c.similarity:.1f}",
                    ("RAW", bar),
                    c.note,
                ]
            )
        parts.append(_table(["Table", "Column", "Method", "Similarity", "", "Note"], rows, numeric={3}))
        for t, (gap, detail) in fit.correlations.items():
            parts.append(f"<p>Correlations in <b>{e(t)}</b>: mean gap {gap}. Largest: {e(detail)}.</p>")
    if s.privacy is not None:
        status = "<span class='bad'>failed</span>" if s.privacy.failed else "<span class='ok'>passed</span>"
        parts.append(f"<h2>Privacy against <code>{e(s.reference or '')}</code>: {status}</h2>")
        rows = []
        for t in s.privacy.tables:
            ids = sum(len(v) for v in t.identifiers.values())
            base = "" if t.baseline_near_pct is None else f"{t.baseline_near_pct:.1f}%"
            rows.append(
                [
                    t.table,
                    f"{t.rows:,}",
                    str(len(t.exact)),
                    str(len(t.quasi_copies)),
                    str(ids),
                    f"{len(t.near)} ({t.near_pct:.1f}%)",
                    base,
                ]
            )
        parts.append(
            _table(
                [
                    "Table",
                    "Rows",
                    "Exact copies",
                    "Quasi copies",
                    "Copied identifiers",
                    "Near copies",
                    "Real rows that close to each other",
                ],
                rows,
                numeric={1, 2, 3, 4, 5, 6},
            )
        )
        parts.append(
            f"<p>Exact copies, quasi copies (equal on every column except names, emails, phones and addresses) and copied identifiers fail the check. Near copies (distance below {s.privacy.near_threshold}) are shown next to how often real rows are that close to each other.</p>"
        )
    if s.pipeline is not None:
        p = s.pipeline
        parts.append(f"<h2>Pipeline score: caught {p.caught} of {p.planted} ({p.recall:.1f}%)</h2>")
        parts.append(
            _table(
                ["Kind", "Planted", "Caught", "Missed"],
                [[k.kind, str(k.planted), str(k.caught), str(k.missed)] for k in p.kinds.values()],
                numeric={1, 2, 3},
            )
        )
        parts.append(f"<p>False alarms (clean rows the pipeline rejected): {len(p.false_alarms)}.</p>")
    parts.append(
        f"<footer>synthetic-data-forge {e(__version__)}. Seed {e(str(s.manifest.get('seed', '-')))}. Figures computed from the files in <code>{e(s.folder)}</code>.</footer>"
    )
    parts.append("</main></body></html>")
    return "\n".join(parts) + "\n"


def _cards(s: Summary) -> list[tuple[str, tuple[str, str]]]:
    rows = sum(len(f.rows) for f in s.frames.values())
    cards = [("rows in " + str(len(s.frames)) + " tables", (f"{rows:,}", ""))]
    if s.answer_key:
        cards.append(("planted defects, with an answer key", (str(len(s.answer_key)), "")))
    if s.contract is not None:
        cards.append(
            ("contract violations in clean rows", (str(len(s.violations)), "ok" if not s.violations else "bad"))
        )
    if s.fit_contract is not None:
        cards.append(("fidelity to the contract, of 100", (str(s.fit_contract.score), "")))
    if s.fit_reference is not None:
        cards.append(("fidelity to the reference, of 100", (str(s.fit_reference.score), "")))
    if s.privacy is not None:
        t = s.privacy.totals()
        n = t["exact"] + t["quasi"] + t["identifiers"]
        cards.append(("rows or values copied from the reference", (str(n), "bad" if n else "ok")))
    if s.pipeline is not None:
        cards.append(("of planted defects caught by the pipeline", (f"{s.pipeline.recall:.0f}%", "")))
    return cards


def _table(head: list[str], rows: list[list], numeric: set[int] | None = None) -> str:
    numeric = numeric or set()
    e = html.escape
    th = "".join(f"<th class='n'>{e(h)}</th>" if i in numeric else f"<th>{e(h)}</th>" for i, h in enumerate(head))
    body = []
    for r in rows:
        cells = []
        for i, v in enumerate(r):
            text = v[1] if isinstance(v, tuple) and v[0] == "RAW" else e(str(v))
            cells.append(f"<td class='n'>{text}</td>" if i in numeric else f"<td>{text}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")
    return f"<div class='scroll'><table><thead><tr>{th}</tr></thead><tbody>{''.join(body)}</tbody></table></div>"


def write_report(s: Summary, path: str | Path) -> Path:
    path = Path(path)
    text = to_html(s) if path.suffix.lower() in (".html", ".htm") else to_markdown(s)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path
