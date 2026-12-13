# arsenal-core

The library the DE Arsenal tools share: the pipeline spec models and loader (Pydantic),
deterministic unit IDs, `StateStore` (unit state in SQLite), the error classes
(`RetryableError`, `AuthExpiredError`, `FatalError`), a retry wrapper with backoff, and the
rules that decide which column values may leave the machine. It has no CLI.

```python
from pathlib import Path

from arsenal_core.state import StateStore, UnitSpec

# The same (pipeline, source, unit_key) always gives the same id, so a rerun can skip it.
unit = UnitSpec.create(pipeline="github-issues", source="issues", unit_key="page=1", payload={})

store = StateStore(Path("./state/github-issues.db"))
store.register(unit)
...  # fetch, then write
store.mark_done(unit.unit_id, row_count=100, byte_count=8192)
store.close()
```

- State model and idempotency (Korean): [docs/02-architecture.md](https://github.com/Meerkatia/de-arsenal/blob/main/docs/02-architecture.md)
- Guarantees and limits: [docs/08-limits.md](https://github.com/Meerkatia/de-arsenal/blob/main/docs/08-limits.md)
- Part of [DE Arsenal](https://github.com/Meerkatia/de-arsenal#readme)
