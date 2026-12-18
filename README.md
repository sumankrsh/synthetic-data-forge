# synthetic-data-forge

Generate test tables from a data contract, with known defects planted on purpose and an answer key, so you can measure what your data pipeline actually catches. It also checks that the test data doesn't copy real data.

![data-forge generates three related tables for a synthetic insurer from a data contract, plants 112 defects of 7 kinds plus 3 schema changes, and confirms the clean rows meet the contract. A typical hand-written validation step then rejects rows, and data-forge scores it: it caught 52 of 115 planted defects (45.2%), all the empty required fields and badly formatted values, but none of the duplicate records, orphan references or late records.](docs/demo.svg)

▶ [Watch the 55-second demo video](https://github.com/sumankrsh/synthetic-data-forge/releases/latest/download/demo.mp4)

## The problem

Data pipelines get tested with one of two kinds of data, and both are weak:

- **A copy of production, "masked".** Names and emails are replaced, but dates of birth, postcodes and amounts are kept. Those columns together can still point to a real person, and a masked copy often has a real email left in somewhere. It also only contains the defects production happened to have that week.
- **Hand-made fixtures.** A few rows written for each test. They cover the cases someone thought of, and nobody knows what share of real-world defects the pipeline would catch.

The questions a data lead actually needs answered are: *if a duplicate record, a reference to a policy that doesn't exist, or a claim dated before this month's batch arrives tomorrow, does the pipeline stop it?* and *is our test data safe to hand to a contractor?*

synthetic-data-forge starts from the data contract, the agreement about what the data must look like, and generates realistic related tables with no real data at all. It then plants defects in known rows, writes them to an answer key, and scores your pipeline's rejects against it. It runs offline with fixed rules, no model and no API key, and the same contract and seed always give the same files.

## Quickstart

```bash
git clone https://github.com/sumankrsh/synthetic-data-forge && cd synthetic-data-forge
pip install .
data-forge generate examples/insurance/contract.yaml -o out
```

The example contract describes a synthetic life insurer, Corvane Life: 600 customers, 900 policies and 400 claims reported in November 2026, with references between them. The command writes `out/customers.csv`, `out/policies.csv`, `out/claims.csv`, next month's policies file with its schema changed (`out/drift/policies.csv`), the answer key `out/defects.csv` and a `manifest.json` with the seed and file hashes. It ends with:

```
Planted 112 defects of 7 kinds
Schema drift: 3 changes in drift/policies.csv
Answer key: out/defects.csv
Clean rows meet the contract: 0 violations
Fidelity to the contract: 96.6 / 100
```

Then run the example pipeline, a typical hand-written validation step, and score it:

```bash
python examples/insurance/pipeline.py out caught.csv
data-forge score out --caught caught.csv
```

```
Caught 52 of 115 planted defects (45.2%)
kind              planted  caught  missed
missing_required       19      19       0
out_of_range           19       1      18
not_allowed            19      11       8
bad_format             19      19       0
duplicate_key          19       0      19
orphan_reference       13       0      13
late_record             4       0       4
schema_drift            3       2       1
False alarms: 0 clean rows rejected
```

The example pipeline checks that fields are filled and parse, but not ranges, references, duplicates or the batch window, and it tidies the case of category values, so `SCOTLAND` passes. Now you know exactly which checks to add.

Check a test dataset someone made by masking a copy of production:

```bash
data-forge privacy examples/insurance/masked_extract --real examples/insurance/reference --contract examples/insurance/contract.yaml
```

```
customers: 120 rows vs 450 real rows
  exact copies            0
  quasi copies           80  (rows 1, 2, 4, 5, ...)
  copied identifiers      3  (email)
  near copies            40  (33.3%, real rows 0.0%)
Privacy check failed: 0 exact copies, 80 quasi copies, 3 copied identifiers
```

It exits 1. 80 rows match a real customer on every column except name and email, 3 real email addresses were left in, and the other 40 rows are real customers with the date of birth moved by a few days. Both example folders are synthetic: `reference/` stands in for a production extract and `masked_extract/` for a masked copy of it, made by [examples/insurance/make_reference.py](examples/insurance/make_reference.py).

Finally, the whole picture in one page:

```bash
data-forge generate examples/insurance/contract.yaml -o out --real examples/insurance/reference --report report.html
```

This adds `Fidelity to examples/insurance/reference: 89.6 / 100` and `Privacy: 0 of 1,919 rows copy a real row`, and writes a single-file HTML report: the planted defects, the schema drift, the contract check, column-by-column fidelity to the contract and to the reference, and the privacy results. The reference comparison shows where the contract is wrong, not the generator: `annual_premium` scores 52.6 because the reference's premiums rise with age and cover, which the contract doesn't describe.

**Install:** the package is not on PyPI. Clone the repo and `pip install .`, or `pip install git+https://github.com/sumankrsh/synthetic-data-forge`.

## Features

- **Related tables from a contract.** Integer, number, string, date, datetime and boolean columns; uniform, normal and lognormal distributions; weighted categories; formats like `POL-######`; empty-value shares; references between tables; dates that fall a set number of days after another date, in the same table or the referenced one; a batch window.
- **Values that can't reach anyone.** Names come from a short made-up list, emails use the reserved `example.com`, `.org` and `.net` domains, phone numbers use the 07700 900xxx range Ofcom keeps for drama, and postcodes start with `ZZ`, which is not a UK postcode area.
- **Seven kinds of planted defect,** one per row and never on a key: empty required values, values out of range, category values not allowed (other casing, a typo, `N/A`, `unknown`), bad formats (dates as dd/mm/yyyy, emails with no @, amounts with a comma or £ sign), duplicate records, references to parents that don't exist, and records dated before the batch window. The default is 1 per 100 rows per kind; set a rate or exact counts per table.
- **Schema drift.** A second delivery of a table with columns renamed, added, dropped or written as another type (`175,000` instead of `175000`).
- **An answer key** with the file, row, column, key, original and planted value of every defect. The tests check that every planted defect really breaks the contract and that every other row meets it.
- **Pipeline scoring.** `data-forge score` reads your pipeline's rejects (`table,row`, plus `column` for schema problems), and reports caught and missed per kind, the missed rows, and clean rows rejected by mistake. `--fail-under 90` makes it a CI gate.
- **Privacy check** against a real sample, for generated data or any other test data: exact copies, quasi copies, copied identifiers and near copies, with a baseline for how close real rows are to each other. Exits 1 on any copy.
- **Fidelity** of each column to the contract and to a real sample, plus rows-per-parent for each reference and the gap in correlations between numeric columns.
- **Reproducible.** The same contract and seed give byte-identical files; `manifest.json` records the seed, the contract's SHA-256 and each file's SHA-256.
- **Reads `dq-contract` files** from [enterprise-data-skills](https://github.com/sumankrsh/enterprise-data-skills) as a single table. Drafted contracts need `min` and `max` added to date columns, and `semantic` or `format` on free-text columns for realistic values.

## How it works

```mermaid
flowchart LR
    C[Data contract<br/>YAML] --> G[Generate clean rows<br/>seeded, table by table]
    G --> V[Check clean rows<br/>against the contract]
    G --> D[Plant defects<br/>and schema drift]
    D --> F[CSV files +<br/>answer key]
    F --> P[Your pipeline]
    P --> S[score: caught,<br/>missed, false alarms]
    F --> Q[privacy and fidelity<br/>against a real sample]
    Q --> R[Report HTML / Markdown]
    S --> R
```

Tables are generated in reference order (customers before policies before claims), each from its own random stream derived from the seed and the table name, so adding a table doesn't change the others. The generator draws only from Python's `random.random()`, whose output for a given seed Python keeps stable between versions.

After the clean rows are written as text, the defects are planted in randomly chosen rows, one per row, never on a key column so references stay intact. Duplicate records are inserted after their source row, and every row number in the answer key is the row as it appears in the final file.

**Fidelity** uses two statistics, both from 0 (same) to 1 (nothing in common): the Kolmogorov-Smirnov statistic for numbers and dates, which is the largest gap between two cumulative distributions, and total variation distance for categories, which is half the sum of the differences in category shares. Against the contract, numbers are compared with the distribution the contract asks for, truncated to its min and max. A column's similarity is 1 minus the statistic; the score is the mean over scored columns, times 100. Keys, references, made-up identity values and dates shaped by `after` or the batch window are not scored.

**Privacy** sorts columns into ids (left out, because sequences overlap by chance), identifiers (names, emails, phones, addresses, from the contract's `semantic` or `pii`, or from the column name without a contract) and the rest. A *quasi copy* equals a real row on every column except ids and identifiers. A *near copy* is within 0.01 of a real row by mean per-column distance, where numbers and dates are compared by their rank in the real data and other values count 0 if equal and 1 if not. In a table with few columns, rows are close by chance, so near copies are shown next to how often real rows are that close to each other, and they warn rather than fail. Distances use the first 2,000 rows of each side.

All figures in this README come from running the commands above on the bundled examples.

## Configuration

The contract is the configuration. Validation keys follow the `dq-contract` format; the rest say how to generate.

An abridged example (the full one is [examples/insurance/contract.yaml](examples/insurance/contract.yaml)):

```yaml
forge: 1
name: corvane-life-policies
seed: 2026
defects: {rate: 0.01}                 # per kind, per table; 0 to plant none

tables:
  policies:
    rows: 900
    columns:
      policy_id: {type: string, unique: true, required: true, format: "POL-######"}   # # digit, ? letter
      customer_id: {type: integer, required: true, references: customers.customer_id}
      product: {type: string, required: true, allowed: [term_life, critical_illness], weights: [65, 35]}
      start_date: {type: date, required: true, min: 2023-01-01, max: 2026-10-31}
      annual_premium: {type: number, distribution: normal, mean: 540, sd: 190, min: 60, max: 6000}
      sum_insured: {type: number, distribution: lognormal, median: 175000, sigma: 0.55, decimals: 0}
  claims:
    rows: 400
    batch: {column: reported_date, from: 2026-11-01, to: 2026-11-30}
    defects: {late_record: 10, orphan_reference: 0}          # exact counts for this table
    columns:
      reported_date: {type: date, after: policies.start_date, within_days: [30, 1500]}
      handler: {type: string, semantic: person_name, null_pct: 20}

drift:
  policies: {rename: {annual_premium: premium_annual}, add: [broker_code], retype: [sum_insured], drop: []}
```

Column keys: `type`, `required`, `unique`, `min`, `max`, `allowed`, `weights`, `pattern`, `max_null_pct`, `null_pct`, `distribution` (`uniform`, `normal`, `lognormal`), `mean`, `sd`, `median`, `sigma`, `decimals`, `start` (first value of an integer key), `format`, `semantic` (`person_name`, `first_name`, `last_name`, `email`, `phone`, `postcode`, `street_address`, `city`, `company`, `text`), `references`, `after`, `within_days`, `true_pct`, `pii`, `description`. Unknown keys are rejected, so a typo can't silently switch something off. A string column with none of `allowed`, `format`, `semantic` or `references` gets random letters, and `generate` says so.

| Command | Does | Main options |
|---|---|---|
| `data-forge generate CONTRACT` | Writes the tables, drift files, answer key and manifest | `-o`, `--seed`, `--scale`, `--no-defects`, `--real`, `--report`, `--force` |
| `data-forge score FOLDER` | Scores a pipeline's rejects against the answer key | `--caught` (required), `--fail-under`, `--show` |
| `data-forge privacy FOLDER` | Checks test CSVs against real CSVs; exits 1 on copies | `--real` (required), `--contract`, `--near` |
| `data-forge fidelity FOLDER` | Column-by-column fidelity | `--contract`, `--real` |
| `data-forge report FOLDER` | One HTML or Markdown report with every check | `-o`, `--contract`, `--real`, `--caught` |
| `data-forge kinds` | Lists the defect kinds | |

Exit codes: 0 fine, 1 privacy copies found or `--fail-under` not met, 2 unusable input. `generate` refuses to write into a non-empty folder it didn't create unless you pass `--force`.

In CI, so a pipeline change can't quietly stop catching defects:

```yaml
- run: pip install git+https://github.com/sumankrsh/synthetic-data-forge
- run: data-forge generate contracts/policies.yaml -o testdata
- run: python -m mypipeline.validate testdata rejects.csv
- run: data-forge score testdata --caught rejects.csv --fail-under 95
```

## Limitations

- **Columns are generated independently.** Within a row, values don't depend on each other except through `after` and references. The example shows the cost: premiums in the reference rise with cover (correlation +0.63), in the generated data they don't. The fidelity report makes this visible; it doesn't fix it.
- **It doesn't learn from real data.** Distributions come from what you write in the contract. If you want a model trained on production data, use a library built for that, such as SDV, and run this tool's privacy check on its output.
- **The privacy check is a screen, not a guarantee.** It finds copies, quasi copies, copied identifiers and near copies against the sample you give it. It is not differential privacy, and a clean result against one sample says nothing about data you didn't supply.
- **CSV only.** No Parquet, databases or JSON. Values are written as text, dates in ISO format.
- **Defects are one per row and never on keys,** so it doesn't test rows with several problems at once or broken primary keys (other than duplicates).
- **Made-up identity values are simple.** UK-style names, phones and postcodes from short lists. Names repeat at scale; emails are made unique with a number.
- All organisations, people and figures in the examples are synthetic, made for this repository.

## More tools

Part of a small family of open-source tools for running AI and data with governance built in:

- **[ai-register](https://github.com/sumankrsh/ai-register)**: scans a codebase and keeps an AI inventory for EU AI Act and ISO/IEC 42001 reviews.
- **[mcp-gatekeeper](https://github.com/sumankrsh/mcp-gatekeeper)**: permissions, approvals and a tamper-evident audit log for MCP tool calls.
- **[enterprise-data-skills](https://github.com/sumankrsh/enterprise-data-skills)**: everyday data checks (SQL review, profiling, PII scans, model cards) for people and agents.
- **[agentbreak](https://github.com/sumankrsh/agentbreak)**: tests whether an attack makes an AI agent take an unauthorised action.
- **[prompt-ci](https://github.com/sumankrsh/prompt-ci)**: keeps prompts as owned, versioned and tested code, with a CI gate on changes.
- **[ai-policy-lint](https://github.com/sumankrsh/ai-policy-lint)**: checks agent configs, MCP configs and prompts against your company's AI policy.
- **[agent-crashlab](https://github.com/sumankrsh/agent-crashlab)**: injects tool failures into an agent and counts what it does twice.
- **[model-cost-pilot](https://github.com/sumankrsh/model-cost-pilot)**: routes each kind of request to the cheapest model that still passes your checks.
- **[contextlens](https://github.com/sumankrsh/contextlens)**: shows what each LLM call's context window held and where tokens were wasted.
- **[meeting-to-actions](https://github.com/sumankrsh/meeting-to-actions)**: turns meeting transcripts into owned, dated actions with the quote behind each one.
- **[model-card-generator](https://github.com/sumankrsh/model-card-generator)**: model cards and model-risk summaries computed from your predictions, with a CI check for missing sections.
- **[underwriting-intake-agent](https://github.com/sumankrsh/underwriting-intake-agent)**: submission intake with source lines, authority checks and a named human decision.
- **[ai-incident-desk](https://github.com/sumankrsh/ai-incident-desk)**: an AI incident register with EU AI Act reporting clocks and a tamper-evident log.
- **[mcp-lockfile](https://github.com/sumankrsh/mcp-lockfile)**: pins MCP tool definitions and fails when they change or hide instructions.
- **[agent-blast-radius](https://github.com/sumankrsh/agent-blast-radius)**: maps what each AI agent can reach and flags toxic combinations of access.
- **[decision-ledger](https://github.com/sumankrsh/decision-ledger)**: tamper-evident records of AI-assisted decisions, human reviews and outcomes.
- **[ai-disclosure-check](https://github.com/sumankrsh/ai-disclosure-check)**: checks that chatbots say they are AI, generated media carries a mark, and AI-written articles are labelled.
- **[rag-index-audit](https://github.com/sumankrsh/rag-index-audit)**: a quality gate for the documents behind a RAG system.
- **[fria-kit](https://github.com/sumankrsh/fria-kit)**: fundamental rights impact assessments without the blank page.
- **synthetic-data-forge**: this tool, privacy-safe test data from a data contract.

See [github.com/sumankrsh](https://github.com/sumankrsh) for newer tools.

## Credits

No code was adapted from other projects. The statistics (Kolmogorov-Smirnov, total variation distance, Pearson correlation, distance to the closest record) are standard and written from scratch here. Faker and Mimesis make realistic single values, and SDV learns a model from real tables; this tool sits beside them, generating from the contract with a defect answer key. The contract format extends the `dq-contract` skill in enterprise-data-skills.

## Licence

MIT. See [LICENSE](LICENSE).
