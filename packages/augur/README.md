# Augur (`de-augur`)

Ask a Parquet lake a question in plain language. Augur finds the relevant tables, has an LLM
write the SQL, runs it in DuckDB, and counts why answers go wrong.

Schema retrieval (tables, columns, sample values) feeds the prompt. Every call is written to a
trace file (JSONL). `augur eval` compares each result with a golden SQL result and classifies
the failure. There is no vector database, no provider SDK (plain httpx) and no embeddings
(retrieval is lexical). To change retrieval, add one `retrieve.Scorer` implementation.

```
question ─▶ retrieve(catalog) ─▶ prompt ─▶ LLM ─▶ SQL ─▶ guard(SELECT only) ─▶ DuckDB
                │                                            │ error? → repair ×1
                └── SchemaDoc (table, path, columns, samples) └──────────────▶ Trace
```

## Usage

```bash
pip install de-augur
augur auth set anthropic                 # hidden prompt, saved to ~/.config/augur/credentials.json (0600)
augur auth status                        # env | file | none; shows the first 4 characters only

augur index eval/sources.yaml            # {tables: {orders: './data/orders/*.parquet'}} -> catalog.json
augur ask "How many orders are paid?"    # SQL on stderr, rows on stdout (JSONL)
augur eval eval/cases.yaml               # counts per failure mode, results as Parquet and JSONL
augur report                             # failure modes across runs
gladius query "SELECT failure_mode, count(*) FROM './data/augur/eval/*.parquet' GROUP BY 1"
```

Augur looks for the key in `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`, then in the file written by
`augur auth set`, then asks with a hidden prompt when run in a terminal. It does not take the key
as an argument, because that would leave it in the shell history. `AUGUR_HOME` moves the file.
The key is never written to a trace, a log or a `repr`.

For a remote OpenAI-compatible API (Gemini, Groq, OpenRouter), use `--provider openai` with
`OPENAI_BASE_URL`. The key still goes in `OPENAI_API_KEY`.

```bash
export OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
augur eval packages/augur/eval/cases.yaml --provider openai --model gemini-flash-latest
```

For a model on your own machine (rapid-mlx, `mlx_lm.server`, Ollama, LM Studio), use
`--provider local`. It needs no key, and the question and schema stay on the machine. Pass the
model id your server reports as `--model`.

```bash
export AUGUR_LOCAL_BASE_URL=http://localhost:8000/v1   # the default; Ollama is http://localhost:11434/v1
augur eval packages/augur/eval/cases.yaml --provider local --model <model-id>
augur report   # the provider column reads local:<model-id>, next to Claude and OpenAI runs
```

| Variable | Default | Meaning |
|---|---|---|
| `AUGUR_LOCAL_BASE_URL` | `http://localhost:8000/v1` | Server address |
| `AUGUR_LOCAL_API_KEY` | (none) | Only when the server asks for a key |
| `AUGUR_LOCAL_TIMEOUT` | `600` | Seconds per call; local models are slow to read a prompt |

## Read-only guard

Generated SQL passes two checks.

1. **Statement check.** DuckDB's parser (`extract_statements`) splits the text. Augur runs it
   only when there is exactly one statement and it is a SELECT (including `WITH`, a
   parenthesised SELECT and UNION). A `COPY` after a `-- comment`, `SELECT 1; COPY ...` and
   `EXPLAIN ANALYZE COPY ...` are recorded as NON_SELECT. Text that does not parse is left to
   fail at execution as EXEC_ERROR.
2. **Connection.** Extension auto-install and auto-load are off, `allowed_directories` is set to
   the folders of the catalog's paths, then `enable_external_access=false` and
   `lock_configuration=true`. A file outside those folders (`read_text('/etc/hosts')`) or an
   `https://` path raises a Permission Error, and SQL cannot change the settings back. Golden
   SQL runs on the same connection.

Up to 0.6.16 the guard was a regular expression on the first word, and the cases above wrote
files.

## Failure modes (classified automatically, in stage order)

| Mode | Condition | Layer at fault |
|---|---|---|
| RETRIEVAL_MISS | A table in the case's `tables` is missing from the retrieved set | retrieve |
| NON_SELECT | A writing statement, blocked before execution | prompt or model |
| UNANSWERABLE | The model declined a question that has an answer | prompt or model |
| HALLUCINATED_TABLE | The SQL reads a path that is not in the catalog | prompt or model |
| HALLUCINATED_COLUMN | DuckDB reports "not found in FROM clause" | schema rendering or model |
| EXEC_ERROR | Any other execution failure, such as a syntax error | model |
| WRONG_SHAPE | It ran, but the column or row count differs from the golden result | semantics (grouping, filter) |
| WRONG_RESULT | Same shape, different values | semantics (condition, literal) |
| CORRECT | The two results are equal as sets | |

A failure at an early stage causes failures later, so RETRIEVAL_MISS wins over a matching
result: an answer that was right by luck is not a signal to act on.

## Case file

```yaml
cases:
  - id: l3-001
    question: Total paid revenue per product name.
    golden_sql: SELECT ... JOIN ...
    tables: [orders, products]     # tables that retrieval has to find
    answerable: true               # false means UNANSWERABLE is the right answer
    notes: free text (manual labels, what the trap is)
```

The bundled `eval/cases.yaml` has 42 cases: L1 single aggregates, L2 filters and groups, L3
joins, L4 time, L5 traps (no answer, a literal that does not exist, a request for DML, Korean),
and `lit` cases that test whether a name literal is spelled right without sample values.
`eval/make_fixture.py` builds the synthetic data from a fixed seed.

## What it does not do

- Check ORDER BY. Results are compared as sets; mark a case whose answer is an order in `notes`.
- Promise retrieval quality over hundreds of schemas. That is the limit of lexical retrieval,
  and the thing the eval measures.
- Retry more than once. A query that one repair does not fix counts as a failure.
