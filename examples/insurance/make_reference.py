"""Make the two example datasets the privacy and fidelity checks are compared against.

* reference/: stands in for a production extract. It is synthetic too, made here by a
  different process from the contract (premiums depend on age, cover and smoking, which
  the contract does not model), so the fidelity check has real differences to find.
  Its phone numbers are in 01632 960xxx, another range Ofcom keeps for drama.
* masked_extract/: stands in for a test dataset made the risky way, by copying the
  reference and masking names and emails. Some rows keep a real email by mistake, and
  some have their dates of birth shifted by a few days.

Run from the project root:  python examples/insurance/make_reference.py
The output is committed, so you only need this to see how the examples were made.
"""

from __future__ import annotations

import csv
import datetime as dt
import math
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIRST = "Aled Briony Cormac Delyth Euan Ffion Gethin Hollis Isla Jago Kenna Lowri Morven Niamh Oisin Peran Rhona Struan Tegan".split()
LAST = "Aldous Bracegirdle Cardew Dimmock Etheridge Fothergill Grimshaw Haverfield Inglis Jobling Kitteridge Loxley".split()
REGIONS = ["North", "Midlands", "London", "South East", "South West", "Wales", "Scotland"]


def write(path: Path, header: list[str], rows: list[list]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)


def main() -> None:
    r = random.Random(7)
    customers = []
    for i in range(450):
        first, last = r.choice(FIRST), r.choice(LAST)
        dob = dt.date(1945, 1, 1) + dt.timedelta(days=r.randint(0, 22000))
        customers.append(
            [
                700001 + i,
                f"{first} {last}",
                f"{first.lower()}.{last.lower()}{i}@example.org",
                f"01632 960{r.randint(0, 999):03d}" if r.random() > 0.1 else "",
                dob.isoformat(),
                f"ZZ{r.randint(1, 99)} {r.randint(0, 9)}{r.choice('ABDEFGHJLNPQRSTUWXYZ')}{r.choice('ABDEFGHJLNPQRSTUWXYZ')}",
                r.choices(REGIONS, weights=[22, 18, 10, 16, 12, 10, 12])[0],
                "true" if r.random() < 0.19 else "false",
            ]
        )
    header_c = ["customer_id", "full_name", "email", "phone", "date_of_birth", "postcode", "region", "smoker"]
    write(HERE / "reference" / "customers.csv", header_c, customers)

    policies = []
    for _ in range(700):
        cust = r.choice(customers)
        age = (dt.date(2026, 12, 1) - dt.date.fromisoformat(cust[4])).days / 365.25
        product = r.choices(["term_life", "critical_illness", "income_protection"], weights=[60, 28, 12])[0]
        cover = round(min(2_000_000, max(10_000, 160_000 * math.exp(r.gauss(0, 0.5)))))
        rate = (0.0012 + 0.00009 * max(0, age - 25)) * (1.7 if cust[7] == "true" else 1.0)
        premium = max(60.0, cover * rate * r.uniform(0.8, 1.2) / 2)
        start = dt.date(2023, 1, 1) + dt.timedelta(days=r.randint(0, 1399))
        status = r.choices(["active", "lapsed", "cancelled"], weights=[85, 10, 5])[0]
        policies.append(
            [f"POL-{r.randint(0, 999999):06d}", cust[0], product, start.isoformat(), cover, f"{premium:.2f}", status]
        )
    header_p = ["policy_id", "customer_id", "product", "start_date", "sum_insured", "annual_premium", "status"]
    write(HERE / "reference" / "policies.csv", header_p, policies)

    claims = []
    for i in range(250):
        pol = r.choice(policies)
        reported = dt.date(2026, 11, 1) + dt.timedelta(days=r.randint(0, 29))
        kind = r.choices(["death", "terminal_illness", "critical_illness", "income_loss"], weights=[20, 6, 50, 24])[0]
        amount = min(1_500_000, max(500, 30_000 * math.exp(r.gauss(0, 1.0))))
        handler = f"{r.choice(FIRST)} {r.choice(LAST)}" if r.random() > 0.25 else ""
        claims.append([9000001 + i, pol[0], reported.isoformat(), kind, f"{amount:.2f}", handler])
    write(
        HERE / "reference" / "claims.csv",
        ["claim_id", "policy_id", "reported_date", "claim_type", "claim_amount", "handler"],
        claims,
    )

    # The masked copy: names and emails replaced, everything else kept.
    masked = []
    for i, c in enumerate(customers[:120]):
        row = list(c)
        row[0] = 300001 + i
        row[1] = f"Customer {i + 1}"
        if i % 40 != 7:  # rows 8, 48 and 88 keep their real email by mistake
            row[2] = f"customer{i + 1}@example.com"
        row[3] = ""
        if i % 3 == 2:  # every third row has its date of birth shifted by up to a week
            dob = dt.date.fromisoformat(row[4]) + dt.timedelta(days=r.choice([-7, -5, -3, 2, 4, 6]))
            row[4] = dob.isoformat()
        masked.append(row)
    write(HERE / "masked_extract" / "customers.csv", header_c, masked)
    print("wrote examples/insurance/reference/ and examples/insurance/masked_extract/")


if __name__ == "__main__":
    main()
