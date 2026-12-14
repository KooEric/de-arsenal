# DE Arsenal plugin for Claude Code

**Your pipeline failed halfway. Pick up where it stopped.**

DE Arsenal lets someone build and run a data pipeline by describing it in words: files, APIs
and databases in, clean tables out. Claude inspects the data, writes the DE Arsenal specs, runs
them, and reports back with row counts. The specs stay ordinary YAML files that anyone can edit
by hand. Claude re-reads them before changing anything and validates them after every edit.

Pipelines resume after a crash without duplicating output, set aside rows that break a rule
instead of dropping them, and show what will change before they publish.

## Before you use it

DE Arsenal is a separate command-line program and this plugin does not include it. It must
already be on the computer that runs the pipeline. The DE Arsenal project's own documentation
explains how to get it. The plugin needs Claude Code with shell access, because Claude runs the
commands in the shell.

Then say what you want:

> 이 폴더의 엑셀 파일들을 하나로 합치고 중복을 빼 줘.
> Pull our orders API into a Postgres table every morning and tell me if it fails.
> 지난달 거래처별 매출을 보여 줘.

## Skills

| Skill | When it is used |
|---|---|
| start | Any request that begins with data and a wish. Runs the conversation and picks the others |
| ingest | Reading files, APIs and database tables. Includes a file profiler |
| transform | Cleaning, deduplicating, joining, aggregating |
| ask | Questions about the data, answered in words |
| trust | Validation rules, column-change detection, rows set aside |
| operate | Schedules, failure and staleness alerts |
| doctor | Errors and wrong numbers, by symptom |
| stream | Continuous REST feeds and Postgres outbox change capture |
| dispatch | Sending changed records to an API or Slack |
| evaluate | Grading a project or dataset with evidence and fixes |
| detect | Security detection rules over cloud audit logs |
| verify | Checking how a SQL change alters the data, inside the warehouse |

## What Claude asks you first

- Writing to a shared database is a decision. Before the first run against one, Claude names
  the table and the key rows are matched on, and waits for your yes.
- Passwords and tokens stay in environment variables that you set. Claude never asks you to
  paste a secret into the chat or a file.
- Claude sets up a schedule, or sends records to an outside service, only when you ask for it.

## Where data goes

The plugin is Markdown only: it stores nothing and runs nothing on its own. The skills have
Claude run the DE Arsenal program on your machine, against your own files, APIs and databases.
Results are written where your specs say, to local Parquet or DuckDB files by default.

Data leaves that machine only on paths you set up:

- Destinations in a spec: a Postgres, Redshift, Iceberg or object-storage table.
- The dispatch skill: changed records sent to an API or a Slack channel named in the spec.
- The ask skill's model-backed answers: questions and table schemas sent to the model provider
  you choose, or kept on the machine with a local model.
- Previews, errors and logs shown to Claude, where your Claude account's data settings apply.

Columns classed as sensitive are masked or held back on the model, preview, log and dispatch
paths unless a file you wrote allows them.
