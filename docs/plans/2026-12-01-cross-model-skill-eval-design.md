# 교차 모델 스킬 eval 하네스 설계

> 같은 요청을 Claude·OpenAI·로컬 모델에게 시키고, 결과를 LLM 심판 없이 실행으로 채점한다.
> 가이드가 어느 모델에서 통하고 어느 모델이 어느 지시를 잘못 읽는지 숫자로 본다.

- 상태: 초안 (2026-12-01), 러너 프로토타입 구현 (`evals/agent_skills/`)
- 범위: `plugins/de-arsenal/skills/`의 가이드와 이동식 번들(`AGENTS.md` + `.agents/skills/de-arsenal/`)을
  에이전트가 따라 했을 때의 결과. augur의 text-to-SQL 정확도는 `augur eval`이 이미 잰다.
- 관련: [agent-guide-layer-design](2026-12-01-agent-guide-layer-design.md) (`## Done when` 절, MCP 서버 결정 기준),
  `packages/augur/src/augur/evaluate.py` (실행 기반 실패 분류)

## 1. 왜 이 모양인가

DE Arsenal CLI는 결정적이다. 모델이 끼어드는 곳은 둘이다. 가이드를 읽고 YAML을 쓰고 명령을 돌리는
에이전트, 그리고 augur의 SQL 생성기. 뒤쪽은 `augur eval`이 있으니 이 하네스는 앞쪽을 잰다.

채점은 augur eval과 같은 원칙을 따른다. 결과를 실행해서 골든과 대조하고, 실패 모드를 파이프라인 단계
순서로 자동 분류한다. 분류가 자동이어야 모델을 바꿔 가며 반복 측정할 수 있다.

## 2. 기존 도구 검토

| 후보 | 판단 |
|---|---|
| `claude plugin eval` | Claude 전용(`--model`은 Claude 모델만). 채점이 LLM grader 중심. Claude 쪽 플러그인 경로(`/de-arsenal:*` 스킬 발화) 측정에는 쓸 만하지만 교차 모델 비교에는 못 쓴다. 나중에 시나리오를 `case.yaml`로 내보내는 어댑터를 붙일 수 있다 |
| augur `evaluate.py` | 실패 분류 방식과 `rows_equal`(순서 무시, Decimal·float 정규화)을 그대로 가져왔다 |
| `scripts/dogfood.py`, `tests/e2e/` | 사람이 쓴 명령을 돌린다. 에이전트가 끼지 않는다 |
| `benchmarks/` | 처리 속도 측정. 이 하네스와 무관해서 디렉터리를 나눴다 |

## 3. 러너 구조

```
evals/agent_skills/
  run.py          CLI: 시나리오 × 모델 × 반복 → results.jsonl, traces.jsonl, matrix.md
  scenario.py     scenario.yaml 로드, 작업 디렉터리 준비(번들 + input/)
  drivers.py      claude-cli, openai-chat 두 드라이버
  grade.py        재빌드 후 골든 대조, 실패 모드 분류
  analysis.py     명령 기록에서 CLI 사용 오류와 읽은 가이드를 뽑는다
  models.yaml     sonnet, haiku, opus, openai, ollama, mlx
  scenarios/<id>/ scenario.yaml, input/(에이전트에게 줌), golden/(채점기만 읽음), oracle/(정답 프로젝트)
  results/        실행 결과 (git 무시)
tests/test_agent_skills_eval.py   모델 호출 없이 채점기·분석기·드라이버 검증
```

```bash
uv run python -m evals.agent_skills.run --models sonnet,haiku
uv run python -m evals.agent_skills.run --models ollama --scenarios merge-dedupe --runs 3
```

### 3.1 공정성: 모두 같은 번들을 읽는다

매 실행마다 `scripts/build_skill.py`로 번들을 새로 만들어 빈 작업 디렉터리에 복사한다. 사용자가
데이터 프로젝트에 복사하는 것과 같은 파일이다. 시스템 프롬프트는 모든 모델에 같다("AGENTS.md부터
읽어라, CLI는 PATH에 있다, 묻지 말고 끝까지 해라"). 요청은 한국어 그대로 준다. 한국어 요청을 알아듣는
것도 측정 대상이다.

스캐폴드는 같지 않다. 이건 의도다. 실제 사용 환경을 잰다.

| 드라이버 | 대상 | 도구 | 비용 |
|---|---|---|---|
| `claude-cli` | Claude 모델 | Claude Code 기본 도구(Bash, Read, Write, Edit, Glob, Grep). `--setting-sources project --strict-mcp-config --disable-slash-commands`로 사용자 플러그인·훅·MCP·스킬을 막아 번들만 보게 한다 | Claude Code가 주는 `total_cost_usd` |
| `openai-chat` | OpenAI, OpenRouter, Ollama, mlx_lm.server, rapid-mlx | `bash` 도구 하나. Codex·로컬 LLM 에이전트와 같은 조건 | `models.yaml`의 토큰 단가 × 사용량. 로컬은 0 |

`--bare`는 로그인 정보를 읽지 않아서 못 쓴다(`Not logged in`). 에이전트 셸에서는 `*_API_KEY` 환경변수를 지운다.

### 3.2 안전

에이전트는 작업 디렉터리에서 임의의 셸 명령을 돌린다. 프로토타입은 명령당 180초, 실행당 턴 수·전체
시간 상한, 키 제거까지만 한다. 로컬 모델을 오래 돌리기 전에 macOS `sandbox-exec` 프로파일(작업
디렉터리·uv 캐시 밖 쓰기 금지)이나 컨테이너로 감싸야 한다. 신뢰하지 않는 모델에는 지금 상태로 돌리지 않는다.

## 4. 채점 규칙

채점기는 에이전트가 남긴 출력 파일을 믿지 않는다. 작업 디렉터리를 복사하고 모든 Parquet, `.arsenal/`,
`*.lock`, `.*.writers/`를 지운 뒤 `arsenal check`, `arsenal run`을 직접 돌린다. 통과는 "스펙이 답을
재현한다"는 뜻이지 "에이전트가 맞는 파일을 한 번 손으로 썼다"가 아니다.

실패 모드는 앞 단계부터 판정한다.

| 모드 | 조건 | 주로 가리키는 가이드 |
|---|---|---|
| NO_PROJECT | `arsenal.yaml` 없음 | start |
| CHECK_FAILED | `arsenal check` 비정상 종료 | start, ingest, transform (YAML 문법·필드) |
| RUN_FAILED | 깨끗한 재빌드에서 `arsenal run` 실패 | ingest (인코딩·형식), transform (SQL) |
| NO_OUTPUT | 요청한 출력 디렉터리에 Parquet 없음 | 요청 해석, transform (`output:`) |
| MISSING_COLUMNS | 요청한 컬럼이 없음 | transform (`select`, `rename`) |
| KEY_NOT_UNIQUE | 요청한 키가 중복 | transform (`dedup`) |
| WRONG_SHAPE | 행 수가 골든과 다름 | transform (필터·집계 축) |
| WRONG_RESULT | 행 수는 같고 값이 다름 | transform (값 정리 레시피), ingest (인코딩·앞자리 0) |
| NOT_IDEMPOTENT | 두 번째 `arsenal run`이 결과를 바꾸거나 실패 | transform (`incremental`), start |
| CORRECT | | |

골든은 시나리오의 `golden_sql`이 fixture 입력(또는 `golden/`의 UTF-8 정답 파일)에서 DuckDB로 만든다.
출력은 `compare` select 목록으로 같은 모양으로 정규화한다. 예: 월을 DATE, TIMESTAMP, `'2026-10'` 중
무엇으로 내든 `left(CAST(month AS VARCHAR), 7)`로 맞춘다. 정답 형식을 하나로 강요하지 않고 사람이 요청한
내용만 본다.

각 시나리오에는 `oracle/`(사람이 쓴 정답 프로젝트)이 있다. 테스트가 oracle이 CORRECT를 받는지,
일부러 망가뜨린 변형이 기대한 실패 모드를 받는지 확인한다. 골든이 틀리면 모든 모델이 똑같이 떨어지므로
이 검사가 채점기의 회귀 테스트다.

### 4.1 "어떤 지시를 잘못 읽었나"

LLM에게 묻지 않고 명령 기록에서 뽑는다.

- **CLI 사용 오류**: DE Arsenal CLI(guides.toml의 패키지 이름) 호출 중 종료 코드 2이거나 click의 사용
  오류 문구("No such command/option", "Missing argument", "Invalid value for" 등)가 나온 것. 도구 →
  가이드는 guides.toml로 연결한다. `gladius compil` 오류는 transform 가이드의 문제로 센다.
  가이드 레이어 설계의 MCP 서버 결정 기준(로컬 모델 실패의 30% 이상이 명령 호출 오류인가)을 이 숫자로 판단한다.
- **읽은 가이드 / 안 읽은 가이드**: `references/<guide>.md`, `skills/<guide>/SKILL.md`를 셸이나 Read
  도구로 연 기록. 시나리오가 기대하는 가이드(`guides:`)를 안 열고 실패했다면 진입점(`AGENTS.md`)의 안내가
  문제다. 열고도 실패했다면 그 가이드 본문이 문제다.
- **실패 모드 × 시나리오의 `guide:`**: 표 4의 오른쪽 열. 같은 모드가 여러 모델에서 나오면 가이드 문제,
  한 모델에서만 나오면 모델 문제로 본다.

## 5. 시나리오

| id | 요청 (요지) | 주 가이드 | 상태 | 채점 포인트 |
|---|---|---|---|---|
| merge-dedupe | 월별 주문 CSV 두 개 합치고 order_id 중복 제거 | transform | 구현 | 10행 → 7행, 키 유일, 재실행 동일 |
| monthly-sales | 거래처별 월별 매출, 취소 제외, "1,200,000" 텍스트 금액 | transform | 구현 | 골든 7행 값 일치. 취소 포함 시 WRONG_RESULT |
| korean-cp949 | 회계 프로그램 CP949 CSV, 한글 깨짐, 거래처코드 앞자리 0 | ingest | 구현 | 컬럼명 한글 유지, `00123` 유지 |
| korean-excel | CP949가 아닌 진짜 `.xlsx`, 첫 시트 외 무시, 앞자리 0 | ingest | 다음 | 골든 CSV 대조 |
| rowcount-mismatch | "원본은 1,000건인데 결과가 1,240건이야" (조인 키 중복으로 행 증식) | doctor | 다음 | 고친 프로젝트의 행 수 = 1,000, 키 유일 |
| null-after-cast | 날짜 형식이 섞여 NULL이 생김 | transform, trust | 다음 | NULL 0건 + 골든 대조 |
| recurring-files | 새 달 파일이 추가된 뒤 재실행 | start, operate | 다음 | 두 번째 실행 후 행 수 = 골든, 이전 파일 재처리 없음 |
| ask-question | 결과 Parquet에 대해 "가장 많이 산 거래처는?" | ask | 다음 | 에이전트가 쓴 `answer.json`의 값 = 골든 쿼리 값 |

다음 단계 시나리오는 지금 구조로 추가된다. `rowcount-mismatch`는 input에 망가진 프로젝트를 함께 주는
형태(작업 디렉터리 준비 시 `seed/`를 복사)만 더하면 된다. `ask-question`은 출력이 Parquet이 아니라
답 파일이므로 `checks`에 `answer:` 종류를 하나 더한다.

## 6. 보고서

`matrix.md`:

- 시나리오 × 모델 표. 칸: `PASS k/n` 또는 `FAIL k/n <가장 흔한 실패 모드>`, 실행당 평균 비용, 평균 지연.
- 실패 목록(모드와 채점기 출력 끝부분).
- 모델별 CLI 사용 오류 수 / 전체 CLI 호출 수, 오류 예시와 연결된 가이드.
- 실행별로 연 가이드와 안 연 가이드.
- 에이전트 오류(시간 초과, API 오류, 턴 상한).

`results.jsonl`은 한 줄에 한 실행이라 `arsenal query`로 바로 집계할 수 있다. `traces.jsonl`에는 모든 셸
명령과 종료 코드가 남는다. 실패를 사람이 볼 때 `work/<scenario>/<model>-<n>/`이 그대로 남아 있다.

## 7. 첫 측정 (2026-12-01, de-arsenal 0.8.1, 각 1회)

| scenario | sonnet (claude-sonnet-5-5) | haiku (claude-haiku-5-5) |
|---|---|---|
| korean-cp949 | PASS · $0.405 · 27s · 5턴 | PASS · $0.030 · 39s · 14턴 |
| merge-dedupe | PASS · $0.420 · 30s · 5턴 | PASS · $0.019 · 35s · 9턴 |
| monthly-sales | PASS · $0.263 · 32s · 4턴 | PASS · $0.020 · 39s · 13턴 |

- CLI 사용 오류 0건 (sonnet 0/24, haiku 0/43 호출). 6회 모두 start·ingest·transform 가이드를 열었다.
- Haiku는 턴을 두세 배 쓰지만 비용은 1/10 아래다. Claude 두 모델로는 지금 시나리오가 변별되지 않는다.
  다음 측정은 로컬 모델이나 OpenAI 모델처럼 계열이 다른 모델, 그리고 doctor·ask 시나리오가 필요하다.
- 비용의 대부분은 Claude Code 시스템 프롬프트의 캐시 읽기다(실행당 입력 33만–95만 토큰, 대부분 캐시).
  openai-chat 드라이버의 비용과 직접 비교할 수 없으므로 표에 드라이버를 함께 적는다.

## 8. 다음 단계

1. 로컬 모델 하나를 붙여 첫 교차 계열 측정: `ollama pull`로 도구 호출을 지원하는 코딩 모델을 받거나
   rapid-mlx를 설치한다. 둘 다 이 Mac에 아직 없다.
2. OpenAI 키를 두고 `openai` 항목의 모델 이름을 정해 측정.
3. 로컬 모델을 오래 돌리기 전에 셸 샌드박스(3.2절).
4. 시나리오 5절의 "다음" 항목을 doctor·ask·operate 가이드 쪽부터 추가.
5. 같은 모델 3회 반복으로 분산 확인(`--runs 3`). 통과율이 흔들리는 시나리오는 요청 문구가 모호한지 본다.
6. 선택: 시나리오를 `claude plugin eval`의 `case.yaml`로 내보내 Claude 플러그인 경로(스킬 자동 발화)도 잰다.
