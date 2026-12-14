# DE Arsenal (`de-arsenal`)

### Your pipeline failed halfway. Pick up where it stopped.

![Real Bash session: arsenal check validates collect.yaml and transform.yaml, arsenal run fetches 1 file and writes the clean table, fons queries the Parquet output and prints orders 3 and revenue 159.49, then a second arsenal run skips the finished file (fetched=0 skipped=1) and the same query still prints orders 3 and revenue 159.49](https://raw.githubusercontent.com/Meerkatia/de-arsenal/main/docs/assets/terminal/de-arsenal.gif)

A real run, recorded in Bash: check the specs, run the pipeline, query the result, run it again. The finished file is skipped and the numbers stay the same.

**Data pipelines you can kill, rerun, and check before they publish, including the SQL your AI just changed.**

DE Arsenal ingests files, APIs and databases into Parquet, transforms them with DuckDB, and
shows what a new batch would change before it replaces anything. A run killed halfway picks
up where it stopped without duplicating a row. Pipelines are YAML files on one machine; there
is no server to run.

[GitHub](https://github.com/Meerkatia/de-arsenal) ·
[한국어 README](https://github.com/Meerkatia/de-arsenal/blob/main/README.ko.md) ·
[Changelog](https://github.com/Meerkatia/de-arsenal/blob/main/CHANGELOG.md)

## Try it in a minute

```bash
uv tool install de-arsenal          # or: pip install de-arsenal
arsenal init csv-cleanup            # scaffolds a project with a sample CSV in input/
arsenal run                         # ingest, then transform
arsenal query "SELECT * FROM './data/clean/*.parquet' LIMIT 10"
```

The sample has four rows with one exact duplicate and zip codes that start with `0`. The
result has three rows, and the zip codes keep their leading zeros. To use your own data,
replace `input/sample.csv`.

## What you get

- **Resume after any crash.** Each page, file or batch is recorded when its write finishes;
  a rerun skips finished units and never duplicates a row.
- **Review, then publish.** `arsenal dataset preview` counts the rows a new batch would add,
  remove and update; `arsenal dataset apply --expect <version>` publishes exactly that or
  refuses.
- **Masked previews for agents.** `arsenal peek` shows schema, NULL share and sample rows with
  sensitive values as `***`.
- **Plain files.** Specs are YAML, `gladius compile` prints the SQL, output is Parquet.

```bash
arsenal peek './data/clean/*.parquet'   # schema, NULL share, sample rows (sensitive values ***)
arsenal check                           # validate every spec without running anything
arsenal status                          # last success, data period, any failure
```

The `arsenal.yaml` manifest lists what `arsenal run` executes, in order:

```yaml
name: my-project
pipelines:      # ingestion specs, run with pugio
  - collect.yaml
transforms:     # transform specs, run with gladius
  - transform.yaml
```

Installing `de-arsenal` also puts the `pugio` (ingest) and `gladius` (transform) commands on
PATH.

## Part of a family

DE Arsenal and [arche](https://github.com/Meerkatia/arche) share one idea: **check what AI
changed in your code and data before you trust it.** arche maps where a code change reaches,
`de-libra` measures how much a SQL change moved the result data inside your warehouse, and
`de-arsenal` publishes only what you reviewed.

## Documentation

- [Full README](https://github.com/Meerkatia/de-arsenal#readme): every tool, install extras,
  security model, results on real data
- [Guarantees and limits](https://github.com/Meerkatia/de-arsenal/blob/main/docs/08-limits.md)
- [Agent skills for Claude Code, Codex and Cursor](https://github.com/Meerkatia/de-arsenal/blob/main/docs/agent-skills.md)
