from __future__ import annotations

import csv
from collections import Counter

import yaml

from data_forge.contract import parse_contract
from data_forge.forge import forge, read_answer_key
from data_forge.frame import read_folder
from data_forge.quality import check_frames
from data_forge.report import defect_rows

from .conftest import CONTRACT


def test_every_kind_is_planted_and_listed(generated):
    kinds = Counter(d.kind for d in generated.defects + generated.drift)
    assert set(kinds) == {
        "missing_required",
        "out_of_range",
        "not_allowed",
        "bad_format",
        "duplicate_key",
        "orphan_reference",
        "late_record",
        "schema_drift",
    }
    assert kinds["late_record"] == 4  # 1% of 400 claims
    assert kinds["schema_drift"] == 3


def test_clean_rows_meet_the_contract(generated, contract):
    frames = read_folder(generated.out)
    key = read_answer_key(generated.out)
    assert check_frames(frames, contract, defect_rows(key)) == []


def test_every_planted_defect_really_breaks_the_contract(generated, contract):
    frames = read_folder(generated.out)
    found = {(v.table, v.row, v.column) for v in check_frames(frames, contract)}
    for d in read_answer_key(generated.out):
        if d["row"]:
            assert (d["table"], int(d["row"]), d["column"]) in found, d


def test_one_defect_per_row_and_keys_untouched(generated, contract):
    rows = [(d.table, d.row) for d in generated.row_defects]
    assert len(rows) == len(set(rows))
    for d in generated.row_defects:
        if d.kind != "duplicate_key":
            assert d.column != contract.tables[d.table].key


def test_duplicate_rows_copy_their_source(generated):
    with (generated.out / "customers.csv").open() as fh:
        rows = list(csv.reader(fh))[1:]
    for d in generated.row_defects:
        if d.kind == "duplicate_key" and d.table == "customers":
            source = int(d.original.split()[1])
            assert rows[d.row - 1] == rows[source - 1]


def test_table_overrides_and_no_defects(tmp_path):
    data = yaml.safe_load(CONTRACT.read_text())
    data["tables"]["claims"]["defects"] = {"late_record": 9, "orphan_reference": 0}
    result = forge(parse_contract(data), tmp_path / "a")
    kinds = Counter(d.kind for d in result.defects if d.table == "claims")
    assert kinds["late_record"] == 9 and kinds["orphan_reference"] == 0
    clean = forge(parse_contract(data), tmp_path / "b", defects=False)
    assert clean.defects == [] and not (tmp_path / "b" / "drift").exists()
    assert (tmp_path / "b" / "defects.csv").read_text().count("\n") == 1


def test_drift_file_renames_adds_and_retypes(generated):
    with (generated.out / "drift" / "policies.csv").open() as fh:
        reader = csv.DictReader(fh)
        rows = list(reader)
    assert "premium_annual" in reader.fieldnames and "annual_premium" not in reader.fieldnames
    assert reader.fieldnames[-1] == "broker_code"
    assert any("," in r["sum_insured"] for r in rows)
