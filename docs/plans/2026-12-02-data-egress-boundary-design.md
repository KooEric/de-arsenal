# 데이터 유출 경계 (Data egress boundary) 설계

상태: 초안 (2026-12-02)

## 왜

사용자 본인의 데이터(picca, 카드 혜택 수집 결과 같은 개인 금융·행동 데이터)를 지키는 것이 1차 목적이다.
같은 장치를 de-arsenal의 공개 기능으로 내세운다:

> de-arsenal이 데이터를 밖으로 내보내는 길(LLM 프롬프트, 에이전트가 읽는 미리보기, 로그·에러, 외부 엔드포인트)은
> 모두 한 경계를 지난다. 민감한 값은 허락 없이 그 경계를 넘지 않고, `censor`가 그 사실을 근거와 함께 보여 준다.

## 지금 상태 (코드 확인)

| 경로 | 지금 | 문제 |
|---|---|---|
| Augur 스키마 프롬프트 | `packages/augur/src/augur/catalog.py:39`가 컬럼마다 최빈값 5개(`e.g. [...]`)를 붙인다 | 이메일·전화번호·카드번호 컬럼이면 실제 값이 LLM 제공자에게 간다 |
| `ask` 스킬 | 에이전트가 `SELECT * ... LIMIT 5`와 `SUMMARIZE`를 읽는다 | 원본 행과 min/max가 에이전트 컨텍스트로 간다. 수집 텍스트에 섞인 프롬프트 인젝션도 그대로 읽힌다 |
| 에러·로그 가리기 | hasta `redact.py`, pilum `destination.py:135`, pugio `sinks/redshift.py:173`, censor `postgres.py:51`에 각자 구현 | 같은 일을 네 번 한다. 규칙(최소 길이, URL 비밀번호 처리)이 조금씩 다르다 |
| Pilum 전송 | `body`가 없으면 `dict(record)` 전체를 보낸다 | 어떤 컬럼이 외부로 나가는지 점검하는 곳이 없다 |
| 민감도 메타데이터 | Aquila `tag ... pii=true`는 데이터셋 단위이고 강제하지 않는다 | 컬럼 단위 정보가 없다 |
| clawscan GuardEvent | Vigil에 넣을 방법이 없다 | 에이전트 런타임 이벤트를 탐지 룰로 볼 수 없다 |

`augur/keys.py`의 `mask()`는 키 미리보기용이라 이번 범위가 아니다.

## 목표

- **G1 가리기 한 곳**: `arsenal_core.security.redact`가 알려진 시크릿 치환, URL 자격증명 가리기, 패턴 기반 시크릿 탐지를 맡는다. hasta·pilum·pugio·censor는 이것을 쓴다.
- **G2 컬럼 민감도 분류**: 이름과 값 표본으로 컬럼을 `sensitive` / `categorical` / `free_text` / `plain`으로 나눈다. 사용자가 프로젝트 파일로 덮어쓸 수 있다.
- **G3 LLM 전송 허용 목록**: LLM에 가는 스키마는 한 함수로 만든다. 표본 값은 `categorical`이면서 `sensitive`가 아닌 컬럼만 붙는다. 그 밖의 컬럼은 이름과 타입만 간다.
- **G4 안전한 미리보기**: `arsenal peek <source>`가 스키마, 요약, 표본 행을 보여 주되 `sensitive` 컬럼 값은 가리고, 인젝션 의심 텍스트는 표시만 남기고 뺀다. `ask`·`detect` 스킬은 `SELECT * LIMIT`·`SUMMARIZE` 대신 이것을 쓴다.
- **G5 Censor 등급**: `censor`의 security 체크가 "무엇이 밖으로 나갈 수 있는가"를 근거와 함께 보여 준다.
- **G7 Pilum 차단**: 민감 컬럼이 든 전송은 스펙의 `safety.allow_sensitive`에 적힌 경우에만 나간다.
- **G6 clawscan → Vigil**: `vigil unpack`이 clawscan GuardEvent JSONL을 `events`로 바꾸고, 시작용 룰 몇 개를 함께 낸다.

## 비목표

- 저장 시 암호화, 접근 제어, 사용자·권한 관리
- 네트워크 수준 차단(방화벽, 프록시). 경계는 de-arsenal 코드 안의 경로에만 적용된다
- 사용자가 직접 쓴 SQL 결과(`arsenal query`) 가리기. `peek`만 가린다
- LLM으로 민감도를 판단하기. 분류는 결정적 규칙만 쓴다
- clawscan(Go)과 코드 공유. 패턴 목록의 형식만 맞춘다
- 무엇을 보냈는지 기록하는 전송 로그(v1에서 제외)

## 실패로 볼 것 (반목표)

- **안심만 주는 기능**: README의 Security model 절에 막는 것과 막지 않는 것을 둘 다 쓴다. "가린다"고 적힌 경로마다 테스트가 있어야 한다.
- **Augur 정확도 붕괴**: 카테고리 값(`status='cancelled'`)은 SQL 생성에 필요하다. 그래서 G3는 표본 전부를 끄지 않고 `categorical` 표본만 남긴다. 변경 전후로 Augur eval(`docs/10-augur-eval-protocol.md`) 점수를 비교하고, 떨어지면 보고한다.
- **모르면 내보내기**: 분류가 불확실하면 LLM 쪽은 값을 보내지 않는 쪽으로 정한다(fail closed).

## 접근 방식

| 방식 | 내용 | 판단 |
|---|---|---|
| **A. arsenal-core + Censor (선택)** | 공용 코드는 `arsenal_core.security`, 등급은 Censor, 공개 설명은 README Security model | 새로 설치할 패키지 없음. 모든 도구가 같은 규칙을 씀 |
| B. 새 패키지(`de-lorica`) | A와 같은 내용 + 자체 CLI | 이름 붙여 내세우기 쉽지만 의존과 배포가 하나 늘고 기능은 A와 같음 |
| C. Censor 점검만 | 점검·등급만, 강제 없음 | Augur에서 나가는 값을 막지 못해 목표와 맞지 않음 |

사용자가 A를 골랐다(2026-12-02).

## 설계

### `arsenal_core.security` (새 하위 패키지)

의존성은 지금의 arsenal-core 그대로(pydantic, pyyaml, tenacity)다. DuckDB를 쓰지 않는다. 값을 읽는 일은 호출하는 쪽이 하고, 이 모듈은 이름과 값 목록을 받아 판단만 한다.

| 모듈 | 내용 |
|---|---|
| `redact.py` | `MASK = "***"`, `redact(text, secrets)`(4자 미만 무시, URL이면 비밀번호도), `redact_url(url)`, `find_secrets(text) -> list[SecretHit]`(패턴 기반) |
| `patterns.yaml` + `patterns.py` | 시크릿 패턴(AWS, GitHub, Slack, `sk-`, `sk-ant-`, 개인키 블록, URL·DSN 비밀번호)과 PII 값 패턴(이메일, 한국 휴대폰, 주민등록번호, Luhn 검증 카드번호, 계좌번호 후보). 형식은 clawscan `rules/builtin.yaml`의 `id / name / severity / category / regex`를 따른다. censor `checks/security.py`의 패턴을 여기로 옮긴다 |
| `sensitivity.py` | `classify(name, dtype, samples, distinct_count, row_count) -> Sensitivity`. 규칙은 아래 표. 결과는 frozen 모델 |
| `overrides.py` | 현재 작업 디렉터리의 `sensitivity.yaml` 읽기(없으면 빈 설정). `columns: {"orders.email": sensitive, "*.memo": plain}` 형태. 키는 `<dataset>.<column>`이고 `<dataset>`은 `*` 또는 fnmatch 패턴이다. 데이터셋 이름은 도구마다 이렇게 정한다(아래 "데이터셋 이름") |
| `egress.py` | `llm_schema(columns) -> list[LlmColumn]`: G3 허용 목록 변환. `preview_value(value, sensitivity) -> str`: G4 가리기 |
| `injection.py` | `injection_score(text) -> InjectionHit | None`. clawscan `internal/scanner/prompt_injection.go`의 문구 목록을 옮기고 한국어 문구를 더한다 |

분류 규칙 (먼저 맞는 것이 이긴다):

1. `sensitivity.yaml`에 적힌 값
2. 컬럼 이름이 민감 이름 패턴(`email`, `phone`, `mobile`, `ssn`, `rrn`, `jumin`, `card`, `account`, `password`, `token`, `address`, `birth`, `name`이 단어로 들어간 것 등)과 맞으면 `sensitive`
3. 표본 값 중 하나라도 PII 값 패턴에 맞으면 `sensitive`
4. 문자열 타입이고 고유값 수가 50 이하이며 행 수 대비 고유값 비율이 낮으면 `categorical`
5. 문자열 타입의 나머지는 `free_text`
6. 숫자·날짜·불리언은 `plain`

`categorical` 기준값(50)과 비율은 상수로 두고, 구현 단계에서 eval 데이터로 정한다.

Aquila에서 `pii=true` 태그가 붙은 데이터셋이면 4·5번 결과 중 `free_text`도 `sensitive`로 본다(설계자 결정). 태그는 호출하는 쪽(Augur)이 `classify(..., dataset_pii=True)`로 넘긴다.

데이터셋 이름 (설계자 결정):

| 도구 | `<dataset>` |
|---|---|
| Augur | `sources.yaml`의 테이블 이름, Aquila 소스면 Aquila 데이터셋 이름 |
| `arsenal peek` | `--dataset` 값. 없으면 경로 glob의 첫 고정 디렉터리 이름(`./data/clean/*.parquet` → `clean`) |
| Censor | 기존 `derive.py`가 붙이는 타깃 이름 |

키를 `*.<column>`으로 쓰면 도구와 상관없이 맞는다. README 예시는 이 형태를 먼저 보여 준다.

### G3 Augur

- 분류는 **색인 시점**에 한다(설계자 결정). `catalog.py`가 표본과 고유값 수를 읽고 바로 분류해, `categorical`이면서 `sensitive`가 아닌 컬럼의 표본만 `catalog.json`에 저장한다. 디스크에도 민감 표본이 남지 않으므로 에이전트가 그 파일을 읽어도 새지 않는다. `sensitivity.yaml`을 바꾸면 다시 색인해야 하고, 색인 파일에 사용한 설정의 해시를 저장해 다르면 경고한다.
- `SchemaDoc.render()`는 `egress.llm_schema()`를 거친 컬럼만 그린다(이중 안전장치).
- **수정 프롬프트**: `generate.py`가 DuckDB 오류 문구를 LLM에 다시 보낼 때 `redact`와 PII 값 패턴 가리기를 거친다. 변환 오류처럼 실제 값이 든 문구를 테스트로 고정한다.
- `augur ... --no-samples` 옵션으로 표본을 모두 끌 수 있다.
- 렌더된 프롬프트에 `sensitive` 컬럼의 표본 값이 없다는 것을 테스트로 고정한다.

### G4 `arsenal peek`

```
arsenal peek './data/clean/*.parquet' [--rows 5] [--show-sensitive]
```

- 출력: 컬럼별 이름, 타입, 분류, NULL 비율. `plain` 컬럼만 min/max. 표본 행 N개.
- `sensitive` 값은 `***`. `free_text`는 앞 40자까지 보이고, 인젝션 의심이면 `[의심 텍스트 생략: N자]`.
- `--show-sensitive`는 사람이 터미널에서 직접 볼 때만 쓴다. 스킬 문서에는 쓰지 말라고 적는다.
- `ask`, `detect` 등 데이터를 읽는 스킬의 "테이블 먼저 보기" 단계를 `arsenal peek`으로 바꾼다. 집계 쿼리(`COUNT`, `SUM`)는 지금처럼 `arsenal query`를 쓴다.

### G1 가리기 통합

- hasta `redact.py`의 두 함수, pilum `Destination.redact`, pugio `mask_secrets`, censor `postgres.redact`의 문자열 치환 부분을 `arsenal_core.security.redact`로 바꾼다. 패키지마다 어떤 시크릿을 넘기는지는 그대로 둔다.
- 기존 각 패키지의 가리기 테스트는 지우지 않고 그대로 통과해야 한다. 도구마다 다른 동작(hasta의 URL 쿼리 값 가리기, censor의 `<redacted-dsn>` 표시와 key=value DSN 비밀번호, `options=statement_timeout` 제거)은 `mask` 인자와 호출하는 쪽의 추가 처리로 유지한다.

### G7 Pilum 전송 차단 (사용자 결정, 2026-12-02)

- `SafetySpec`에 `allow_sensitive: list[str] = []`(컬럼 이름)를 더한다.
- `pilum run`은 `plan_dispatch` 뒤, 기존 `check_safety` 옆에서 `check_sensitive`를 돈다.
  1. 실제로 나가는 컬럼을 구한다. `body`와 `text`가 없으면 레코드의 모든 컬럼, 있으면 템플릿이 참조하는 컬럼.
  2. 원본 행 표본으로 그 컬럼들을 `classify()`한다(`sensitivity.yaml` 적용).
  3. `sensitive`인데 `allow_sensitive`에 없는 컬럼이 있으면 `FatalError`로 거부한다. 메시지에는 컬럼 이름과 고치는 법(`body`로 필요한 컬럼만 고르기, 또는 `safety.allow_sensitive`에 적기)을 쓰고 값은 넣지 않는다.
- `pilum plan`은 거부하지 않고 같은 내용을 경고로 보여 준다. 사람이 미리 확인할 수 있게 하기 위해서다.
- `--confirm-*` 같은 실행 옵션으로 우회하지 않는다. 허용은 스펙 파일에만 남긴다. 그래야 리뷰와 Censor에서 보인다.
- 업그레이드 영향: `body` 없이 민감 컬럼이 든 소스를 보내던 스펙은 멈춘다. CHANGELOG와 `docs/upgrade-0.9.md`에 적는다. 결정은 `docs/adr/PL-ADR-6-sensitive-columns.md`로 남긴다.
- Censor는 `allow_sensitive`에 적힌 컬럼을 "허용된 외부 전송"으로 정보 항목에 보여 준다. Pilum 스펙은 Censor CLI 인자(`--dispatch <path>`, 여러 번 가능)로 받는다. `arsenal.yaml` 스키마는 바꾸지 않는다.

### G5 Censor

`checks/security.py`에 결과 항목을 더한다. 각 항목은 지금의 `CheckResult` 형식(근거 위치, 고칠 방법)을 따른다.
표의 "정보"는 `Status.NA`(점수 영향 없음), "경고"는 `Status.WARN`이다. 차단(`FAIL`) 항목은 새로 만들지 않는다.
출력 Parquet을 읽는 항목(민감 컬럼 목록, 인젝션 의심)은 `standard` 단계에서만 돈다. `quick`은 파일만 읽는 항목만 본다(설계자 결정).

| 항목 | 근거 | 등급 영향 |
|---|---|---|
| 스펙 속 시크릿 (기존) | 파일·줄 | 지금과 같음 |
| 민감 컬럼 목록 | 출력 Parquet 표본으로 분류한 결과 | 정보 |
| LLM에 값이 나갈 수 있는 민감 컬럼 | `sensitivity.yaml`에서 `plain`으로 덮어쓴 민감 이름 컬럼 | 경고 |
| Pilum 허용된 외부 전송 | `--dispatch`로 받은 스펙의 `safety.allow_sensitive` | 정보 |
| 수집 텍스트의 인젝션 의심 | 출력 `free_text` 컬럼 표본에서 찾은 건수 | 경고 |
| 에이전트 설정 (기존 `agent.py`) | settings deny 규칙 | 지금과 같음 |

### G6 clawscan → Vigil

- `vigil unpack --format clawscan <events.jsonl>`이 GuardEvent를 **기존** `EVENT_COLUMNS`에 넣는다. 스키마는 바꾸지 않는다(설계자 결정). `service`=`"clawscan"`, `action`=GuardEvent `action`, `actor_id`=`agent_id`, `resource`=`target`, `outcome`=`decision`, `raw`=원본 JSON 전체. 세션(`session_key`, `run_id`)과 `executable`은 룰에서 `raw`의 JSON 추출로 읽는다. 대응표를 `docs/reference/vigil-ocsf-mapping.md`에 더한다.
- 시작용 룰: 에이전트 세션의 `secret.read`, `curl|wget ... | sh` 형태의 `exec.spawn`, `deny` 결정 후 같은 세션에서 같은 대상 재시도. 룰마다 걸려야 하는 케이스와 걸리면 안 되는 케이스를 둔다(Vigil 규칙).
- clawscan 쪽 코드는 바꾸지 않는다. clawscan은 이미 실행마다 `events.jsonl`을 쓴다(`internal/guard/run.go`, 필드는 `internal/scanner/types.go:88`).

### 공개 설명

README(영문·한국어)에 `Security model` 절을 더한다: 경계가 덮는 경로 4개, 덮지 않는 것(비목표 목록), `censor`로 확인하는 법, `sensitivity.yaml` 예시.

## 제약

- Python 3.11+, arsenal-core 의존성 추가 없음
- frozen 모델, 입력을 바꾸지 않는 함수(불변성)
- 파일 400줄 안팎, 최대 800줄
- 테스트 먼저(TDD), 새 코드 커버리지 80% 이상
- 패키지 버전과 CHANGELOG는 `docs/release.md` 절차를 따른다

## 순서

1. `arsenal_core.security`: redact, patterns, sensitivity, overrides, egress, injection
2. G1 가리기 통합(동작 변화 없음, 리팩터)
3. G3 Augur + eval 전후 비교
4. G4 `arsenal peek` + 스킬 문서 수정
5. G7 Pilum 전송 차단 + PL-ADR-6
6. G5 Censor 항목
7. README Security model + 업그레이드 문서
8. G6 Vigil clawscan 형식(독립, 아무 때나 가능)

## 구현자에게 맡기는 것

- `categorical` 기준값과 비율, 민감 이름 패턴의 정확한 목록
- `peek`의 출력 형식(표 모양), 에러 메시지 문구
- 인젝션 문구 목록의 한국어 확장 범위
- 계좌번호 패턴을 넣을지(오탐이 많으면 제외하고 기록)
