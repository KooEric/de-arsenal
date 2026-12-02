# 도구별 선택 가이드

DE Arsenal은 하나의 거대한 프레임워크가 아니라, Arrow/Parquet와 명시적인 상태
규약으로 연결되는 독립 도구 모음이다. 처음에는 `arsenal`로 시작하고, 요구가
뚜렷해질 때 필요한 도구만 직접 사용하면 된다.

| 도구 | 언제 쓰나 | 빠른 시작 | 핵심 장점 |
|---|---|---|---|
| [Arsenal](../packages/arsenal/README.md) | 수집부터 변환·쿼리까지 한 프로젝트로 실행할 때 | `arsenal init csv-cleanup` → `arsenal run` | 가장 짧은 진입 경로. 개별 도구를 묶되 로직을 중복하지 않는다. |
| [Pugio](../packages/pugio/README.md) | API·파일·DB에서 데이터를 수집·적재할 때 | `pugio run collect.yaml` | 중단 후 재개, 멱등 적재, 인증 갱신과 DLQ가 기본값이다. |
| [Gladius](../packages/gladius/README.md) | Parquet를 선언형으로 변환하거나 즉석 SQL을 실행할 때 | `gladius run transform.yaml` | YAML을 투명한 SQL로 컴파일하므로 성능과 디버깅 가능성을 함께 얻는다. |
| [Onager](../packages/onager/README.md) | 로컬 Parquet의 small-file 문제를 정리하거나 격리 백필할 때 | `onager compact ./data --dry-run` | 실제 교체 전 계획을 보며, 실패하면 기존 데이터셋을 복구한다. |
| [Scutum](../packages/scutum/README.md) | Arrow 스키마 계약이나 프로세스 간 파일 잠금이 필요할 때 | Python에서 `DataContract` 사용 | 벡터화 계약 검증과 bounded retry/backoff lock을 제공한다. |
| [Scorpio](../packages/scorpio/README.md) | 마지막 성공 시각을 기준으로 stale 상태를 판단할 때 | Python에서 `assess_freshness` 호출 | 외부 관측 플랫폼 없이 결정적인 freshness 판정을 만든다. |
| [Spatha](../packages/spatha/README.md) | 의존성·우선순위·실행 window를 반영한 작업 실행이 필요할 때 | Python에서 `Workflow.run_ready` 호출 | 안정된 DAG 순서와 signal-aware 실행, 선택적 cross-process lock을 제공한다. |
| [Augur](../packages/augur/README.md) | Parquet 레이크에 자연어로 묻고, 생성 SQL의 실패 모드를 재고 싶을 때 | `augur index` → `augur ask "..."` → `augur eval` | 스키마 RAG + SELECT-only 가드 + 실패 모드 자동 분류. 결과는 Parquet이라 `gladius query`로 집계한다. |
| [Aquila](../packages/aquila/README.md) | 어떤 데이터셋이 어디 있고 무엇이 무엇을 읽는지 찾을 때 | `aquila scan` → `aquila search` | 파일 하나, 다른 도구가 의존하지 않음 |
| [Pilum](../packages/pilum/README.md) | 변환 결과의 변경분을 HTTP 끝점·Slack으로 보낼 때 (experimental) | `pilum plan` → `pilum run` | 바뀐 레코드만, 2xx 뒤에만 기록 |
| [Censor](../packages/censor/README.md) | 프로젝트를 넘기기 전에 믿을 만한지 점검할 때 (experimental) | `censor audit .` 또는 `arsenal eval .` | 실행 없이 파일만 읽고 등급·근거·고칠 방법을 낸다 |
| [Vigil](../packages/vigil/README.md) | 보안 로그에 탐지 룰을 실행하고 룰이 없는 곳을 볼 때 (experimental) | `arsenal init cloudtrail-detect` → `vigil test` → `vigil run` | 룰을 파일로 관리하고, 테스트 없는 룰은 통과하지 못한다 |
| [arsenal-core](../packages/arsenal-core/README.md) | 자체 도구를 만들거나 상태·재시도 규약을 재사용할 때 | Python에서 `StateStore` 사용 | 결정적 unit ID와 SQLite 상태 저장소로 재개·멱등 기반을 제공한다. |

## 1. Arsenal — 대부분의 사용자에게 시작점

`de-arsenal`을 설치하면 수집(Pugio), 변환(Gladius), 쿼리를 하나의 프로젝트
매니페스트로 실행할 수 있다.

```bash
uv tool install de-arsenal
arsenal init csv-cleanup
cd csv-cleanup
arsenal run
arsenal query "SELECT * FROM './data/clean/*.parquet' LIMIT 10"
```

개별 단계를 이해하지 않아도 레시피로 시작할 수 있고, 필요해지면 같은 YAML을
`pugio`와 `gladius`로 직접 실행할 수 있다.

## 2. Pugio — 신뢰성 있는 수집과 적재

REST API, CSV/JSONL/Excel, SQLite/Postgres/MySQL을 읽어 Parquet, DuckDB, Postgres로
적재한다.

```bash
pugio run collect.yaml
pugio status collect.yaml
pugio dlq list collect.yaml
```

특히 API 페이지 수집처럼 중간 실패가 흔한 작업에 적합하다. 완료한 unit을 상태
DB에 기록하므로 같은 명령을 다시 실행해도 중복 적재보다 재개가 우선된다.

## 3. Gladius (`de-gladius`) — 선언형 변환과 즉석 쿼리

배포명은 `de-gladius`지만 import와 명령은 `gladius`다.

```bash
pip install de-gladius
gladius compile transform.yaml
gladius run transform.yaml
gladius query "SELECT count(*) FROM './data/clean/*.parquet'"
```

`filter`, `rename`, `cast`, `dedup`, `derive` 같은 단계가 DuckDB SQL로 컴파일된다.
생성 SQL을 먼저 출력할 수 있어, 선언형 인터페이스를 쓰면서도 실행 계획을 숨기지
않는 것이 강점이다.

## 4. Onager — 안전한 Parquet 정리와 백필

작은 Parquet 파일이 쌓여 쿼리 성능이 떨어질 때 먼저 계획을 확인하고 압축한다.

```bash
onager compact ./data/events --dry-run
onager compact ./data/events --target-bytes 134217728
```

Onager의 PyPI 배포명은 `de-onager`이며 import와 CLI는 `onager`다. Scutum의
배포명은 `de-scutum`이며 import는 `scutum`이다.

Onager는 후보 파일만 선택하고, 새 디렉터리를 만든 뒤 성공했을 때만 기존
데이터셋과 교체한다. 백필도 별도 workspace에서 준비한 뒤 명시적으로 promote한다.

## 5. Scutum — 데이터 계약과 동시성 보호

Arrow 배치가 예상한 필드·타입·nullability를 만족하는지 확인한다.

```python
import pyarrow as pa
from scutum import DataContract

contract = DataContract(
    name="orders",
    columns=[
        {"name": "order_id", "type": "int64", "nullable": False},
        {"name": "amount", "type": "double", "nullable": False},
    ],
)
report = contract.check(pa.record_batch([[1], [12.5]], names=["order_id", "amount"]))
assert report.ok
```

계약 위반을 명시적인 보고서로 돌려주며, `FileLock`은 여러 실행기가 같은 파일을
동시에 바꾸지 않도록 제한된 재시도와 backoff를 제공한다.

## 6. Scorpio — freshness 판정

상태 DB나 외부 저장소에서 읽은 마지막 성공 시각으로 즉시 fresh/stale/unknown을
판정한다.

PyPI 배포명은 `de-scorpio`이며 import 경로는 `scorpio`다.

```bash
pip install de-scorpio
```

```python
from scorpio import assess_freshness

result = assess_freshness("2026-08-11T01:00:00+00:00", max_age_seconds=3600)
if result.alert:
    print(result.message)
```

판정에 필요한 입력이 작고 결정적이어서, 기존 알림 시스템에 쉽게 연결할 수 있다.

## 7. Spatha — 신호와 의존성을 아는 workflow

외부 scheduler가 신호와 완료 frontier를 관리하는 구조에서, 현재 실행 가능한 작업만
안정적인 우선순위 순서로 골라 실행한다.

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

작업 그래프의 누락 의존성과 순환을 미리 검증하며, 선택적으로 파일 잠금을 써서
여러 프로세스가 같은 작업을 중복 실행하는 일을 막는다.

## 8. Aquila (`de-aquila`) — 데이터셋 카탈로그

레포의 파이프라인·변환·스트림 YAML과 상태 DB(읽기 전용)를 스캔해, 어떤 데이터셋이
어디 있고 스키마가 언제 바뀌었고 무엇이 무엇을 읽는지를 `.arsenal/aquila.db` 하나에
모은다. 다른 도구는 Aquila에 의존하지 않는다(pull 모델).

```bash
pip install de-aquila                # 또는 de-arsenal[catalog]
aquila scan
aquila lineage orders_daily --direction up --format mermaid
aquila history orders
aquila tag orders pii=true && aquila search pii
```

같은 위치는 어느 도구가 부르든 같은 데이터셋이다(`out/`와 `out/*.parquet`는 하나).
계약은 최신 스키마와 대조해 `aquila show`가 어긋남을 보고하고, deprecated
데이터셋을 읽는 하류는 scan·show마다 경고된다. 상세: [packages/aquila/README.md](../packages/aquila/README.md).

## 9. Pilum (`de-pilum`) — 바뀐 레코드를 밖으로 보내기 (experimental)

Parquet 데이터셋이나 DuckDB 쿼리 결과를 HTTP 끝점·Slack webhook으로 보낸다. 실행마다 소스를
로컬 원장과 비교해 새 키, 내용이 바뀐 키, (`mirror` 모드에서) 사라진 키만 보낸다.

```bash
pip install de-pilum                 # 또는 de-arsenal[dispatch]
pilum plan dispatch.yaml             # 건수와 키 샘플. 보내지 않는다
pilum run dispatch.yaml
pilum status dispatch.yaml           # 원장 크기, 마지막 실행, DLQ
```

전달은 at-least-once다. 끝점이 `Idempotency-Key`로 중복을 걸러 줄 때만 정확히 한 번이 된다.
원장이 유일한 기억이므로 끝점을 밖에서 고치면 Pilum은 모른다. 실행 가능한 예제는
[examples/pilum](../examples/pilum), 상세는 [packages/pilum/README.md](../packages/pilum/README.md).

## 10. Censor (`de-censor`) — 프로젝트·데이터셋 감사 (experimental)

파이프라인을 실행하지 않고 프로젝트 파일을 읽어서(Standard 단계는 실행 상태와 데이터도 읽어서) 등급(A+~F)을 매긴다. 실패한 항목마다 근거(파일과 줄)와
고칠 방법을 한 줄로 낸다. 비밀값은 종류와 줄 번호만 보여 주고 값은 출력하지 않는다.

```bash
pip install de-censor                # de-arsenal도 함께 설치된다
censor audit .                       # stdout: JSON 리포트, stderr: 등급 한 줄
censor audit . --tier standard       # 실행 상태와 데이터까지 읽는다
censor audit --files 'data/*.parquet' --key id   # 프로젝트 없이 데이터셋만
arsenal eval .                       # 같은 명령
censor report                        # 저장된 실행의 등급 추이
censor compare <run_a> <run_b>       # 상태가 바뀐 체크만
```

| 차원 | 보는 것 |
|---|---|
| 정확성 | 매니페스트와 모든 스펙이 로드·컴파일되는가 (`arsenal check`와 같은 규칙) |
| 품질 가드 | `validate`, `on_violation`, 키 규칙, `schema_drift`, `contract` |
| 보안 | 스펙 파일의 평문 비밀값 (토큰, URL의 비밀번호, 헤더, PEM 키) |
| 운영성 | README, 스케줄, lineage |
| 에이전트 준비도 | CLAUDE.md, de-arsenal 플러그인, `.arsenal/` 삭제 차단, 비밀값 검사 훅 |
| 신뢰성 (Standard) | 실패·격리된 unit, 검증이 걸러 낸 행의 비율, 실패 후에도 출력이 남아 있는가 |
| 신선도 (Standard) | 마지막 성공 시각, `arsenal dataset` 게시 상태, 허용 나이(`--max-age-hours`) 설정 여부 |
| 데이터 상태 (Standard) | 행 수, 키 유일성과 NULL, 컬럼별 NULL 비율, 시간 컬럼의 기간 |

평문 비밀값이 있거나 스펙이 로드되지 않으면 다른 점수와 상관없이 등급이 C를 넘지 못한다. 종료 코드는
0(실패한 체크 없음), 1(하나 이상 실패), 2(Censor가 실행되지 못함)라서 CI 게이트로 쓸 수 있다. 실행 결과는
`.arsenal/censor/`에 JSON, Parquet, Markdown으로 남는다.

Standard 단계는 읽기만 한다. 실행 상태는 `.arsenal/censor/tmp/`에 복사해서 읽고, DuckDB 파일과 Postgres는
읽기 전용으로 붙인다. 파이프라인을 다시 실행하지 않는다. 데이터셋만 줄 때는 `--files`, `--duckdb`와
`--table`, 또는 `--table`과 `--postgres-dsn-env`(DSN은 환경변수 이름으로만 받는다)를 쓴다. 파일 2,000개,
5 GB, 추정 5천만 행을 넘는 데이터는 건너뛰고 `--sample 1%`, `--since <날짜>`, `--full` 중 고르라고 안내한다.
리포트 형식은 0.x에서 필드가 추가될 수 있다.
상세는 [packages/censor/README.md](../packages/censor/README.md).

## 11. Vigil (`de-vigil`) — 탐지 룰 실행·커버리지 (experimental)

정규화된 보안 로그(`events` 테이블, 컬럼 13개)에 탐지 룰을 실행한다. 룰은 YAML 파일 하나이고, 메타데이터와
`events`를 읽는 SELECT 한 개, 걸려야 하는 케이스와 걸리면 안 되는 케이스를 담는다. 케이스가 없는 룰은
`vigil test`를 통과하지 못한다. 로그 소스는 CloudTrail 관리 이벤트 하나다.

```bash
pip install de-vigil                                  # de-arsenal은 필요 없다
arsenal init cloudtrail-detect && arsenal run         # 합성 샘플 → data/events
vigil test                                            # 룰마다 픽스처로 검증
vigil run --events data/events --out data/alerts      # 새 alert만 Parquet에 추가
vigil run --events data/events --out data/alerts --fail-on high   # high 이상이 새로 생기면 종료 코드 1
vigil coverage --events data/events                   # 룰이 없는 ATT&CK 기법, 컬럼 NULL 비율
vigil unpack ./cloudtrail-logs --out input/ct.jsonl  # CloudTrail 원본(*.json, *.json.gz)을 JSONL로
vigil unpack events.jsonl --format clawscan --out data/events/clawscan.parquet  # clawscan GuardEvent → events Parquet
```

`--format`의 기본값은 `cloudtrail`이다. `--format clawscan`은 clawscan의 `events.jsonl`을 `events` 컬럼에 맞춘
Parquet으로 바로 쓴다(`--out`이 `.parquet`로 끝나지 않으면 `vigil run`이 읽지 않는다는 경고를 낸다). 시작용 룰
3개는 패키지 안 `vigil/reference/clawscan-rules/`(소스 트리에서는
`packages/vigil/src/vigil/reference/clawscan-rules/`)에 있다. 컬럼 대응은
[vigil-ocsf-mapping.md](reference/vigil-ocsf-mapping.md)에 있다.

alert는 (룰, 이벤트) 쌍마다 한 번만 기록한다. 같은 이벤트에 다시 실행하면 0건이다. 룰의 케이스는 이벤트를
하나씩 넣은 빈 `events`에서 따로 실행하고, `vigil run`과 같은 방식으로 "탐지된 이벤트"를 센다.
룰 SQL은 `events`만 읽을 수 있고, 파일이나 네트워크는 막혀 있다. `.yaml`과 `.yml` 룰 파일을 모두 읽는다.

종료 코드는 0(정상), 1(룰 테스트 실패, 실행 중 룰 오류, 또는 `--fail-on` 이상의 새 alert), 2(룰 파일 오류,
이벤트 파일 없음, 컬럼이나 자료형 불일치, `--out`을 읽거나 쓸 수 없음)다. stdout에는 JSON 하나, 사람이 읽는
내용은 stderr에 나온다.

한계: 배치만 하고, `events`를 메모리에 올려 읽는다. 같은 `--out`에 `vigil run`을 동시에 두 개 돌리면 alert가
중복될 수 있다. 룰 SQL에는 메모리 한도와 시간 제한이 없다. 커버리지의 기준 기법 목록은 직접 고른 20개다.
상세는 [packages/vigil/README.md](../packages/vigil/README.md).

## 12. arsenal-core — 확장 도구를 위한 신뢰성 기반

일반 사용자는 직접 설치할 필요가 없지만, DE Arsenal에 새 source/sink/도구를
붙일 때 공통 상태 모델과 재시도 규약을 재사용할 수 있다.

```python
from pathlib import Path

from arsenal_core.state import StateStore, UnitSpec

unit = UnitSpec.create(pipeline="orders", source="api", unit_key="page=1", payload={})
store = StateStore(Path("./.arsenal/state.db"))
store.register(unit)
# fetch → write 뒤에만 완료 처리
store.mark_done(unit.unit_id, row_count=100, byte_count=8192)
store.close()
```

같은 입력에서 같은 unit ID를 만들고, 성공한 sink write 이후에만 완료 처리하는
순서를 통해 재실행 안정성을 구현한다.
