# Security model

[한국어](security-model.ko.md)

DE Arsenal sends data off your machine on four paths, and all four go through one set of
deterministic rules in `arsenal_core.security`. Each column is classified `sensitive`,
`categorical`, `free_text` or `plain` from its name, its type and a sample of its values. A
`sensitive` value does not leave on these paths unless a file you wrote allows it, and
`censor` shows the evidence. Each "masked" or "held back" below has a test.

| Path | What leaves | What is held back |
|---|---|---|
| **LLM prompts** (Augur) | Table and column names, types, and sample values of `categorical` columns | Samples of every other column are neither stored in `catalog.json` nor sent. A categorical sample over 100 characters, or matching a PII or secret pattern, or looking like a prompt injection, is dropped. When Augur sends a failed query back for repair, the DuckDB error's quoted values are masked (identifiers from the catalog and the SQL stay), and so are secrets and PII. `augur index --no-samples` stores no samples at all |
| **Agent previews** (`arsenal peek`) | Column type, class and NULL share, min/max of `plain` columns, a few sample rows | Sensitive cells show `***`. Free text is cut at 40 characters with PII and secrets masked, and text that looks like a prompt injection shows only `[의심 텍스트 생략: N자]`. Control and bidi characters become spaces. The agent guides preview rows with `arsenal peek` only; `--show-sensitive` is for a person at a terminal |
| **Errors and logs** | Error text | Hasta, Pilum, the Pugio Redshift sink and Censor's Postgres target mask the credentials they hold (resolved `${ENV}` values, URL and DSN passwords) with one shared `redact`. DuckDB errors from `arsenal peek`, `augur index` and Augur's repair prompt and trace keep their first line only, with quoted values, PII and secret patterns masked; a Pilum source error keeps its first line with PII and secret patterns masked. `pilum plan` shows non-plain sample keys the way `peek` shows cells (a sensitive key is `***`) |
| **Pilum endpoints** | The whole record when the spec has no `body` or `text`; otherwise every `{column}` the templates use | A run that would send a `sensitive` column not listed in `safety.allow_sensitive` stops before the first request. The message names columns, never values. No flag skips it; `pilum plan` shows the same finding as a warning ([PL-ADR-6](adr/PL-ADR-6-sensitive-columns.md)) |

**How columns are classified.** First match wins: an entry in `sensitivity.yaml`; a sensitive
name (`email`, `phone`, `card`, `account`, `password`, `token`, `address`, `birth`,
`user_name`, `이메일`, `주소`, ...); a sample value matching an email, Korean mobile number,
resident registration number, Luhn-valid card number or secret pattern (API keys, tokens,
private keys), checked in text columns only, so a 19-digit id is not a card number; then, for
strings, `categorical` (at most 50 distinct values that repeat) or `free_text`. Numbers, dates and booleans are `plain`. An Aquila dataset tagged `pii=true` has
its free-text columns treated as `sensitive` by Augur. Augur classifies at `augur index`; after
`sensitivity.yaml` changes, `augur ask` warns until you index again.

**Limits.**

- Classification samples. Augur, `arsenal peek` and Censor look at the most frequent values in
  the first 10,000 rows; Pilum at up to 1,000 records, the ones being sent first. A rare PII
  value in a harmlessly named column can be missed. Such a column comes out `free_text`: its
  values still never go into an LLM prompt and `peek` masks known patterns in what it shows,
  but Pilum would send it. Name such columns in `sensitivity.yaml`.
- Account numbers are recognised by column name only; there is no value pattern for them.
- Prompt-injection detection is a list of English and Korean phrases. Reworded instructions
  get through. It hides text from previews and samples; it does not make text safe.
- When the rules are unsure, LLM prompts get no values: only `categorical` samples are sent.

**Not covered.**

- Output you ask for: `arsenal query`, `gladius query`, `augur ask` results, the DuckDB CLI, or
  an agent reading data files directly. Only `arsenal peek` masks. Your question to Augur and
  the SQL it writes go to the model provider as written.
- Error text from other commands. `arsenal run`, Gladius transforms, Pugio sources and Pilum
  endpoint errors (beyond the credentials above) can quote data values, such as a value that
  failed a cast or a response body that echoes the record.
- Encryption at rest, access control, users and permissions.
- Network-level blocking (firewall, proxy). The boundary covers DE Arsenal's own code paths,
  not other programs, your UDFs or dbt and dlt projects run from it.
- Classification by an LLM. The rules are deterministic; a column they miss is missed.
- A log of what was sent. Nothing records which values reached a model or an endpoint.

**Checking it with `censor`.**

```bash
censor audit . --tier standard --dispatch dispatch/alerts.yaml   # --dispatch is repeatable
```

The security dimension then lists, by column name and count only: `sensitivity.yaml` entries
that label a sensitive-named column `plain` or `categorical` (warn, every tier); the columns
each Pilum spec allows under `safety.allow_sensitive` (information; `--dispatch` needs `de-pilum`
in Censor's environment, e.g. `uv tool install "de-arsenal[dispatch]" --with de-censor`); the sensitive columns in
each data target (information, `standard`); and text values that look like prompt
injection, in any text column including sensitive ones (warn in a project, `standard`). Details:
[packages/censor/README.md](../packages/censor/README.md#what-can-leave-egress).

**`sensitivity.yaml`**, in the directory you run the command from (for Censor, the audited
directory):

```yaml
columns:
  "*.memo": sensitive             # any dataset: free text that holds phone numbers
  "*.order_status": categorical   # let its values reach the Augur prompt
  "*.coupon_code": free_text      # never send its values to an LLM
  orders.email: sensitive         # one dataset
  "orders_*.note": plain          # fnmatch pattern on the dataset name
```

Keys are `<dataset>.<column>`, matched case-insensitively; quote keys that start with `*`. The
dataset part is named differently by each tool (Augur: the table name in `sources.yaml` or the
Aquila dataset; `arsenal peek`: `--dataset`, else the last fixed directory before a glob, the file stem for a
single file, or the table for `<file>.duckdb:<table>`; Pilum:
the spec's `name`; Censor: the spec file or data target), so `*.<column>` keys are the ones
that work everywhere. The most specific key wins. An unknown label or a malformed file stops
the command with the file name. Upgrading from 0.8: [docs/upgrade-0.9.md](upgrade-0.9.md).
Design: [docs/plans/2026-12-02-data-egress-boundary-design.md](plans/2026-12-02-data-egress-boundary-design.md).
