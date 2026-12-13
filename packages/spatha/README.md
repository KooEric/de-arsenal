# Spatha

A library that decides which tasks of a dependency graph can run now, from their
dependencies, readiness signals, priorities and time windows. It has no scheduler daemon:
your cron job or loop calls it.

```bash
pip install spatha
```

```python
from spatha import TaskSpec, Workflow

workflow = Workflow(
    tasks=[
        TaskSpec(name="collect", signals=["source-ready"]),
        TaskSpec(name="transform", depends_on=["collect"], priority=10),
    ]
)
completed = workflow.run_ready(lambda task: print(f"run {task.name}"), signals={"source-ready"})
```

- A missing dependency, a duplicate task name or a cycle is an error when the workflow is built.
- The order of runnable tasks is deterministic.
- An optional file lock per task keeps two processes from running the same task at once.

Part of [DE Arsenal](https://github.com/Meerkatia/de-arsenal#readme).
