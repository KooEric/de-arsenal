# Onager (`de-onager`)

Merges small Parquet files in a local dataset directory into one file, and runs backfills
in an isolated workspace that replaces the dataset only when you promote it.

```bash
pip install de-onager
onager compact ./data/events --dry-run    # show which files would be merged; changes nothing
onager compact ./data/events              # merge files under 128 MB (--target-bytes)
```

- The dataset is moved to a sibling backup before the compacted copy is installed, and the
  backup is removed only after the swap succeeds. A failed install restores the original.
- Compaction refuses to run while a registered Hasta stream or Pugio run is writing to the
  dataset, or while a stream has uncommitted batches there.
- Each run appends a line to `.onager/compaction-log.jsonl` beside the dataset.
- `run_backfill` and `promote_backfill` (Python API) keep a failed backfill's workspace and
  its status for inspection.
- Local directories only. S3 and GCS paths are refused.

The distribution is `de-onager`; the import name and the command are `onager`.
Part of [DE Arsenal](https://github.com/Meerkatia/de-arsenal#readme). Limits: [docs/08-limits.md](https://github.com/Meerkatia/de-arsenal/blob/main/docs/08-limits.md).
