# Pugio

Ingestion that resumes. Pugio reads REST APIs, local files (CSV, JSONL, Excel) and databases
and writes Parquet, DuckDB or Postgres. Each page or file is recorded when its write
finishes, so a run that was stopped continues from the last finished unit, and loading the
same unit twice does not duplicate rows.

```bash
pip install pugio
pip install "pugio[postgres]"   # Postgres sink
pip install "pugio[excel]"      # Excel input
```

```yaml
# collect.yaml
name: github-issues
source:
  type: rest
  url: https://api.github.com/repos/duckdb/duckdb/issues
  headers: { Authorization: "Bearer ${GITHUB_TOKEN}" }
  pagination: { mode: page, param: page, size_param: per_page, size: 100 }
sink:
  type: parquet
  path: ./data/issues
```

```bash
pugio profile data.csv        # encoding, delimiter, text columns; prints a source: block
pugio run collect.yaml        # ingest; after kill -9, the same command continues
pugio status collect.yaml     # unit states
pugio dlq list collect.yaml   # units quarantined by a validation rule
```

The Redshift (`pugio[redshift]`) and Iceberg (`pugio[iceberg]`) sinks are experimental.
`pugio ddl` prints the DDL for reading an S3 Parquet sink as a Trino Hive external table.

- Every YAML field: [docs/reference](https://github.com/Meerkatia/de-arsenal/blob/main/docs/reference)
- What each sink guarantees: [docs/08-limits.md](https://github.com/Meerkatia/de-arsenal/blob/main/docs/08-limits.md)
- A ten-minute ingest, transform and query example: [examples/quickstart](https://github.com/Meerkatia/de-arsenal/tree/main/examples/quickstart)
- Part of [DE Arsenal](https://github.com/Meerkatia/de-arsenal#readme)
