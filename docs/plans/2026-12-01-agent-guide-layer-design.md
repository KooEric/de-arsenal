# 에이전트 가이드 레이어 설계

> 어떤 AI 에이전트든(Claude, OpenAI 모델, Cursor, 로컬 LLM) 같은 가이드를 읽고 DE Arsenal 프로젝트의
> 모든 단계를 함께 만들고 돌린다. 가이드는 한 곳에서 쓰고, 에이전트별 파일은 전부 생성한다.

- 상태: 승인 (2026-12-01), 1–4단계 구현
- 범위: 가이드 내용과 배포 형태. 여러 모델이 한 파이프라인을 나눠 맡는 협업은 범위 밖이다.
- 관련: `augur --provider local`(키 없는 OpenAI 호환 로컬 서버), 별도로 제안된 교차 모델 eval 하네스

## 1. 지금 상태

| 항목 | 상태 |
|---|---|
| 사용자용 가이드 | `plugins/de-arsenal/skills/` 7개: start, ingest, transform, ask, trust, operate, doctor |
| 이동식 스킬 | `plugins/de-arsenal/portable/SKILL.md` + `scripts/build_skill.py` → `dist/de-arsenal.zip` (Claude, ChatGPT, Codex) |
| `AGENTS.md`, `.cursor/rules`, MCP 서버 | 없음 |
| 가이드가 다루지 않는 CLI | censor, hasta, pilum, vigil (한 번도 안 나옴), augur·ballista (start의 안정성 목록에 이름만) |

가이드 본문은 이미 특정 모델에 묶여 있지 않다. 명령과 YAML, 확인할 건수로 쓰여 있어서 셸을 쓸 수 있는
에이전트면 따라 할 수 있다. 빠진 것은 두 가지다. 가이드가 닿지 않는 단계가 있고, Codex·Cursor·로컬 LLM
에이전트가 기본으로 읽는 파일 형태로 나가지 않는다.

## 2. 패키지 → 단계 → 가이드

단계는 과제의 일곱 단계(생성, 수집, 변환, 적재, 검증, 평가, 운영)를 쓴다.

| 패키지 | 형태 | 단계 | 현재 가이드 | 결정 |
|---|---|---|---|---|
| arsenal | 우산 CLI | 생성·전 단계 | 7개 전부 | 유지 |
| pugio | CLI | 수집·적재 | ingest, trust, operate, doctor, ask, start | 유지 |
| gladius | CLI | 변환 | transform, start, trust, doctor, ingest | 유지 |
| scutum | 라이브러리 | 검증 | trust (`contract:` 블록) | 가이드 불필요. pugio·hasta YAML의 `contract:`로만 닿는다 |
| scorpio | 라이브러리 | 운영 | operate (`arsenal status`, staleness) | 가이드 불필요. `arsenal status`·`dataset --max-age-hours`로 닿는다 |
| arsenal-core | 라이브러리 | (공통) | — | 가이드 불필요. 사용자 접점 없음 |
| spatha | 라이브러리 | 운영 | — | 가이드 불필요. 어떤 CLI도 아직 쓰지 않는다. CLI에 붙으면 operate에 추가 |
| onager | CLI (beta) | 운영 | operate (compact) | 유지 |
| aquila | CLI (experimental) | 운영 | operate (lineage 두 줄) | **operate 보강**: search, describe, tag |
| censor | CLI | 평가 | 없음 | **새 가이드 `evaluate`** |
| hasta | CLI (beta) | 수집 | 없음 | **새 가이드 `stream`** |
| pilum | CLI (experimental) | 적재 | 없음 | **새 가이드 `dispatch`** |
| vigil | CLI (experimental) | 검증 (보안 탐지) | 없음 | **새 가이드 `detect`** |
| augur | CLI (experimental) | 평가·질의 | 없음 | **ask 보강**: 재사용할 NL→SQL과 모델 비교는 augur |
| ballista | CLI (beta) | 변환 (원격) | 없음 | **transform 보강**: `plan`까지만. 제출은 사람이 정한다 |

우산 CLI로 덮이는 것: `arsenal eval`은 `censor audit`을 그대로 넘기고, `arsenal.yaml`의 `streams:`와
`distributed:`는 hasta와 ballista를 `arsenal run` 안에서 부른다. 그래도 censor·hasta는 따로 가이드가 필요하다.
`arsenal eval`의 결과를 읽는 법(등급, 차원, 종료 코드)과 스트림의 체크포인트·리셋은 우산 명령만으로는
설명되지 않기 때문이다.

가이드는 패키지가 아니라 사람이 하려는 일로 나눈다. 그래서 "augur 가이드"는 없고, 질문에 답하는 일은
ask가, 모델 비교는 ask의 한 절이 맡는다.

새 가이드까지 합한 목록:

| 가이드 | 단계 | 패키지 | 상태 |
|---|---|---|---|
| start | 생성 | arsenal | 기존 |
| ingest | 수집 | pugio | 기존 |
| stream | 수집 (연속) | hasta | **초안** |
| transform | 변환 | gladius, ballista | 기존 + ballista 절 초안 |
| dispatch | 적재 (외부 전송) | pilum | **초안** |
| trust | 검증 | pugio, scutum | 기존 |
| detect | 검증 (보안 로그) | vigil | **초안** |
| evaluate | 평가 | censor | **초안** |
| ask | 질의·평가 | arsenal, augur | 기존 + augur 절 초안 |
| operate | 운영 | arsenal, scorpio, aquila, onager | 기존 + aquila 보강 |
| doctor | 장애 대응 | 전체 | 기존 |

## 3. 한 곳에서 쓰고 전부 생성한다

### 소스 (사람이 고치는 파일)

| 파일 | 내용 |
|---|---|
| `plugins/de-arsenal/skills/<guide>/SKILL.md` | 가이드 본문. Claude Code 플러그인이 이 파일을 그대로 읽으므로 생성물이 아니라 소스로 둔다 |
| `plugins/de-arsenal/portable/SKILL.md` | 진입점: 언제 어느 가이드를 읽는지, 공통 규칙 |
| `plugins/de-arsenal/guides.toml` (신규) | 가이드 ↔ 단계 ↔ 패키지 ↔ Cursor glob. 위 표의 원본 |

`guides.toml` 예:

```toml
internal = ["arsenal-core", "scorpio", "scutum", "spatha"]   # 가이드 없이 우산·YAML로 닿는 패키지

[[guide]]
name = "stream"
stage = "ingest"
packages = ["hasta"]
globs = ["**/*stream*.yaml"]
```

### 생성물 (`python3 scripts/build_skill.py`)

| 표면 | 생성 파일 | 읽는 에이전트 |
|---|---|---|
| Agent Skill | `dist/de-arsenal.zip` (`SKILL.md` + `references/*.md` + 스크립트) | Claude.ai, Claude Code, ChatGPT, Codex(`.agents/skills/`) |
| AGENTS.md | `dist/agents/AGENTS.md` + `dist/agents/.agents/skills/de-arsenal/…` | Codex, Cursor, Copilot, Aider·opencode·Goose 등 로컬 LLM 에이전트 |
| Cursor 규칙 | `dist/agents/.cursor/rules/de-arsenal.mdc` (항상 적용) + `de-arsenal-<guide>.mdc` (설명·glob으로 요청 시 적용) | Cursor |

변환 규칙:

- **AGENTS.md** = 진입점 본문 + `guides.toml`에서 만든 단계표. 링크는 `.agents/skills/de-arsenal/references/<guide>.md`로
  바꾼다. 가이드 본문은 넣지 않는다. 에이전트가 필요한 가이드만 열어 읽는다.
- **Cursor**: 항상 적용 규칙은 AGENTS.md와 같은 본문. 가이드별 `.mdc`는 frontmatter `description`(SKILL.md의
  description), `globs`(guides.toml), `alwaysApply: false`와 가이드 본문.
- 사용자 데이터 프로젝트에 설치하는 법: `dist/agents/` 안의 것을 프로젝트 루트에 복사한다. 2단계에서
  `arsenal agents install [--surface codex|cursor|all]`로 바꾼다(가이드를 arsenal 휠의 package data로 넣어야 해서
  이번 범위에서 뺀다).

이 저장소 루트의 `AGENTS.md`(DE Arsenal **개발**용 지침)는 다른 문제다. 사용자 프로젝트용 AGENTS.md와 섞지 않는다.

### 빌드 검사 (손으로 관리되는 파일이 생기지 않게)

`build_skill.py`가 생성 전에 확인하고, 하나라도 어기면 종료 코드 1로 멈춘다.

1. `skills/` 아래 디렉터리와 `guides.toml`의 `[[guide]]`가 일대일이다.
2. `packages/` 아래 모든 패키지가 어떤 가이드의 `packages`이거나 `internal`에 있다(커버리지 게이트).
3. 가이드마다 `## Done when` 절이 있다(아래 4절).
4. 가이드 하나가 250줄을 넘지 않는다(로컬 모델 컨텍스트 예산, 아래 5절).

테스트: `tests/test_build_skill.py`가 임시 디렉터리에 빌드해 세 표면이 모두 생기고, 링크가 모두 실제 파일을
가리키고, 같은 가이드 본문이 세 곳에 같은 내용으로 들어갔는지 본다.

## 4. eval 하네스와 맞추기

교차 모델 eval 하네스가 가이드를 측정할 수 있도록 가이드에 두 가지를 정한다.

- **`## Done when` 절**: 가이드가 끝났다고 말할 수 있는 조건을 명령과 기대 결과로 쓴다. 예:
  `censor audit . --tier standard`의 종료 코드가 0이다, `pilum status`가 0으로 끝난다, 두 번째 실행의 건수가 같다.
  하네스는 이 절을 과제의 결정적 채점 기준으로 재사용한다. 모델의 답 문장은 채점하지 않는다.
- **`guides.toml`의 `stage`·`packages`**: 하네스 과제에 "기대 가이드"를 달 수 있다. README가 "어느 문장에 어느
  스킬이 골라지는지는 측정하지 않았다"고 적은 빈칸을 하네스가 채운다.

가이드 문장은 측정할 수 있는 형태로 쓴다. "확인한다"가 아니라 "`arsenal query`로 건수를 세서 둘을 비교한다".

## 5. 로컬 LLM을 위한 제약

M3 Pro 36GB의 rapid-mlx에서 돌릴 만한 모델은 컨텍스트가 32k 안팎이고 도구 호출이 덜 정확하다.

- 진입점(AGENTS.md)은 100줄 이하로 둔다. 가이드는 필요할 때 한두 개만 연다.
- 가이드 하나는 250줄 이하(약 4k 토큰). 진입점 + 가이드 두 개 + 작업 출력이 32k에 들어간다.
- 명령은 그대로 복사해 실행할 수 있게 쓴다. 바꿔야 하는 자리는 `<...>`로 표시하고 바로 아래에 무엇을 넣는지 쓴다.
- 결과를 JSON으로 내는 명령(`censor audit`, `pilum status`, `hasta checkpoint show`, `vigil coverage`)은 그 출력을
  읽으라고 쓴다. 표 출력을 해석하게 하지 않는다.

## 6. MCP 서버를 만들 것인가

**지금은 만들지 않는다.** 판단 근거:

| | MCP 서버 | 셸 + 가이드 |
|---|---|---|
| 대상 에이전트 | MCP 클라이언트(Claude Desktop, Cursor, LM Studio, Goose 등) | 셸을 쓰는 모든 에이전트 |
| 유지 비용 | CLI 10개의 인자와 스키마를 한 번 더 관리. CLI가 바뀔 때마다 따라가야 한다 | CLI `--help`와 가이드만 |
| 이점 | 인자 스키마가 있어 작은 모델의 명령 오타가 줄 수 있다. 읽기 전용 도구를 분리하기 쉽다 | 사람이 똑같이 따라 할 수 있다. 에이전트가 쓴 명령이 그대로 기록된다 |

Cursor와 Codex는 셸을 쓰므로 MCP가 더해 주는 것이 거의 없다. 이득을 볼 수 있는 쪽은 도구 호출만 되는 로컬
LLM 클라이언트다. 그래서 eval 하네스에 결정을 맡긴다. 로컬 모델 실행에서 **명령 호출 오류**(없는 옵션, 잘못된
인자, 잘못된 하위 명령)가 실패의 큰 몫(예: 30% 이상)으로 나오면 만든다. 그때도 얇게 만든다.

- Typer 앱에서 도구 정의를 자동 생성한다(손으로 쓰는 스키마 없음).
- 처음 도구는 읽기 전용 6개: `arsenal check`, `arsenal status`, `arsenal query`(READ_ONLY), `censor audit`,
  `pilum plan`, `vigil coverage`. 쓰는 명령(`run`, `apply`, `reset`)은 넣지 않는다.

## 7. 초안 검증 결과 (2026-12-01, 0.8.0 소스 트리, macOS)

새 가이드와 보강 절의 명령을 스크래치 디렉터리에서 실제로 돌렸다.

| 가이드 | 돌린 것 | 결과 |
|---|---|---|
| evaluate | csv-cleanup 레시피에 `censor audit` quick/standard, `--max-age-hours`, `arsenal eval`, `censor report`, `censor compare` | 모두 동작. 갓 만든 레시피는 검증 룰이 없어 종료 코드 1 (가이드에 명시) |
| detect | cloudtrail-detect 레시피에 `vigil test`, `vigil run` 두 번, `vigil coverage --json-only` | 첫 실행 6건, 두 번째 0건. alert 파일은 `data/alerts/*.parquet` (하위 폴더 없음) |
| dispatch | `examples/pilum` + 가짜 API로 `plan`, `run`, `status`, 재 `plan` | 2건 전송, 재 `plan`에서 보낼 것 0건 |
| stream | `examples/hasta` + 가짜 API로 `--once`, `checkpoint show`, `--max-batches 3`, 건수, `reset` 드라이런 | 130행 = 고유 id 130개 |
| operate(aquila) | `scan`, `search`, `show`, `describe`, `tag` | 동작. `search`는 JSON을 내므로 `<ref>`는 `name` 필드 |
| ask(augur) | `augur index` | 동작. `ask`/`eval`은 모델 서버가 필요해 이번엔 돌리지 않음 |
| transform(ballista) | 없음 | 클러스터가 필요. README의 명령 형태만 옮김 |

검증 중 찾은 것:

- **Censor의 agent readiness 차원이 Claude 전용이다.** `agent.claude_md`(fail), `agent.plugin`, `agent.deny_state`,
  `agent.secret_hook`이 `CLAUDE.md`·Claude 플러그인·Claude 권한 설정만 본다. AGENTS.md나 `.cursor/rules`로
  준비된 프로젝트도 감점된다. 이 설계의 목표와 어긋나므로 censor에서 AGENTS.md를 `CLAUDE.md`와 같이 인정하는
  수정이 필요하다(별도 작업). 그때까지 evaluate 가이드는 다른 에이전트를 쓰는 사람에게 이 체크를 해당 없음으로
  설명하게 했다.
- cloudtrail-detect 레시피의 수집 스펙은 `input/*.jsonl`을 전부 읽는다. 실제 로그를 넣을 때 동봉 샘플을 지우지
  않으면 합성 이벤트가 alert에 섞인다. detect 가이드에 반영했다.

## 8. 작업 순서

| 단계 | 내용 | 상태 |
|---|---|---|
| 1 | 이 문서, 새 가이드 4개 초안, ask·transform·operate 보강 초안, 명령 검증(7절) | 완료 (커밋 전) |
| 2 | `## Done when` 절을 기존 7개 가이드에도 추가 | 완료 (커밋 전) |
| 2b | censor agent readiness가 AGENTS.md·`.cursor/rules`를 인정하도록 수정 | 별도 작업 |
| 3 | `guides.toml` + `build_skill.py` 확장(세 표면 생성, 빌드 검사, `--check`를 CI에) + `tests/test_build_skill.py` | 완료 (커밋 전). Cursor에서 `.mdc`가 실제로 붙는지는 아직 확인 안 함 |
| 4 | `plugins/de-arsenal/README.md`에 설치법(Codex·Cursor·로컬 에이전트) 추가 | 완료 (커밋 전) |
| 5 | `arsenal agents install` | eval 하네스 첫 결과 뒤 |
| 6 | MCP 서버 | 6절의 조건을 만족할 때만 |

## 9. 열린 질문

- 새 가이드를 Claude Code 플러그인 스킬로도 바로 노출할지(디렉터리를 `skills/`에 두면 커밋 즉시 노출된다),
  아니면 2단계 검증이 끝날 때까지 `portable` 쪽에만 둘지.
- vigil(`detect`)은 보안 로그라는 특정 영역이다. 일반 사용자 플러그인에 넣을지, 별도 가이드 묶음으로 뺄지.
