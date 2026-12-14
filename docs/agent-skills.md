# Agent skills

DE Arsenal ships its pipeline guides to agents in several forms, all built from the same
Markdown in `plugins/de-arsenal/skills/`.

## Claude Code

```text
/plugin marketplace add Meerkatia/skills
/plugin install de-arsenal@meerkatia
```

The repository's own marketplace still works: `/plugin marketplace add Meerkatia/de-arsenal`,
then `/plugin install de-arsenal@de-arsenal`. The plugin is also submitted to the Claude
plugin directory, whose copy is fixed at the reviewed version: see
[Claude plugin directory](#claude-plugin-directory).

## Codex

```text
codex plugin marketplace add Meerkatia/skills
codex plugin add de-arsenal@meerkatia
```

## Portable skill, AGENTS.md and Cursor rules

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

The guides live in `plugins/de-arsenal/skills/<guide>/SKILL.md`; `scripts/guides.toml` maps each one to its
pipeline stage and packages. `scripts/build_skill.py --check` (run in CI)
fails when a package has no guide, a guide is not in `guides.toml`, a guide has
no `## Done when` section, or a guide grows past 250 lines.

- In ChatGPT, use **Plugins → Skills → Create → Upload from your computer** if enabled for your workspace. [ChatGPT Skills](https://help.openai.com/en/articles/20001066-skills-in-chatgpt)
- In Claude, use **Customize → Skills → + → Create skill → Upload a skill** and enable it. [Claude Skills](https://support.claude.com/en/articles/12512180-use-skills-in-claude)
- For Codex, type `$skill-installer https://github.com/Meerkatia/de-arsenal/tree/main/skills/de-arsenal 설치해 줘` in Codex. That installs `skills/de-arsenal/`, the same skill committed to the repository (`build_skill.py` writes it and `--check` fails if it is stale). To scope it to one data project instead, extract the ZIP into that project's `.agents/skills/` directory.

In a shell-enabled session, try “샘플 CSV로 프로젝트를 만들고 중복 제거 전후 건수를 보여 줘.”
Install the CLI on the execution machine as the [main README](https://github.com/Meerkatia/de-arsenal#install) shows.
A recurring job needs a persistent project directory on that machine.

## Claude plugin directory

The directory reviews `plugins/de-arsenal/` as a whole and refuses later text changes in a
plugin that has commands when the new text has links, web addresses, install or shell
commands, package manager names, `$VARS` and similar. Its README is written for the
directory listing (no install steps, links or code blocks), and
`tests/test_directory_plugin.py` fails when any file in the folder changes, so a guide edit
is always a deliberate new directory version. After such an edit, update the hashes:

```bash
find plugins/de-arsenal -type f | sort | xargs sha256sum > scripts/directory-plugin.sha256
```

## What was checked in the guides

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
