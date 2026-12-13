# Scorpio (`de-scorpio`)

A dependency-free library of health rules used by the `status` commands of DE Arsenal:
freshness of the last completed run, health of a Hasta stream, and a summary of Ballista runs.

```bash
pip install de-scorpio
```

```python
from scorpio import assess_freshness

status = assess_freshness("2026-12-04T00:00:00+00:00", max_age_seconds=3600)
print(status.status, status.alert)   # fresh | stale | unknown, and whether to alert
```

`assess_stream` classifies a stream as failing, stalled, lagging, unknown or healthy and lists
the reasons. `summarize_runs` counts runs by status and reports the last success and mean
duration. All three are pure functions over values you pass in.

The distribution is `de-scorpio`; the import name is `scorpio`.
Part of [DE Arsenal](https://github.com/Meerkatia/de-arsenal#readme).
