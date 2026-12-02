# Augur (`de-augur`)

> 점술관. 자연어를 SQL로 옮기되, 근거(스키마)를 대고, 틀리면 왜 틀렸는지 센다.

Parquet 레이크에 자연어로 질문한다. 스키마 RAG(테이블·컬럼·샘플값 검색) → LLM →
DuckDB 실행. 모든 호출은 trace(JSONL)로 남고, `augur eval`은 골든 SQL과 실행 결과를
대조해 실패 모드를 자동 분류한다. 벡터 DB 없음, SDK 없음(httpx), 임베딩 없음(어휘 검색).
필요해지면 `retrieve.Scorer` 구현체 하나를 추가한다.

```
question ─▶ retrieve(catalog) ─▶ prompt ─▶ LLM ─▶ SQL ─▶ guard(SELECT only) ─▶ DuckDB
                │                                            │ error? → repair ×1
                └── SchemaDoc (table, path, columns, samples) └──────────────▶ Trace
```

## 사용

```bash
pip install de-augur
augur auth set anthropic                 # 숨김 입력 → ~/.config/augur/credentials.json (0600)
augur auth status                        # env | file | none — 값은 앞 4자리만

augur index eval/sources.yaml            # {tables: {orders: './data/orders/*.parquet'}} → catalog.json
augur ask "How many orders are paid?"    # SQL은 stderr, 결과는 stdout(jsonl)
augur eval eval/cases.yaml               # 실패 모드별 집계 + Parquet/JSONL 기록
augur report                             # run 간 추이
gladius query "SELECT failure_mode, count(*) FROM './data/augur/eval/*.parquet' GROUP BY 1"
```

키는 `ANTHROPIC_API_KEY`/`OPENAI_API_KEY` 환경변수 → `augur auth set`으로 저장한 파일 →
(TTY라면) 실행 시 숨김 프롬프트 순으로 찾는다. 인자로는 받지 않는다 — 셸 히스토리에 남는다.
파일 위치는 `AUGUR_HOME`으로 바꿀 수 있다. 키는 trace·로그·`repr`에 절대 찍히지 않는다.

원격 OpenAI 호환 API(Gemini, Groq, OpenRouter)는 `--provider openai`에 `OPENAI_BASE_URL`을
준다. 키는 그대로 `OPENAI_API_KEY`에 넣는다.

```bash
export OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
augur eval packages/augur/eval/cases.yaml --provider openai --model gemini-flash-latest
```

내 컴퓨터의 모델(rapid-mlx, `mlx_lm.server`, Ollama, LM Studio)은 `--provider local`을 쓴다.
키가 필요 없고, 질문과 스키마가 컴퓨터 밖으로 나가지 않는다. `--model`에는 서버가 제공하는 모델 id를 준다.

```bash
export AUGUR_LOCAL_BASE_URL=http://localhost:8000/v1   # 기본값. Ollama는 http://localhost:11434/v1
augur eval packages/augur/eval/cases.yaml --provider local --model <모델-id>
augur report   # provider 열이 local:<모델-id>로 남아 Claude·OpenAI 실행과 나란히 비교된다
```

| 환경변수 | 기본값 | 뜻 |
|---|---|---|
| `AUGUR_LOCAL_BASE_URL` | `http://localhost:8000/v1` | 서버 주소 |
| `AUGUR_LOCAL_API_KEY` | (없음) | 서버가 키를 요구할 때만 |
| `AUGUR_LOCAL_TIMEOUT` | `600` | 호출당 초. 로컬 모델은 프롬프트 처리가 느리다 |

## 읽기 전용 가드

생성 SQL은 두 겹으로 막는다.

1. **문장 판정.** DuckDB 파서(`extract_statements`)로 나눠, 문장이 정확히 하나이고 종류가 SELECT일
   때만 실행한다(`WITH`·괄호 SELECT·UNION 포함). `-- 주석` 뒤의 `COPY`, `SELECT 1; COPY ...`,
   `EXPLAIN ANALYZE COPY ...`는 NON_SELECT로 기록된다. 파싱이 안 되는 문장은 실행 단계의 EXEC_ERROR로 둔다.
2. **실행 연결.** 확장 자동 설치·로드를 끄고, `allowed_directories`를 카탈로그 경로의 폴더로 건 뒤
   `enable_external_access=false`, `lock_configuration=true`. 카탈로그 폴더 밖 파일(`read_text('/etc/hosts')`)과
   `https://` 경로는 Permission Error가 나고, SQL로 설정을 다시 열 수 없다. 골든 SQL도 같은 연결에서 돈다.

0.6.16까지는 SQL 첫 단어만 보는 정규식이라 위 우회가 실제로 파일을 썼다.

## 실패 모드 (자동 분류, 단계 순)

| 모드 | 판정 | 원인 층 |
|---|---|---|
| RETRIEVAL_MISS | 케이스의 `tables`가 검색 결과에 없음 | retrieve |
| NON_SELECT | 쓰기 문장 — 실행 전 차단 | prompt/model |
| UNANSWERABLE | 모델이 답 불가 선언(정답은 answerable) | prompt/model |
| HALLUCINATED_TABLE | 카탈로그에 없는 경로 참조 | prompt/model |
| HALLUCINATED_COLUMN | DuckDB "not found in FROM clause" | schema render/model |
| EXEC_ERROR | 그 외 실행 실패(문법 등) | model |
| WRONG_SHAPE | 실행됐지만 컬럼 수/행 수가 골든과 다름 | semantic (집계 축·필터) |
| WRONG_RESULT | 모양은 같은데 값이 다름 | semantic (조건·리터럴) |
| CORRECT | 집합 비교 일치 | — |

앞 단계 실패가 뒷 단계 실패를 만든다. 그래서 RETRIEVAL_MISS가 결과 일치보다 우선한다 —
"우연히 맞은 것"은 개선 신호가 아니다.

## 케이스 파일

```yaml
cases:
  - id: l3-001
    question: Total paid revenue per product name.
    golden_sql: SELECT ... JOIN ...
    tables: [orders, products]     # 검색이 반드시 맞혀야 하는 테이블
    answerable: true               # false면 UNANSWERABLE이 정답
    notes: 자유 텍스트 (수동 라벨, 함정 설명)
```

동봉 `eval/cases.yaml` 42건 = L1 단일 집계 · L2 필터/그룹 · L3 JOIN · L4 시간 · L5 함정
(답 불가, 없는 리터럴, DML 유도, 한국어) · lit 이름 리터럴(표본 없이 값 표기를 맞히는지). `eval/make_fixture.py`가 seed 고정 합성 데이터를 만든다.

## 하지 않는 것

- ORDER BY 의미 검증(집합 비교만). 순서가 답인 케이스는 `notes`에 표시.
- 스키마 수백 개 규모의 검색 품질 보장 — 어휘 검색의 한계이며 측정 대상.
- 자동 재시도 2회 이상. 1회 repair로 못 고치면 실패로 센다.
