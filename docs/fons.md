# Sources registered with fons

[fons](https://github.com/KooEric/fons) is a small single-binary CLI that registers data
sources once (`fons add shop postgres://...`) and queries them with SQL. It keeps them in
`sources.yaml`. de-arsenal reads the same file, so a source added with fons can be named
instead of repeating a connection string in every spec and option.

```bash
fons add shop 'postgres://app:${SHOP_PG_PASSWORD}@db.internal:5432/shop'
fons test shop
```

## Where de-arsenal accepts a fons source

| Where | Before | With fons |
|---|---|---|
| pugio `source` of `type: database` | `dialect: postgres` and `dsn_env: SHOP_DSN` | `from: shop` |
| `libra diff` | `--engine duckdb --database w.duckdb` | `--source wh` |
| `arsenal dataset preview/apply` | `--postgres-dsn-env SHOP_DSN` | `--postgres-source shop` |

```yaml
# collect.yaml
source:
  type: database
  from: shop            # the fons source; its kind gives the dialect
  table: orders
  split: {key: id, chunk: 100000}
```

```bash
libra diff --before old.sql --after new.sql --source shop --key order_id
arsenal dataset apply --files 'input/*.csv' --key id \
  --postgres-table ledger.orders --postgres-source shop
```

## Which kinds work where

| fons kind | pugio `from` | `libra --source` | `dataset --postgres-source` |
|---|---|---|---|
| postgres | yes | yes, through DuckDB's postgres extension (not yet verified on a live server) | yes |
| mysql | yes | yes, through DuckDB's mysql extension (not yet verified) | no |
| sqlite | yes | yes, through DuckDB's sqlite extension (not yet verified) | no |
| duckdb | no | yes, opened read-only | no |
| files | no (use `type: file`) | no | no |

With `libra --source` on postgres, mysql or sqlite, both queries run in DuckDB with the
database attached read-only as the default catalog, so write `schema.table` in the SQL.
DuckDB pulls the rows it needs; this is not "inside the warehouse" in the sense of
`--engine snowflake`. The report marks such runs as not yet verified.

## Rules

- The file is `$FONS_HOME/sources.yaml`, else `$XDG_CONFIG_HOME/fons/sources.yaml`, else
  `~/.config/fons/sources.yaml`, plus `.fons/sources.yaml` in the working directory, whose
  names win. Format: fons `docs/sources-yaml.md`, version 1. Another version is refused.
- Secrets stay in the environment. `${VAR}` in a fons URL is read when the source is used,
  not when a spec is checked, so `arsenal check` and `dataset preview` need no credentials.
  An unset variable stops the run and names the variable.
- Connection errors from `libra --source` never print the connection string.
- de-arsenal reads `sources.yaml`; it never writes it. fons is not required at run time.
