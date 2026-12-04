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
| `--timeout SECONDS` | Statement timeout set on the warehouse session (default 600) |

`--fail-on` metrics: `rows_before`, `rows_after`, `rows_delta`, `null_keys`,
`null_keys_before`, `dup_keys`, `dup_keys_before`, `only_before`, `only_after`,
`in_both`, `changed_rows`, `columns_added`, `columns_removed`, `columns_retyped`.

Exit codes: 0 no condition held, 1 a `--fail-on` condition held, 2 tool error.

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
- The report shows whether the engine has been run against a real warehouse. Snowflake has
  not been yet, and the report says so.
- Each comparison runs a handful of aggregate queries over both results. On large tables,
  use `--where` to limit what is scanned.
