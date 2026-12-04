# Tested on real data

[한국어](real-data.ko.md)

The test suite passing was not enough: three releases were needed for bugs that only real
data showed. This section is the record of what was run against real APIs and files,
what broke, and what is still unproven. Environment for the experiments: Linux, 4 vCPU,
15 GB RAM. Every number is from an actual run; specs to repeat them are in
[experiments/real-data/](../experiments/real-data/README.md), the full report in
[docs/11-real-data-experiments.md](11-real-data-experiments.md) (Korean).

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
Details and the exporter: [examples/real-world/d1-snapshot](../examples/real-world/d1-snapshot/README.md).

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
