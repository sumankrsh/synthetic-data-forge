from __future__ import annotations

import pytest
import yaml

from data_forge.contract import ContractError, parse_contract

from .conftest import CONTRACT


def base():
    return yaml.safe_load(CONTRACT.read_text())


def test_example_contract_loads_in_dependency_order(contract):
    assert contract.order() == ["customers", "policies", "claims"]
    assert contract.tables["claims"].batch.column == "reported_date"
    assert contract.tables["policies"].key == "policy_id"
    assert contract.drift["policies"]["rename"] == {"annual_premium": "premium_annual"}


def test_unknown_key_is_rejected_with_its_path():
    data = base()
    data["tables"]["customers"]["columns"]["region"]["alowed"] = ["x"]
    with pytest.raises(ContractError, match=r"tables.customers.columns.region: unknown key 'alowed'"):
        parse_contract(data)


@pytest.mark.parametrize(
    "column, message",
    [
        ({"type": "text"}, "must be one of"),
        ({"type": "number", "distribution": "normal", "mean": 3}, "positive sd"),
        ({"type": "number", "unique": True, "min": 0, "max": 9}, "unique values"),
        ({"type": "integer"}, "needs min and max"),
        ({"type": "string", "allowed": ["a", "b"], "weights": [1]}, "one weight per allowed"),
        ({"type": "string", "required": True, "null_pct": 5}, "required column"),
        ({"type": "date", "min": "2026-02-30", "max": "2026-03-01"}, "must be a date"),
        ({"type": "string", "format": "ABC"}, "# for a digit"),
    ],
)
def test_bad_columns_are_rejected(column, message):
    data = {"tables": {"t": {"rows": 5, "columns": {"c": column}}}}
    with pytest.raises(ContractError, match=message):
        parse_contract(data)


def test_reference_must_point_at_a_unique_column():
    data = base()
    data["tables"]["policies"]["columns"]["customer_id"]["references"] = "customers.region"
    with pytest.raises(ContractError, match="must be unique"):
        parse_contract(data)


def test_reference_cycle_is_rejected():
    data = {
        "tables": {
            "a": {
                "columns": {
                    "id": {"type": "integer", "unique": True},
                    "b_id": {"type": "integer", "references": "b.id"},
                }
            },
            "b": {
                "columns": {
                    "id": {"type": "integer", "unique": True},
                    "a_id": {"type": "integer", "references": "a.id"},
                }
            },
        }
    }
    with pytest.raises(ContractError, match="cycle"):
        parse_contract(data)


def test_after_another_table_needs_a_reference_to_it():
    data = base()
    del data["tables"]["claims"]["columns"]["policy_id"]
    with pytest.raises(ContractError, match="exactly one reference to policies"):
        parse_contract(data)


def test_drift_must_name_real_columns():
    data = base()
    data["drift"]["policies"]["retype"] = ["premium"]
    with pytest.raises(ContractError, match="no column called 'premium'"):
        parse_contract(data)


def test_dq_contract_format_is_read_as_one_table():
    data = {
        "contract": "customers",
        "version": 1,
        "owner": "Customer data team",
        "description": "Drafted from a sample file.",
        "source": "customers_2026_09.csv",
        "allow_extra_columns": False,
        "row_count": {"min": 1, "max": 1000000},
        "columns": {
            "customer_id": {"type": "integer", "required": True, "unique": True},
            "segment": {"type": "string", "allowed": ["consumer", "small_business"]},
            "monthly_spend": {"type": "number", "min": 0, "max": 5000},
        },
    }
    c = parse_contract(data)
    assert list(c.tables) == ["customers"]
    assert c.tables["customers"].rows == 1000
