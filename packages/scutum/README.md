# Scutum (`de-scutum`)

A library with two small parts: a data contract checked against an Arrow `RecordBatch`, and
a cross-process file lock with bounded retry.

```bash
pip install de-scutum
```

```python
import pyarrow as pa
from scutum import ContractColumn, DataContract

contract = DataContract(
    name="orders",
    columns=[ContractColumn(name="id", type="int64", nullable=False)],
)
report = contract.check(pa.RecordBatch.from_pydict({"id": [1, 2, None]}))
print(report.ok, report.violations)
# False (ContractViolation(field='id', message='contains null values'),)
```

A contract checks that each column exists, has the declared Arrow type and holds no nulls
when `nullable` is false; columns outside the contract are violations unless
`allow_extra=True`. Pugio applies it through a pipeline's `contract` block, with a block,
quarantine or warn policy.

`FileLock` creates a lock file with `O_EXCL` and retries with backoff. The file records its
owner's process id and host, and a lock whose owner no longer runs on the same host is taken
over. On Windows, and for an owner on another host, a lock left behind by a killed process
has to be removed by hand.

The distribution is `de-scutum`; the import name is `scutum`.
Part of [DE Arsenal](https://github.com/Meerkatia/de-arsenal#readme).
