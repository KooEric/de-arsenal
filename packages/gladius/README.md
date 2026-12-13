# Gladius (`de-gladius`)

Transforms written as YAML steps, compiled to one DuckDB SQL query and run over Parquet
files. `gladius compile` prints the SQL before anything runs, and `gladius query` runs
ad-hoc SQL over the same files.

```bash
pip install de-gladius
```

```yaml
# transform.yaml
name: clean-issues
input: ./data/issues
steps:
  - filter: "state = 'open'"
  - rename: { created_at: opened_at }
  - cast: { number: bigint }
  - select: [number, title, opened_at, user]
output: ./data/issues_clean
```

```bash
gladius compile transform.yaml   # print the SQL; runs nothing
gladius run transform.yaml       # Parquet in, DuckDB, Parquet out
gladius query "SELECT count(*) FROM './data/issues_clean/*.parquet'"
```

The distribution is `de-gladius`; the import name and the command are `gladius`.

- Every YAML field: [docs/reference](https://github.com/Meerkatia/de-arsenal/blob/main/docs/reference)
- What a single node handles, with measurements: [docs/08-limits.md](https://github.com/Meerkatia/de-arsenal/blob/main/docs/08-limits.md),
  [benchmarks/RESULTS.md](https://github.com/Meerkatia/de-arsenal/blob/main/benchmarks/RESULTS.md)
- Part of [DE Arsenal](https://github.com/Meerkatia/de-arsenal#readme)
