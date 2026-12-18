"""A typical hand-written validation step, of the kind many pipelines have.

It checks that required fields are filled, dates and amounts parse, amounts are
positive, dates of birth are not in the future, and categories are known (after
tidying their case). It also compares each file's header with the expected columns.
It does not check references between tables, duplicates or the batch window.

It writes every row it rejects to a CSV (table,row,column,reason), which
`data-forge score` compares with the answer key.

Run from the project root:
    python examples/insurance/pipeline.py out caught.csv
"""

from __future__ import annotations

import csv
import datetime as dt
import sys
from pathlib import Path

EXPECTED = {
    "customers": ["customer_id", "full_name", "email", "phone", "date_of_birth", "postcode", "region", "smoker"],
    "policies": ["policy_id", "customer_id", "product", "start_date", "sum_insured", "annual_premium", "status"],
    "claims": ["claim_id", "policy_id", "reported_date", "claim_type", "claim_amount", "handler"],
}
REQUIRED = {
    "customers": ["customer_id", "full_name", "date_of_birth", "postcode", "region", "smoker"],
    "policies": ["policy_id", "customer_id", "product", "start_date", "sum_insured", "annual_premium", "status"],
    "claims": ["claim_id", "policy_id", "reported_date", "claim_type", "claim_amount"],
}
DATES = {"customers": ["date_of_birth"], "policies": ["start_date"], "claims": ["reported_date"]}
AMOUNTS = {"policies": ["sum_insured", "annual_premium"], "claims": ["claim_amount"]}
KNOWN = {
    ("customers", "region"): {"north", "midlands", "london", "south east", "south west", "wales", "scotland"},
    ("policies", "product"): {"term life", "critical illness", "income protection"},
    ("policies", "status"): {"active", "lapsed", "cancelled"},
    ("claims", "claim_type"): {"death", "terminal illness", "critical illness", "income loss"},
}
TODAY = dt.date(2026, 12, 1)


def check_row(table: str, row: dict[str, str]) -> tuple[str, str] | None:
    for col in REQUIRED[table]:
        if not row.get(col, "").strip():
            return col, "required field is empty"
    for col in DATES.get(table, []):
        try:
            day = dt.date.fromisoformat(row[col])
        except ValueError:
            return col, "not a date"
        if col == "date_of_birth" and day > TODAY:
            return col, "date of birth in the future"
    for col in AMOUNTS.get(table, []):
        try:
            if float(row[col]) <= 0:
                return col, "amount is not positive"
        except ValueError:
            return col, "not a number"
    for (t, col), known in KNOWN.items():
        if t == table and row[col].strip().lower().replace("_", " ") not in known:
            return col, f"unknown value {row[col]!r}"
    return None


def main(folder: str, out: str) -> None:
    rejects = []
    for table, expected in EXPECTED.items():
        for path in (Path(folder) / f"{table}.csv", Path(folder) / "drift" / f"{table}.csv"):
            if not path.exists():
                continue
            with path.open(newline="", encoding="utf-8") as fh:
                reader = csv.DictReader(fh)
                header = reader.fieldnames or []
                for col in header:
                    if col not in expected:
                        rejects.append([table, "", col, f"unexpected column in {path.name}"])
                for col in expected:
                    if col not in header:
                        rejects.append([table, "", col, f"missing column in {path.name}"])
                if path.parent.name == "drift":
                    continue  # a file with the wrong header is quarantined whole
                for i, row in enumerate(reader, start=1):
                    problem = check_row(table, row)
                    if problem:
                        rejects.append([table, i, *problem])
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["table", "row", "column", "reason"])
        w.writerows(rejects)
    print(f"Rejected {len(rejects)} rows or columns; wrote {out}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: python examples/insurance/pipeline.py OUT_FOLDER CAUGHT_CSV")
    main(sys.argv[1], sys.argv[2])
