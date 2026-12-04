# DE Arsenal

**Data pipelines you can stop, rerun, and review before they publish.**

DE Arsenal ingests files, APIs and databases into Parquet, transforms them with DuckDB, and
shows what a new batch would change before it replaces anything. A run killed halfway picks
up where it stopped without duplicating a row. Pipelines are YAML files on one machine; there
is no server to run.

**English** | [한국어](README.ko.md)

[![PyPI](https://img.shields.io/pypi/v/de-arsenal?label=de-arsenal)](https://pypi.org/project/de-arsenal/)
[![Python](https://img.shields.io/pypi/pyversions/de-arsenal)](https://pypi.org/project/de-arsenal/)
[![CI](https://github.com/KooEric/de-arsenal/actions/workflows/ci.yml/badge.svg)](https://github.com/KooEric/de-arsenal/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

## Try it in a minute

```bash
uv tool install de-arsenal          # or: pip install de-arsenal
arsenal init csv-cleanup            # scaffolds a project with a sample CSV in input/
arsenal run                         # ingest, then transform
arsenal query "SELECT * FROM './data/clean/*.parquet' LIMIT 10"
```

The sample has four rows with one exact duplicate and zip codes that start with `0`. The
result has three rows, and the zip codes keep their leading zeros:

```text
┌───────┬──────────┬─────────┬────────┐
│  id   │ customer │   zip   │ amount │
├───────┼──────────┼─────────┼────────┤
│     1 │ Alice    │ 02139   │   42.5 │
│     2 │ Bob      │ 94105   │   17.0 │
│     3 │ Carol    │ 01234   │  99.99 │
└───────┴──────────┴─────────┴────────┘
```

CI runs the same `init` and `run` on every change (`tests/e2e/test_recipes.py`). To use your
own data, replace `input/sample.csv`.

## Why people use it

- **Kill it any time.** Each page, file or batch is recorded when its write finishes. Stop a
  run with Ctrl-C or `kill -9` and run it again: finished units are skipped. In four
  crash-injected experiments on real APIs and data, reruns ended with **0** duplicate or
  missing rows ([Tested on real data](#tested-on-real-data)).
- **See the change before it lands.** `arsenal dataset preview` counts the rows a new batch
  would add, remove and update, with before and after values, and `apply` publishes exactly
  what you saw or refuses.
- **No silent successes.** A path that matches no files, a paging mode that cannot work with
  its parameter, and columns whose type differs between files are errors or warnings. Five
  real-data bugs that once ended in "success" are now tests.
- **Nothing hidden.** Specs are plain YAML, `gladius compile` prints the DuckDB SQL a
  transform will run, and every output is an ordinary file in your working directory.
- **Fast on a laptop.** 9.55M rows loaded in 4.0 s and 19.7M rows transformed in 6 s on a
  4 vCPU machine.

What is and is not guaranteed, per sink and per tool, is in [docs/08-limits.md](docs/08-limits.md).
It is a single-node tool, and there is no comparison with other tools yet.

## Four ways to use it

| You have | Use | Section |
|---|---|---|
| Sources to collect and clean on a schedule | A project of YAML specs, run with `arsenal run` | [Try it in a minute](#try-it-in-a-minute), then [Examples](#examples) |
| Files or a table snapshot that must be reviewed before they replace the published result | `arsenal dataset`, no YAML | [Review, then publish](#review-then-publish) |
| A SQL change, often written by an AI, that you need to check against real data | `libra diff` (new in 1.0) | [Check what a SQL change does to the data](#check-what-a-sql-change-does-to-the-data) |
| A request in plain words | The agent skills, which write and run the specs for you | [Describe it to an agent](#describe-it-to-an-agent) |

All of them write ordinary files in the working directory: specs, output and bookkeeping.

## Part of a family: check what AI changed before you trust it

DE Arsenal and [arche](https://github.com/KooEric/arche) are built around one idea: **check
what AI changed in your code and data before you trust it.**

| Question | Tool |
|---|---|
| Where does this code change reach? Which files, tables and columns? | **arche**: a source-backed map of the repository, with column lineage and change impact |
| How much did that SQL change move the result data? | **libra** (`de-libra`): runs the old and new SQL inside your warehouse and compares the results |
| Is the checked data safe to publish and keep running? | **arsenal**: review-then-publish datasets and pipelines that resume without duplicates |

Each tool works on its own. Together, arche finds the columns a change touches, libra
measures what happened to them, and arsenal publishes only what you reviewed.

## Review, then publish

For a folder of CSV, JSONL, Parquet or Excel files that keeps changing, `arsenal dataset` shows
what the new files would change before anything is replaced. Use one working directory
per dataset.

```bash
arsenal dataset preview --files 'input/*.csv' --key id    # writes nothing; prints the change and a version
arsenal dataset apply   --files 'input/*.csv' --key id --expect <version>
arsenal dataset preview                                    # later runs reuse the saved rules
arsenal status                                             # last success, data period, any failure
```

The preview compares the files with the last publication and counts rows `added`,
`removed` and, with `--key`, `updated` with their before and after values. `apply`
replaces the whole published snapshot in one transaction (`.arsenal/dataset.duckdb`,
table `published`). `--expect` refuses the apply if the files or the publication changed
after the preview you looked at.

| Option | Effect |
|---|---|
| `--key <column>` | Rows are matched on this column, so edits show as `updated`. It must be unique and never empty |
| `--distinct` | Keep one copy of rows that are identical in every column. Without it, repeated rows are kept |
| `--time-column <column>` | Report the first and last timestamp the data covers |
| `--measure <column>` | Report the total of a numeric column and how it changed |
| `--max-age-hours <n>` | `arsenal status` exits 1 when changed input has not been published for this long |
| `--postgres-table <schema.table>` with `--postgres-dsn-env <VAR>` | `apply` also replaces that Postgres table's rows with the snapshot, in one transaction. Needs `de-arsenal[postgres]`; the schema must exist |

- Excel workbooks (`.xlsx`, `.xlsm`, `.xlsb`, `.xls`) need `de-arsenal[excel]`. The first
  sheet is read as text, like CSV, so leading zeros survive. `~$` lock files are skipped.
- A file removed from the folder drops out of the next publication. A row deleted at the
  source is reported as `removed`.
- A failed or refused apply keeps the last successful publication. `arsenal status`
  reports `failed` until the next successful apply.
- With `--postgres-table`, the Postgres table is written first. If that fails, the apply
  fails and both the Postgres table and the local publication keep the previous
  snapshot; the error never shows the DSN. Views and grants on the table survive each
  publication. An existing table must already have the snapshot's columns and types. The
  one gap, a local commit failing right after Postgres committed, is in
  [docs/08-limits.md](docs/08-limits.md).
- Columns or types that differ from the published ones are refused. A column that is
  empty in every row of one snapshot is not a type change.
- With `de-arsenal[catalog]`, `aquila scan` then
  `aquila lineage published --direction up --format mermaid` draws the path from input
  to publication with its row count, data period and latest attempt.

To publish a database table this way, export it as a snapshot file first. The
[Cloudflare D1 example](examples/real-world/d1-snapshot/README.md) has a read-only
exporter and the record of a run against a production table.

## Check what a SQL change does to the data

An AI assistant edits a JOIN or a `SUM`, the tests pass, and nobody can say what happened to
the numbers. `libra diff` (package `de-libra`, new in 1.0) runs the old and the new SQL
**inside your warehouse** and brings back only aggregate differences: row counts, duplicate
keys, and how many values changed in each column. No raw rows leave the warehouse by default.

```bash
uv tool install de-libra
libra diff --before old.sql --after new.sql --key o_orderkey --engine databricks
```

A real run on a Databricks serverless SQL warehouse against `samples.tpch`, where the new
query added a LEFT JOIN to `lineitem`:

```text
rows                      102,941 -> 191,045 (+88,104)
o_orderkey duplicates     0 -> 88,104
keys not compared         88,104 (duplicated on a side)
  o_totalprice            14,837 changed, total 15,561,679,365.10 -> 33,620,449,108.80
```

The JOIN fanned every multi-line order out into duplicates, and total revenue more than
doubled. Tests that only check the query runs would pass.

- **Points at the line.** Give it two arche snapshots (`--arche DIR --arche-base DIR`) and each
  difference names the code change that likely caused it, such as
  `<- likely models/orders.sql:7 (added: JOIN key orders.order_id, refunds.order_id)`. These
  links come from static analysis: candidates, not proof, and the output says so.
- **Inputs:** a file compared against a Git revision (`--git main`), or two files
  (`--before`/`--after`). `--where` narrows both sides to the same slice.
- **Engines:** DuckDB, Databricks and Snowflake, each verified with a real run (Databricks Free
  Edition and a Snowflake trial on the TPC-H samples). Keys and contract columns match
  case-insensitively, so `--key o_orderkey` finds Snowflake's `O_ORDERKEY`.
- **CI and agents:** `--fail-on 'dup_keys>0'` exits non-zero, and `--format text|json|markdown`
  gives a PR comment or an agent the same numbers.
- **Grades both sides.** `--contract orders.yaml` (types, nullability, uniqueness, ranges,
  accepted values) counts each rule in the warehouse for the old and new result and grades
  them on Censor's A+ to F scale: `contract orders  10/10 (A+) -> 8/10 (B)`, then
  `broken: order_id unique  0 -> 173 violating`. `--fail-on 'contract_broken>0'` stops CI on it.
- **Offline report.** `--html report.html` writes one file, light or dark. Every number comes
  from embedded JSON; notes you or an agent add (`--notes`) sit in a box marked "not measured".

Setup for each engine and the full run: [packages/libra/README.md](packages/libra/README.md).

## Describe it to an agent

> Combine the Excel files in this folder into one table and remove the duplicates.

The agent skills inspect the data, write the specs, run them and report in row counts.
The specs stay ordinary YAML: you can edit them by hand, and `arsenal check` validates
every spec without running anything.

```text
/plugin marketplace add KooEric/de-arsenal
/plugin install de-arsenal@de-arsenal
```

That installs twelve skills in Claude Code, one per pipeline stage: `start`, `ingest`,
`stream`, `transform`, `dispatch`, `trust`, `detect`, `evaluate`, `verify`, `ask`, `operate`
and `doctor`. The same guides build into a portable skill for ChatGPT, Claude and Codex, and
into an `AGENTS.md` and Cursor rules for Codex, Cursor, Copilot and agents driven by a
local model. Setup, and what has and has not been run, are in
[plugins/de-arsenal/README.md](plugins/de-arsenal/README.md). For recurring work, keep
the project on the machine that runs the job.

## Tools

`arsenal` runs a whole project. Each tool underneath also installs and runs on its own,
and they exchange data only as Parquet files.

| Tool | Does | Package | Status |
|---|---|---|---|
| **Arsenal** | Project CLI: `init`, `check`, `run`, `status`, `query`, `peek` (masked preview); `dataset` to review and publish files; three starter recipes | `de-arsenal` | stable |
| **Pugio** | Ingestion: REST, CSV/JSONL/Excel, databases, dlt sources → Parquet, DuckDB, Postgres, S3/GCS, Redshift and Iceberg (both experimental). `pugio transfer`: Hive/Redshift query → S3 → Redshift `COPY` without pulling rows through ([experimental](examples/transfer/README.md)) | `pugio` | stable |
| **Gladius** | YAML transforms compiled to DuckDB SQL; incremental runs, Python UDFs, ad-hoc queries | `de-gladius` | stable |
| **Libra** | Data diff for SQL changes: runs the old and new SQL inside DuckDB, Databricks or Snowflake and returns only aggregate differences (row counts, duplicate keys, changed values); with two arche snapshots, names the code change that likely caused each one. New in 1.0 | `de-libra` | experimental |
| **Onager** | Small-file compaction and isolated backfills for local Parquet | `de-onager` | beta |
| **Scutum** | Library: Arrow data contracts and a file lock (used by Pugio) | `de-scutum` | beta |
| **Scorpio** | Library: freshness checks and stream health (used by `status` commands) | `de-scorpio` | beta |
| **Spatha** | Library: pick runnable tasks from dependencies, signals, priority and time windows. No scheduler daemon | `spatha` | beta |
| **Hasta** | Streaming: polling microbatches from a cursor API, Postgres outbox CDC | `de-hasta` | beta |
| **Ballista** | Runs a Gladius transform on Spark/Kubernetes and commits to Iceberg | `de-ballista` | beta |
| **Aquila** | Catalog in one SQLite file: datasets, schema history, lineage (including `arsenal dataset` publications), contracts, tags | `de-aquila` | preview |
| **Augur** | Natural-language questions to SQL, with an eval harness; Claude, OpenAI or a local model | `de-augur` | experimental |
| **Pilum** | Reverse ETL: send changed records to HTTP endpoints and Slack, once per change | `de-pilum` | experimental |
| **Censor** | Audit: grades a project from its files (specs, validation rules, literal secrets, schedule, agent setup) and, with `--tier standard`, from its run state and data (failed units, freshness, duplicate keys, NULLs). Audits a bare file, DuckDB or Postgres dataset too. Read-only; names what to fix. Also runs as `arsenal eval` | `de-censor` | experimental |
| **Vigil** | Detection: runs rule files (YAML with one SELECT and fixture cases) over a normalized security-log table, records each alert once, and reports ATT&CK techniques that have no rule. Rules without tests fail `vigil test`. Ships with a CloudTrail recipe | `de-vigil` | experimental |

**stable**: YAML fields are only added within a minor series, and state files migrate
forward. **beta**: works and is tested, but has little use outside this repo.
**preview / experimental**: formats and commands may change in any release.
The project is pre-1.0 and has no long-term API commitment; see the
[CHANGELOG](CHANGELOG.md).

## Install

| You want | Install |
|---|---|
| Ingest, transform, query, recipes | `uv tool install de-arsenal` |
| …plus Excel input (`.xlsx`, `.xlsm`, `.xlsb`, `.xls`) | `uv tool install "de-arsenal[excel]"` |
| …plus a Postgres sink, or `arsenal dataset` publishing to Postgres | `uv tool install "de-arsenal[postgres]"` |
| …plus a Redshift sink | `uv tool install "de-arsenal[redshift]"` |
| …plus Hive as a `pugio transfer` source | `uv tool install "de-arsenal[redshift,hive]"` |
| …plus an Iceberg sink (readable from Trino) | `uv tool install "de-arsenal[iceberg]"` |
| …plus streaming and CDC (Hasta) | `uv tool install "de-arsenal[streaming]"` |
| …plus Spark-on-Kubernetes runs (Ballista) | `uv tool install "de-arsenal[distributed]"` |
| …plus the catalog (Aquila) | `uv tool install "de-arsenal[catalog]"` |
| …plus reverse ETL (Pilum) | `uv tool install "de-arsenal[dispatch]"` |
| …plus project audits with `arsenal eval` (Censor) | `uv tool install de-arsenal --with de-censor` |
| Checking a SQL change against warehouse data (Libra) | `uv tool install de-libra` |
| …plus detection rules over security logs (Vigil) | `uv tool install de-vigil` |
| …plus dbt or dlt projects | `"de-arsenal[dbt]"` · `"de-arsenal[dlt]"` |
| A single tool | `pip install pugio` · `de-gladius` · `de-hasta` · `de-aquila` · `de-pilum` · `de-censor` · `de-vigil` · … |

The base install does not pull in Spark, Kubernetes, Iceberg or Postgres drivers
(`packages/arsenal/tests/test_base_install.py` checks this).
Installing `de-arsenal` also puts `pugio` and `gladius` on PATH (0.6.15+), so `pugio status` and
`arsenal collect status` both work. On 0.6.14 and earlier, `uv tool install de-arsenal` exposed only
`arsenal`; use `arsenal collect …` and `arsenal transform …` there.
From source: clone, `uv sync`, and prefix commands with `uv run`.

## Examples

Every block below runs from a clone of this repository.

**Ingest and transform, offline** ([examples/quickstart](examples/quickstart)):

```bash
cd examples/quickstart
pugio run collect.yaml                 # orders.csv → ./data/orders
gladius compile transform.yaml         # print the SQL
gladius run transform.yaml             # → ./data/orders_clean
gladius query "SELECT * FROM './data/orders_clean/*.parquet'"
```

**Ingest from a REST API** (needs a GitHub token):

```bash
export GITHUB_TOKEN=ghp_...
pugio run examples/github-issues.yaml
pugio status examples/github-issues.yaml --cost --max-age-seconds 86400
```

**Stream from a cursor API** (`[streaming]`):

```bash
python examples/hasta/fake_orders_api.py &
hasta run examples/hasta/orders-stream.yaml      # Ctrl-C commits the batch in flight
hasta checkpoint show examples/hasta/orders-stream.yaml
```

**Send changed records to an endpoint** (`[dispatch]`):

```bash
python examples/pilum/fake_alerts_api.py &
export ALERTS_URL=http://127.0.0.1:8766/alerts
pilum plan examples/pilum/alerts.yaml            # what would be sent; sends nothing
pilum run examples/pilum/alerts.yaml             # sends 2 records
pilum run examples/pilum/alerts.yaml             # sends nothing: nothing changed
```

**Catalog a project** (`[catalog]`), from any project directory that has run:

```bash
aquila scan
aquila search orders
```

Ballista needs a Kubernetes cluster, object storage and an Iceberg catalog; its setup is
in [packages/ballista/README.md](packages/ballista/README.md).

To run a project on a schedule (cron, GitHub Actions, containers), start from
[examples/deploy](examples/deploy).

Recipes for `arsenal init`: `csv-cleanup` (folder of CSVs → dedup and cast),
`github-issues` (REST API → clean table), `api-to-postgres` (REST API → validation →
Postgres upsert, needs `[postgres]`).

## Security model

DE Arsenal sends data off your machine on four paths, and all four go through one set of
deterministic rules in `arsenal_core.security`. Each column is classified `sensitive`,
`categorical`, `free_text` or `plain` from its name, its type and a sample of its values. A
`sensitive` value does not leave on these paths unless a file you wrote allows it, and
`censor` shows the evidence. Each "masked" or "held back" below has a test.

| Path | What leaves | What is held back |
|---|---|---|
| **LLM prompts** (Augur) | Table and column names, types, and sample values of `categorical` columns | Samples of every other column are neither stored in `catalog.json` nor sent. A categorical sample over 100 characters, or matching a PII or secret pattern, or looking like a prompt injection, is dropped. When Augur sends a failed query back for repair, the DuckDB error's quoted values are masked (identifiers from the catalog and the SQL stay), and so are secrets and PII. `augur index --no-samples` stores no samples at all |
| **Agent previews** (`arsenal peek`) | Column type, class and NULL share, min/max of `plain` columns, a few sample rows | Sensitive cells show `***`. Free text is cut at 40 characters with PII and secrets masked, and text that looks like a prompt injection shows only `[의심 텍스트 생략: N자]`. Control and bidi characters become spaces. The agent guides preview rows with `arsenal peek` only; `--show-sensitive` is for a person at a terminal |
| **Errors and logs** | Error text | Hasta, Pilum, the Pugio Redshift sink and Censor's Postgres target mask the credentials they hold (resolved `${ENV}` values, URL and DSN passwords) with one shared `redact`. DuckDB errors from `arsenal peek`, `augur index` and Augur's repair prompt and trace keep their first line only, with quoted values, PII and secret patterns masked; a Pilum source error keeps its first line with PII and secret patterns masked. `pilum plan` shows non-plain sample keys the way `peek` shows cells (a sensitive key is `***`) |
| **Pilum endpoints** | The whole record when the spec has no `body` or `text`; otherwise every `{column}` the templates use | A run that would send a `sensitive` column not listed in `safety.allow_sensitive` stops before the first request. The message names columns, never values. No flag skips it; `pilum plan` shows the same finding as a warning ([PL-ADR-6](docs/adr/PL-ADR-6-sensitive-columns.md)) |

**How columns are classified.** First match wins: an entry in `sensitivity.yaml`; a sensitive
name (`email`, `phone`, `card`, `account`, `password`, `token`, `address`, `birth`,
`user_name`, `이메일`, `주소`, ...); a sample value matching an email, Korean mobile number,
resident registration number, Luhn-valid card number or secret pattern (API keys, tokens,
private keys), checked in text columns only, so a 19-digit id is not a card number; then, for
strings, `categorical` (at most 50 distinct values that repeat) or `free_text`. Numbers, dates and booleans are `plain`. An Aquila dataset tagged `pii=true` has
its free-text columns treated as `sensitive` by Augur. Augur classifies at `augur index`; after
`sensitivity.yaml` changes, `augur ask` warns until you index again.

**Limits.**

- Classification samples. Augur, `arsenal peek` and Censor look at the most frequent values in
  the first 10,000 rows; Pilum at up to 1,000 records, the ones being sent first. A rare PII
  value in a harmlessly named column can be missed. Such a column comes out `free_text`: its
  values still never go into an LLM prompt and `peek` masks known patterns in what it shows,
  but Pilum would send it. Name such columns in `sensitivity.yaml`.
- Account numbers are recognised by column name only; there is no value pattern for them.
- Prompt-injection detection is a list of English and Korean phrases. Reworded instructions
  get through. It hides text from previews and samples; it does not make text safe.
- When the rules are unsure, LLM prompts get no values: only `categorical` samples are sent.

**Not covered.**

- Output you ask for: `arsenal query`, `gladius query`, `augur ask` results, the DuckDB CLI, or
  an agent reading data files directly. Only `arsenal peek` masks. Your question to Augur and
  the SQL it writes go to the model provider as written.
- Error text from other commands. `arsenal run`, Gladius transforms, Pugio sources and Pilum
  endpoint errors (beyond the credentials above) can quote data values, such as a value that
  failed a cast or a response body that echoes the record.
- Encryption at rest, access control, users and permissions.
- Network-level blocking (firewall, proxy). The boundary covers DE Arsenal's own code paths,
  not other programs, your UDFs or dbt and dlt projects run from it.
- Classification by an LLM. The rules are deterministic; a column they miss is missed.
- A log of what was sent. Nothing records which values reached a model or an endpoint.

**Checking it with `censor`.**

```bash
censor audit . --tier standard --dispatch dispatch/alerts.yaml   # --dispatch is repeatable
```

The security dimension then lists, by column name and count only: `sensitivity.yaml` entries
that label a sensitive-named column `plain` or `categorical` (warn, every tier); the columns
each Pilum spec allows under `safety.allow_sensitive` (information; `--dispatch` needs `de-pilum`
in Censor's environment, e.g. `uv tool install "de-arsenal[dispatch]" --with de-censor`); the sensitive columns in
each data target (information, `standard`); and text values that look like prompt
injection, in any text column including sensitive ones (warn in a project, `standard`). Details:
[packages/censor/README.md](packages/censor/README.md#what-can-leave-egress).

**`sensitivity.yaml`**, in the directory you run the command from (for Censor, the audited
directory):

```yaml
columns:
  "*.memo": sensitive             # any dataset: free text that holds phone numbers
  "*.order_status": categorical   # let its values reach the Augur prompt
  "*.coupon_code": free_text      # never send its values to an LLM
  orders.email: sensitive         # one dataset
  "orders_*.note": plain          # fnmatch pattern on the dataset name
```

Keys are `<dataset>.<column>`, matched case-insensitively; quote keys that start with `*`. The
dataset part is named differently by each tool (Augur: the table name in `sources.yaml` or the
Aquila dataset; `arsenal peek`: `--dataset`, else the last fixed directory before a glob, the file stem for a
single file, or the table for `<file>.duckdb:<table>`; Pilum:
the spec's `name`; Censor: the spec file or data target), so `*.<column>` keys are the ones
that work everywhere. The most specific key wins. An unknown label or a malformed file stops
the command with the file name. Upgrading from 0.8: [docs/upgrade-0.9.md](docs/upgrade-0.9.md).
Design: [docs/plans/2026-12-02-data-egress-boundary-design.md](docs/plans/2026-12-02-data-egress-boundary-design.md).

## Tested on real data

The test suite passing was not enough: three releases were needed for bugs that only real
data showed. This section is the record of what was run against real APIs and files,
what broke, and what is still unproven. Environment for the experiments: Linux, 4 vCPU,
15 GB RAM. Every number is from an actual run; specs to repeat them are in
[experiments/real-data/](experiments/real-data/README.md), the full report in
[docs/11-real-data-experiments.md](docs/11-real-data-experiments.md) (Korean).

| | |
|---|---|
| Crash-injected runs that ended with a duplicate or a missing row | **0** of 4 experiments (1, 2, 4, 5) |
| Silent data-loss bugs found by real data, all fixed | **5** (0.5.3: 2, 0.6.0: 3) |
| Largest real load | 9.55M rows in 4.0 s; 19.7M rows transformed in 5.96 s |
| A production database table through review and publish | 3,365 rows: 793 added, 2,559 updated and 0 removed between two real states |
| Automated tests | 869, run in CI on Linux, macOS and Windows with Python 3.11 and 3.12; also weekly and on every pull request against the newest dependency releases (DuckDB 2.x included) |

### Experiments

**1. GitHub API, killed mid-run.** 169 commits, 5 per page, `kill -9` during the fetch.

```text
$ pugio status gh-commits.yaml        # right after kill -9
done: 8
running: 1
$ pugio run gh-commits.yaml           # immediately
error: pipeline 'gh-commits' is busy (lease held by pugio-6b4b… until 02:17:16)
$ pugio run gh-commits.yaml           # after the lease expired
done: fetched=26 written=26 skipped=8 quarantined=0
$ pugio run gh-commits.yaml           # after completion
done: fetched=1 written=0 skipped=34 quarantined=0      # 0.70s
```

The dead runner's lease blocked a second writer, the resume skipped the 8 finished
pages, and the result was 169 rows with 169 distinct commit ids.

**2. GitLab API, 9,554 issues over `Link`-header paging.** Killed after 8 seconds.

```text
$ pugio status gl-issues.yaml         # right after kill -9
done: 6
running: 1
$ pugio run gl-issues.yaml            # resume
done: fetched=90 written=90 skipped=0 quarantined=0
$ count(*), count(DISTINCT id)  /  API header x-total
9554, 9554  /  9554
$ pugio run gl-issues.yaml            # after completion
done: fetched=0 written=0 skipped=0 quarantined=0       # 0.44s
```

Link paging cannot know the next URL in advance, so the last cursor is stored with the
state. The resume continued from it without re-requesting the 6 finished pages.
96 pages, 39 MB, limited to 5 requests per second.

**3. A messy public CSV through the validation gate.** World airports, 86,343 rows by
13 columns: 87.7% of ICAO codes empty, names in several scripts, coordinates as a
`"lat, lon"` string. Split into 7 files by continent, with 3 elevations in the EU file
corrupted to `999999`.

| Step | Result |
|---|---|
| First run | Only the EU file was quarantined, reason `max:elevation_ft=3`. The other 6 files loaded: 73,701 rows in 0.50 s |
| After fixing the source | The 6 good files were skipped, only EU was reprocessed. 86,343 rows, equal to the source, no duplicate `ident` |
| Transform | filter, derive (parse coordinates, feet to metres), dedup and select compiled to one CTE query: 0.29 s, 4,572 airports |
| Sanity query | Highest airport: Daocheng Yading (DCY), 4,411 m, which matches the real one |

**4. A stream killed six times.** A local cursor API (20,000 events, then 250 per
second), `kill -9` every 0.8 to 2.5 seconds, six times, then a clean stop.

```text
$ hasta status orders.yaml            # right after a crash
"status": "stalled", "reasons": ["a runner holds an expired lease (it likely died); it will be taken over"], "fence": 6
$ count(*), count(DISTINCT id), min(id), max(id)
rows=24000 distinct=24000 min=1 max=24000 gaps=0 dups=0
```

**5. NYC taxi trips, 19.7M rows across three schema generations** (2019, 2022, 2024).

| What | Result |
|---|---|
| Schema change between runs (2022-01 then 2024-01) | Blocked by `schema_drift: block`, naming one renamed column and six type changes |
| Bulk load with a crash (2024 Q1, 9.55M rows) | 4.0 s, about 2.4M rows per second. Killed after 5 of 10 units: no half-written file; after the resume the row count (9,554,778) and the `total_amount` sum (256,692,913.53) equal the source |
| Transform over all five files | 19.7M rows in, 19.2M out, 5.96 s. `airport_fee` and `Airport_fee` were merged |

**6. Benchmarks on other hardware** (synthetic data, warm cache, no network: an upper
bound for the engine, not an expected production rate).

| Workload | M3 Pro, 12 cores | Linux, 4 vCPU |
|---|---:|---:|
| Transform 1 GB, 13M rows of Parquet | 0.105 s | 0.376 s |
| Stream 1M events | 2.99 s | 3.26 s |
| Re-run a finished stream | 0.9 ms | 0.8 ms |

**7. Natural language to SQL (Augur).** The same 34 evaluation cases on four models.
Read a high score as "the evaluation set is too easy" (3 small tables), not as "the
model is perfect".

| Model | Correct | Failures |
|---|---:|---|
| `gemini-3.1-flash-lite` | 34 / 34 | none |
| `claude-sonnet-5-5` | 30 / 34 | WRONG_SHAPE 2, WRONG_RESULT 1, UNANSWERABLE 1 |
| `Qwen3.8-27B-4bit`, local | 31 / 34 | WRONG_RESULT 2, WRONG_SHAPE 1 |
| `Qwen3-Coder-30B-A3B-Instruct-4bit`, local | 26 / 34 | WRONG_RESULT 6, EXEC_ERROR 2 |

Sonnet's four misses are disagreements with the golden SQL more than wrong SQL: it
returned extra columns twice, added a `status = 'paid'` filter to "revenue by category",
and declared "orders that are COMPLETED" unanswerable instead of mapping it to `paid`
(the trap that case is built to catch). 14,655 input and 2,545 output tokens for the run,
no repairs.

The local row is `augur eval --provider local` (0.8.1 from PyPI) against rapid-mlx on an
M3 Pro with 36 GB, with no API key set: 193 seconds of model time for the 34 cases,
13,163 input and 4,631 output tokens, 10 repairs, nothing sent off the machine. Its
misses are mostly added conditions: a `status = 'paid'` filter on three questions that
did not ask for one, a `GROUP BY status … LIMIT 1` on "how many orders in total", "signed
up in 2025" written as an empty range (`> 2025-12-31 AND < 2026-01-01`), and `status =
'completed'` for the COMPLETED trap. The two execution errors referred to tables by name
(`FROM orders`) instead of by path, and the one repair did not fix them.

Qwen3.8-27B is rapid-mlx's suggested model for a 36 GB Mac. On the same M3 Pro, with
`rapid-mlx/Qwen3.8-27B-4bit-MTP-MLX`, it took 143 seconds of model time, 9,471 input and
1,026 output tokens and one repair, and scored 31 / 34; a separate run of
`mlx-community/Qwen3.8-27B-4bit` gave the same 31 with the same failure modes. Its three
misses are the same kinds Sonnet made: extra `product_id` and `price`
columns for "which products are software", a `status = 'paid'` filter on "revenue by
category" (Sonnet added the same one), and `status = 'completed'` for the COMPLETED trap.
Both local rows ran on the same machine, but each model ran once.

**8. A production Cloudflare D1 table through `arsenal dataset`** (0.6.7 from PyPI). A
catalog table of 3,365 rows and 20 columns, exported as a snapshot by key. Two real
states of the table were published in turn; nothing was written to the database.

| Step | Result |
|---|---|
| Publish the older state, preview the current one | 2,572 rows published; then 793 added, 0 removed, 2,559 updated |
| Of the updates | 384 soft deletes (`active` 1 → 0), 43 renames, 86 that changed only a timestamp |
| Export again with nothing changed | Byte-identical file, 0 changes |
| Remove 2 rows and edit 2 in the local file | `removed` 2 and `updated` 2, naming keys and fields |
| Null one column in every row of the JSONL snapshot | 0.6.7 refused it as a schema change. Fixed in 0.6.8: 2,458 updates |

The real data had no hard deletes, so `removed` was exercised only on the local file.
Details and the exporter: [examples/real-world/d1-snapshot](examples/real-world/d1-snapshot/README.md).

### Bugs that only real data found

Every one of these ended with exit code 0 and a success message.

| Found | What happened | Evidence | Fixed in |
|---|---|---|---|
| The `github-issues` recipe fetched one page | `mode: offset` sent row offsets to a page-numbered parameter, so page 0 was followed by page 5. An e2e test had mocked `page=0` and pinned the bug as correct | 6 of 21 issues collected | 0.5.3: 21 of 21. That spec is now a validation error |
| `NA` in a CSV became NULL depending on how files were split | pyarrow treats `NA` as a null token; a file whose column is all `NA` inferred the type `null` | 39,842 North American rows (46%) lost their `continent` | 0.5.3: only an empty cell is null |
| The README's first four commands failed | The `csv-cleanup` recipe shipped no input, the ingest step reported success with 0 rows, and the transform died on a raw DuckDB error | exit 1 on a fresh install | 0.6.0: sample data ships; an empty input path is an error |
| Leading zeros vanished from CSV columns | A zip code column was inferred as an integer | `01234` stored as `1234` | 0.6.0: such columns stay strings; `column_types` pins a type |
| A plain CSV could not be loaded into Postgres | The sink refused dates, naive timestamps, small integers and all-empty columns | `unsupported arrow type` on a real Postgres 16 | 0.6.0: all four load |

One more failed loudly instead of silently: `arsenal dataset` refused a JSONL snapshot whose
column was empty in every row (experiment 8), fixed in 0.6.8.

Two limits were confirmed and addressed in 0.6.0:

- **Validation quarantined whole units.** With 1.2% bad rows spread over every chunk of
  the NYC data, all 10 units were quarantined and 0 of 9.55M rows were loaded.
  `on_violation: split` now loads the rows that pass and sets aside only the failing ones.
- **Type differences between files of one run went unnoticed.** Pugio now warns and names
  the files, and fails the run under `schema_drift: block`.

### What these runs do and do not show

- **Shown:** after a crash at any point tried, a rerun produced the same rows as the
  source with no duplicates, on page-numbered and link REST paging, a bulk load and a
  stream. A finished run is a sub-second no-op.
- **Shown:** a coverage figure near 89% did not catch bugs that sit between the spec and
  what real APIs and files mean. The test suite now runs the recipes users receive and
  the README's first commands.
- **Not shown:** throughput against real network sources. The largest API run is 9,554
  rows; it proves correctness, not speed.
- **Not shown:** behaviour over time. Every run above is a single execution; nothing has
  run on a schedule for weeks.

### How each sink was verified

| Sink | Verified against | Not verified |
|---|---|---|
| Parquet (local) | Real files in every experiment above | |
| DuckDB | Real DuckDB files in the test suite | |
| Postgres | A real Postgres 16: idempotency, upsert, type round-trips; `arsenal dataset` publication replacing rows with views and grants kept, and a failed publication leaving both copies unchanged | Managed services (RDS, Aurora) |
| Redshift (experimental) | `insert` path executed on Postgres, which accepts the same SQL; `copy` path through the statements it issues | **Any real Redshift cluster** |
| Iceberg (experimental) | Real Iceberg tables with a SQLite catalog and a local warehouse | REST and Glue catalogs, S3, **reading back from Trino** |
| `pugio ddl` for Trino | The printed statement only | **Running it in Trino** |
| Pilum (experimental) | A local endpoint over real HTTP; a crash between response and ledger write is simulated in tests | Real third-party APIs, Slack |
| Ballista | A kind cluster with 3 rows in CI: correctness only | A real cluster, any performance baseline |

## Documentation

| | |
|---|---|
| [docs/quickstart.md](docs/quickstart.md) | (Korean) The four-command walkthrough, the commands of each CLI, an operations checklist |
| [docs/tools.md](docs/tools.md) | When to use each tool, with a short start for each |
| [plugins/de-arsenal/README.md](plugins/de-arsenal/README.md) | Agent skills: install, what each skill does, what was run |
| [docs/reference/](docs/reference/) | Every YAML field, generated from the code |
| [docs/08-limits.md](docs/08-limits.md) | Guarantees and non-guarantees |
| [docs/11-real-data-experiments.md](docs/11-real-data-experiments.md) · [experiments/](experiments/real-data/README.md) | Results on real APIs and data (GitHub, GitLab, airports CSV, NYC taxi), bugs found, limits confirmed |
| [examples/real-world/](examples/real-world/) | Specs for GitHub, Notion, Slack, Stripe and data.go.kr; the Cloudflare D1 snapshot exporter |
| [examples/deploy/](examples/deploy/README.md) | Running on a schedule with cron, GitHub Actions or a container |
| [CHANGELOG.md](CHANGELOG.md) · [upgrade to 0.9](docs/upgrade-0.9.md) | What changed and how to upgrade |
| [docs/README.md](docs/README.md) | Design documents, decision records and release procedure |

The reference and changelog are in English. The guides and design documents are in Korean.

## License

[Apache-2.0](LICENSE)
