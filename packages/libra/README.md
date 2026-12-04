# Libra (`de-libra`)

> The scales. Weigh what the old SQL and the new SQL produce, before you trust the change.

When an AI assistant (or a person) edits a SQL model, Libra runs the old and the new
version inside your warehouse and reports how the results differ: row counts, empty and
duplicate keys, keys that appear on only one side, how many values changed per column,
numeric totals, and added, removed or retyped columns.

Only aggregates come back. No row leaves the warehouse, so there is nothing to sample,
cache or translate: Databricks SQL runs on Databricks, Snowflake SQL on Snowflake.

```bash
pip install 'de-libra[databricks]'      # or [snowflake]; DuckDB needs no extra

libra diff models/orders.sql --git main --key order_id --engine databricks
libra diff --before old.sql --after new.sql --key order_id --database warehouse.duckdb
```

| Option | Effect |
|---|---|
| `SQL --git REF` | Compare a file with its version at a git ref |
| `--before A --after B` | Compare two files |
| `--key COL` | Match rows on this column (repeat for a composite key). Without it only per-side profiles and the schema are compared |
| `--engine duckdb\|databricks\|snowflake` | Where both queries run. Default `duckdb` |
| `--database PATH` | DuckDB file, opened read-only |
| `--where COND` | Apply a condition to both results, to limit the cost |
| `--fail-on 'dup_keys>0'` | Exit 1 when a condition holds. Repeatable, or comma-separated |
| `--format text\|json\|markdown` | Markdown suits a pull request comment; JSON suits an agent |
| `--arche DIR` | Point each difference at the SQL line that likely caused it, from an arche run (below) |
| `--arche-base DIR` | arche run of the old commit, so only JOINs, filters and GROUP BYs the change added or removed are named |
| `--timeout SECONDS` | Statement timeout set on the warehouse session (default 600) |

`--fail-on` metrics: `rows_before`, `rows_after`, `rows_delta`, `null_keys`,
`null_keys_before`, `dup_keys`, `dup_keys_before`, `only_before`, `only_after`,
`in_both`, `changed_rows`, `columns_added`, `columns_removed`, `columns_retyped`.

Exit codes: 0 no condition held, 1 a `--fail-on` condition held, 2 tool error.

## Which line caused it (with arche)

[arche](https://github.com/KooEric/arche) reads SQL statically and records column lineage
with source lines. Give Libra an arche run of the changed repo and the report names the
line behind each difference:

```bash
python3 -B arche/scripts/arche.py . --out /tmp/arche-head            # head commit
git worktree add /tmp/base main && python3 -B arche/scripts/arche.py /tmp/base --out /tmp/arche-base
python3 -B arche/scripts/changes.py --out /tmp/arche-head --base main --head HEAD --base-out /tmp/arche-base

libra diff models/orders.sql --git main --key order_id \
  --arche /tmp/arche-head --arche-base /tmp/arche-base
```

```text
order_id duplicates       0 -> 173
                          <- likely models/orders.sql:7 (added: JOIN key orders.order_id, refunds.order_id)
column added              discount_rate (DECIMAL(2,1))
                          <- likely models/orders.sql:5 (added: 0.1 AS discount_rate)
column retyped            amount DECIMAL(22,1) -> DECIMAL(23,1)
                          <- likely models/orders.sql:3 (redefined: o.amount + COALESCE(r.fee, 0) AS amount)
```

- A column that changed is linked to the line where arche saw it added, removed or redefined.
- More duplicate keys are linked to JOIN and GROUP BY keys the change added or removed; keys
  appearing or disappearing are linked to filters and JOIN keys.
- These are candidates from static analysis, never proof, and the report says so. Without
  `--arche-base`, every JOIN, filter and GROUP BY in the file is listed as `present`.
- Only arche's output files are read; arche is not a dependency.

## Connections

Credentials come from environment variables only and never appear in output or errors.

| Engine | Variables |
|---|---|
| Databricks | `DATABRICKS_SERVER_HOSTNAME`, `DATABRICKS_HTTP_PATH`, `DATABRICKS_TOKEN` |
| Snowflake | `SNOWFLAKE_ACCOUNT`, `SNOWFLAKE_USER`, `SNOWFLAKE_PASSWORD`; optional `SNOWFLAKE_WAREHOUSE`, `SNOWFLAKE_DATABASE`, `SNOWFLAKE_SCHEMA`, `SNOWFLAKE_ROLE` |

## What it guarantees, and what it does not

- Your SQL is sent unchanged. Libra parses it only to refuse anything that is not a single
  query (DDL, DML, several statements, or template tags such as dbt's `{{ ref() }}`:
  pass `dbt compile` output instead).
- Returned values are counts, sums, approximate distinct counts, and the minimum and
  maximum of numeric columns. String values are never returned.
- Value changes are counted over keys that occur exactly once on both sides. Duplicated
  keys are reported, not compared.
- Columns whose type changed are listed but their values are not compared.
- The report shows whether the engine has been run against a real warehouse. DuckDB and
  Databricks have (below); Snowflake has not yet, and its report says so.
- Each comparison runs a handful of aggregate queries over both results. On large tables,
  use `--where` to limit what is scanned.

## Tested on real data

**Databricks Free Edition, serverless SQL warehouse, 2026-12-04.** The old query read
`samples.tpch.orders` from 1998-07-01; the new one multiplied `o_totalprice` by 1.1 and
LEFT JOINed `samples.tpch.lineitem` on the order key for line numbers 1 and 2:

```text
engine: databricks

rows                      102,941 -> 191,045 (+88,104)
o_orderkey duplicates     0 -> 88,104
o_orderkey empty          0 -> 0
keys only before          0
keys only after           0
rows with changed values  14,837 / 14,837
keys not compared         88,104 (duplicated on a side)
  o_totalprice            14,837 changed, total 15,561,679,365.10 -> 33,620,449,108.80
column added              l_shipmode (string)
```

Every order with two or more line items appears twice after the JOIN (88,104 extra rows,
one per such order), and every comparable order's price changed. The total more than
doubles because it sums the duplicated rows: the fan-out inflates revenue, which is what
the duplicate-key line warns about. (That run predates the `verified` flag flip, so its
header still read "not yet verified".)
