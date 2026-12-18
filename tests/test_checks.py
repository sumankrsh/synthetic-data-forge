from __future__ import annotations

import csv

from data_forge.fidelity import against_reference, ks_one_sample, ks_two_sample, tvd
from data_forge.forge import read_answer_key
from data_forge.frame import Frame, read_folder, roles
from data_forge.privacy import check_privacy
from data_forge.report import defect_rows
from data_forge.score import score

from .conftest import MASKED, REFERENCE


def test_statistics():
    assert ks_two_sample([1, 2, 3], [1, 2, 3]) == 0
    assert ks_two_sample([1, 2], [5, 6]) == 1
    assert ks_one_sample([0.1, 0.3, 0.5, 0.7, 0.9], lambda x: x) < 0.11
    assert tvd(["a", "a", "b", "b"], {"a": 0.5, "b": 0.5}) == 0
    assert tvd(["a"], {"b": 1.0}) == 1


def test_generated_data_copies_no_reference_row(generated, contract):
    result = check_privacy(read_folder(generated.out), read_folder(REFERENCE), contract)
    assert not result.failed
    for t in result.tables:
        assert t.near_pct <= max(1.0, 2 * t.baseline_near_pct)


def test_masked_copy_of_real_data_fails(contract):
    result = check_privacy(read_folder(MASKED), read_folder(REFERENCE), contract)
    t = result.tables[0]
    assert result.failed
    assert len(t.quasi_copies) == 80 and len(t.near) == 40
    assert len(t.identifiers["email"]) == 3


def test_exact_copy_is_found_without_a_contract():
    ref = Frame("t", ["id", "name", "age", "town"], [["1", "Ann", "40", "X"], ["2", "Bo", "50", "Y"]])
    test = Frame("t", ["id", "name", "age", "town"], [["9", "Ann", "40", "X"], ["8", "Cy", "33", "Z"]])
    assert roles(test, None)["id"] == "key" and roles(test, None)["name"] == "identifier"
    result = check_privacy({"t": test}, {"t": ref})
    assert result.tables[0].exact == [1]
    assert result.tables[0].identifiers == {"name": ["Ann"]}


def test_fidelity_finds_the_column_the_contract_gets_wrong(generated, contract):
    skip = defect_rows(read_answer_key(generated.out))
    fit = against_reference(read_folder(generated.out), read_folder(REFERENCE), contract, skip)
    worst = fit.worst(1)[0]
    assert (worst.table, worst.column) == ("policies", "annual_premium")
    assert 0 < fit.score < 100
    assert fit.correlations["policies"][0] > 0.1


def _write_caught(path, rows):
    with path.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["table", "row", "column"])
        w.writerows(rows)


def test_score_counts_catches_misses_and_false_alarms(generated, tmp_path):
    key = read_answer_key(generated.out)
    caught = tmp_path / "caught.csv"
    _write_caught(caught, [[d["table"], d["row"], d["column"]] for d in key])
    perfect = score(generated.out, caught)
    assert perfect.caught == perfect.planted and perfect.recall == 100

    late = [d for d in key if d["kind"] == "late_record"]
    clean_row = next(str(i) for i in range(1, 400) if str(i) not in {d["row"] for d in key if d["table"] == "claims"})
    _write_caught(
        caught,
        [[d["table"], d["row"], ""] for d in late] + [["claims", clean_row, ""], ["policies", "", "annual_premium"]],
    )
    partial = score(generated.out, caught)
    assert partial.kinds["late_record"].caught == len(late)
    assert partial.kinds["schema_drift"].caught == 1  # the renamed column, caught by its old name
    assert partial.false_alarms == [("claims", clean_row)]
    assert partial.caught == len(late) + 1
