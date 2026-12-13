# DE Arsenal skills

Agent skills that let someone build and run a data pipeline by describing it in
words. The agent inspects the data, writes the DE Arsenal specs, runs them, and
reports back with row counts. The specs stay ordinary YAML files: anyone can
edit them by hand, the agent re-reads them before changing anything, and
`arsenal check` validates them after either has.

```text
/plugin marketplace add Meerkatia/de-arsenal
/plugin install de-arsenal@de-arsenal
```

Then say what you want:

> 이 폴더의 엑셀 파일들을 하나로 합치고 중복을 빼 줘.
> Pull our orders API into Postgres every morning and tell me on Slack if it fails.
> 지난달 거래처별 매출을 보여 줘.

| Skill | When it is used |
|---|---|
| `start` | Any request that begins with data and a wish. Runs the conversation and picks the others |
| `ingest` | Reading files, APIs and database tables. Includes a file profiler |
| `transform` | Cleaning, deduplicating, joining, aggregating |
| `ask` | Questions about the data, answered in words |
| `trust` | Validation rules, column-change detection, rows set aside |
| `operate` | Schedules, secrets, failure and staleness alerts |
| `doctor` | Errors and wrong numbers, by symptom |
| `stream` | Continuous REST feeds and Postgres outbox CDC (Hasta) |
| `dispatch` | Sending changed records to an API or Slack (Pilum) |
| `evaluate` | Grading a project or dataset with evidence and fixes (Censor) |
| `detect` | Security detection rules over CloudTrail logs (Vigil) |

## Install the portable skill

From the repository root run `scripts/build_skill.py` with Python 3.11+. It builds every
agent surface from the same guides; none of them is edited by hand.

| Output | For |
|---|---|
| `dist/de-arsenal.zip` | Claude, ChatGPT and Codex skill uploads: one entry point, the twelve guides and their helpers |
| `dist/agents/AGENTS.md` and `dist/agents/.agents/skills/de-arsenal/` | Codex, Cursor, Copilot and local-model agents that read `AGENTS.md` |
| `dist/agents/.cursor/rules/*.mdc` | Cursor: one always-on rule, one rule per guide attached by description or file pattern |

To give any of those agents the guides, copy everything inside `dist/agents/`
(including the hidden `.agents` and `.cursor` folders) into the data project's root:
`cp -R dist/agents/. <project>/`. If the project already has an `AGENTS.md`,
append ours to it instead of replacing it.

The guides live in `skills/<guide>/SKILL.md`; `scripts/guides.toml` maps each one to its
pipeline stage and packages. `scripts/build_skill.py --check` (run in CI)
fails when a package has no guide, a guide is not in `guides.toml`, a guide has
no `## Done when` section, or a guide grows past 250 lines.

- In ChatGPT, use **Plugins → Skills → Create → Upload from your computer** if enabled for your workspace. [ChatGPT Skills](https://help.openai.com/en/articles/20001066-skills-in-chatgpt)
- In Claude, use **Customize → Skills → + → Create skill → Upload a skill** and enable it. [Claude Skills](https://support.claude.com/en/articles/12512180-use-skills-in-claude)
- For Codex, type `$skill-installer https://github.com/Meerkatia/de-arsenal/tree/main/skills/de-arsenal 설치해 줘` in Codex. That installs `skills/de-arsenal/`, the same skill committed to the repository (`build_skill.py` writes it and `--check` fails if it is stale). To scope it to one data project instead, extract the ZIP into that project's `.agents/skills/` directory.

In a shell-enabled session, try “샘플 CSV로 프로젝트를 만들고 중복 제거 전후 건수를 보여 줘.”
Install the CLI on the execution machine as the [main README](https://github.com/Meerkatia/de-arsenal#install) shows.
A recurring job needs a persistent project directory on that machine.

## Where data goes

The plugin is Markdown only: it stores nothing and runs nothing on its own. The guides have Claude
run the DE Arsenal CLI on the person's machine, against their own files, APIs and databases.
Results are written where the person's specs say (local Parquet or DuckDB by default).

Data leaves that machine only on paths the person sets up:

- **Destinations in a spec**: a Postgres, Redshift, Iceberg or object-storage sink.
- **Pilum (`dispatch` guide)**: changed records sent to an API or a Slack webhook named in the spec.
- **Augur (`ask` guide)**: questions and schema sent to the LLM provider chosen with
  `--provider`; `--provider local` keeps everything on the machine.
- **Previews, errors and logs** shown to the agent.

Columns classed as sensitive are masked or held back on the Augur, preview, log and Pilum paths
unless a file the person wrote allows them. Details and limits:
[docs/security-model.md](https://github.com/Meerkatia/de-arsenal/blob/main/docs/security-model.md).

## What was checked

Every command and spec in these skills was run against DE Arsenal 0.6.5 and the 0.6.6 source tree on
Linux: CP949 CSV with leading zeros and `NA`, a tab-delimited file with title
lines, validation with `split` and `quarantine`, DLQ list and retry, schema
drift, a contract, a DuckDB sink, SQL steps with a join and an aggregate, and
the staleness check, and `arsenal check` on valid and broken specs. REST and database sources, cron, Task Scheduler, GitHub
Actions and the container were written from the schema reference and
`examples/deploy` and were not run here.

The guides added in 0.8.1 were run against the 0.8.0 source tree on macOS:
`evaluate` (Censor quick and standard tiers, report and compare on the `csv-cleanup`
recipe), `detect` (Vigil test, run twice and coverage on the `cloudtrail-detect`
recipe), `dispatch` and `stream` (Pilum and Hasta against the fake APIs in
`examples/pilum` and `examples/hasta`), and the Aquila catalog commands in `operate`.
Augur's questions and evaluations need a model server and were not run; the Ballista
section needs a cluster and was written from its README. The generated `AGENTS.md`
and Cursor rules have not yet been tried in Cursor or Codex.

Whether an agent picks the right skill for a given sentence has not been
measured.
