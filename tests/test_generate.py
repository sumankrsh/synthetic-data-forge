from __future__ import annotations

import datetime as dt
import math
from collections import Counter

import pytest

from data_forge.contract import ContractError, parse_contract
from data_forge.forge import forge
from data_forge.generate import generate_clean


def test_same_contract_and_seed_give_identical_files(tmp_path, contract, generated):
    again = forge(contract, tmp_path / "again")
    assert again.files == generated.files


def test_a_different_seed_gives_different_data(tmp_path, contract, generated):
    other = forge(contract, tmp_path / "other", seed=7)
    assert other.files["customers.csv"] != generated.files["customers.csv"]


def test_scale_multiplies_row_counts(contract):
    tables = generate_clean(contract, scale=0.5)
    assert [len(t.typed) for t in tables.values()] == [300, 450, 200]


def test_clean_rows_keep_keys_references_dates_and_batch(contract):
    tables = generate_clean(contract)
    customers, policies, claims = (tables[n].typed for n in ("customers", "policies", "claims"))
    ids = [r["customer_id"] for r in customers]
    assert len(set(ids)) == len(ids) and ids[0] == 100001
    assert len({r["policy_id"] for r in policies}) == len(policies)
    assert {r["customer_id"] for r in policies} <= set(ids)
    starts = {r["policy_id"]: r["start_date"] for r in policies}
    for r in claims:
        assert dt.date(2026, 11, 1) <= r["reported_date"] <= dt.date(2026, 11, 30)
        assert r["reported_date"] >= starts[r["policy_id"]] + dt.timedelta(days=30)


def test_null_share_is_exact(contract):
    phones = [r["phone"] for r in generate_clean(contract)["customers"].typed]
    assert sum(p is None for p in phones) == round(0.08 * 600)


def test_weights_and_distributions_are_followed(contract):
    tables = generate_clean(contract)
    status = Counter(r["status"] for r in tables["policies"].typed)
    assert abs(status["active"] / 900 - 0.82) < 0.05
    premiums = [r["annual_premium"] for r in tables["policies"].typed]
    mean = sum(premiums) / len(premiums)
    sd = math.sqrt(sum((p - mean) ** 2 for p in premiums) / len(premiums))
    assert abs(mean - 540) < 25 and abs(sd - 190) < 25
    assert all(60 <= p <= 6000 for p in premiums)


def test_identity_values_cannot_reach_real_people(contract):
    customers = generate_clean(contract)["customers"].typed
    assert all(r["email"].rsplit("@", 1)[1] in {"example.com", "example.org", "example.net"} for r in customers)
    assert all(r["phone"].startswith("07700 900") for r in customers if r["phone"])
    assert all(r["postcode"].startswith("ZZ") for r in customers)
    emails = [r["email"] for r in customers]
    assert len(set(emails)) == len(emails)


def test_format_with_too_few_values_for_unique_rows_is_refused():
    c = parse_contract(
        {"tables": {"t": {"rows": 30, "columns": {"code": {"type": "string", "unique": True, "format": "C#"}}}}}
    )
    with pytest.raises(ContractError, match="too few"):
        generate_clean(c)


def test_output_folder_written_by_someone_else_is_not_overwritten(tmp_path, contract):
    (tmp_path / "keep.txt").write_text("mine")
    from data_forge.forge import OutputError

    with pytest.raises(OutputError, match="not empty"):
        forge(contract, tmp_path)
    assert (tmp_path / "keep.txt").read_text() == "mine"
