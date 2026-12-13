# Vigil (`de-vigil`)

Run detection rules over normalised security logs, and see where no rule is watching.
(experimental)

Detection rules are YAML files. A rule has metadata, one SELECT that reads `events`, and cases
that must match and cases that must not. A rule without tests does not pass `vigil test`.

## Install

```bash
pip install de-vigil
```

## Usage

```bash
arsenal init cloudtrail-detect && arsenal run      # synthetic CloudTrail sample -> data/events
vigil test                                          # check every rule against its fixtures
vigil run --events data/events --out data/alerts    # write new alerts only (a second run writes 0)
vigil coverage --events data/events                 # ATT&CK techniques with no rule, NULL share per column
vigil unpack ./cloudtrail-logs --out input/ct.jsonl # raw CloudTrail (*.json.gz) to JSONL
                                                    # (digest files under CloudTrail-Digest/ are skipped)
vigil unpack events.jsonl --format clawscan --out data/events/clawscan.parquet
                                                    # clawscan GuardEvent -> events Parquet
```

Three starter rules for clawscan (an agent's `secret.read`, `curl|wget ... | sh`, and a retry in
the same session after a denial) ship inside the package at `vigil/reference/clawscan-rules/`.
In the source tree that is `packages/vigil/src/vigil/reference/clawscan-rules/`. Copy them, or
point `vigil test --rules` at that path. `--out` has to end in `.parquet` for `vigil run` to
read it; otherwise `unpack` only warns.

## Rule file

```yaml
id: aws-root-console-login
title: Root account console login
severity: high            # low | medium | high | critical
attack: [T1078.004]       # ATT&CK technique ids
source: cloudtrail
query: |
  SELECT * FROM events
  WHERE action = 'ConsoleLogin' AND actor_type = 'Root' AND outcome = 'success'
tests:
  match:
    - { action: ConsoleLogin, actor_type: Root, outcome: success }
  no_match:
    - { action: ConsoleLogin, actor_type: IAMUser, outcome: success }
```

- `query` is one SELECT whose result has `event_id`. It can read nothing but `events`.
- Rule files may end in `*.yaml` or `*.yml`.
- A detection is an event whose `event_id` is in `events`. `vigil test` and `vigil run` count
  with the same statement, so a rule that returns `NULL AS event_id`, or a fixture whose
  `event_id` is NULL, is not counted as a detection.
- A case is one event or a list of events. Each case runs alone against an `events` table that
  holds only its own events.
- The columns of `events` are in the
  [OCSF mapping](https://github.com/Meerkatia/de-arsenal/blob/main/docs/reference/vigil-ocsf-mapping.md).

## Exit codes

| Code | Meaning |
|---|---|
| 0 | OK |
| 1 | A rule test failed, a rule raised an error while running, or a new alert is at or above the `--fail-on` severity |
| 2 | Usage or input error: a bad rule file, no event file, a required column that is missing or has the wrong type, an `--out` that is not a directory or holds an unreadable Parquet file, a failed write |

## Limits

- Batch only. `vigil run` loads `events` into an in-memory DuckDB table, so the events of one
  run have to fit on the machine.
- One log source: CloudTrail management events.
- Coverage is measured against 20 hand-picked techniques, not all of ATT&CK.
- Two `vigil run` processes on the same `--out` at the same time can write an alert twice. Run
  one at a time per output directory.
- Rule SQL has no memory or time limit. A very large join can make DuckDB write temporary files
  to `./.tmp` in the working directory.
- `event_time` in `events` has to be `TIMESTAMP` (nanosecond `TIMESTAMP_NS` is accepted). A
  string or a timestamp with a time zone is rejected with exit code 2.
- `mfa_used` and `outcome` follow the rules in the recipe's `transform.yaml`. Logs from another
  source have to fill them the same way for the rules to work. The rules are in the
  [OCSF mapping](https://github.com/Meerkatia/de-arsenal/blob/main/docs/reference/vigil-ocsf-mapping.md).
