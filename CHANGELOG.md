# Changelog

## 0.1.0 (2026-12-18)

First release.

- `generate`: related CSV tables from a data contract (distributions, weighted categories, formats, references, date ordering, a batch window), seeded and reproducible, with a manifest of the seed and file hashes.
- Seven kinds of planted defect (empty required values, out of range, values not allowed, bad formats, duplicate records, orphan references, late records) and schema drift (rename, add, drop, retype), all listed in an answer key.
- A check that every clean row meets the contract and every planted defect breaks it.
- `score`: a pipeline's rejects against the answer key, per kind, with missed rows and false alarms, and a `--fail-under` gate.
- `privacy`: exact copies, quasi copies, copied identifiers and near copies against a real sample, with a real-to-real baseline; exits 1 on copies.
- `fidelity`: column-by-column similarity to the contract and to a real sample (Kolmogorov-Smirnov and total variation distance), rows per parent and correlation gaps.
- `report`: single-file HTML or Markdown with every check.
- Reads single-table `dq-contract` files from enterprise-data-skills.
- Synthetic insurance example: a contract, a reference sample, a masked extract and a typical validation script.
