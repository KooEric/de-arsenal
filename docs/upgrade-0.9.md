# 0.8 → 0.9 업그레이드 가이드

0.9.0은 데이터 유출 경계(data egress boundary)를 넣는 minor 릴리스다. LLM 프롬프트, 에이전트 미리보기,
에러·로그, Pilum 끝점으로 나가는 데이터가 모두 `arsenal_core.security`의 같은 규칙을 지난다. 무엇을 막고
무엇을 막지 않는지는 README의 [Security model](../README.md#security-model) 절에 있다.

**minor인 이유**: Pilum이 0.8에서 보내던 스펙을 거부할 수 있다(아래 2번). 그 밖의 명령, 옵션, YAML
필드는 추가만 있다. **상태 DB는 바뀌지 않는다.** StateStore는 v3, `aquila.db`는 v4, Pilum 원장도 그대로이고
마이그레이션도 백업도 일어나지 않는다.

## 1. 한꺼번에 설치한다

교차 패키지 핀이 `>=0.9,<0.10`으로 이동했다. 일부만 올리면 resolver가 거부한다.

```bash
uv tool install --force de-arsenal
uv tool install --force "de-arsenal[streaming,distributed,catalog,dispatch]"
uv tool install --force de-arsenal --with de-censor   # Censor를 쓰고 있었다면
uv tool install --force de-vigil                      # Vigil을 쓰고 있었다면
```

## 2. Pilum: 민감 컬럼이 든 스펙은 멈춘다

`pilum run`은 첫 요청 전에 나가는 컬럼을 분류하고, `sensitive`인데 스펙의 `safety.allow_sensitive`에
없는 컬럼이 있으면 거부한다(종료 코드 1, 아무것도 보내지 않음). 결정 기록은
[PL-ADR-6](adr/PL-ADR-6-sensitive-columns.md).

- 나가는 컬럼: `body`와 `text`가 없으면 레코드 전체. 있으면 `url`, `text`, `delete.url`, `body`(중첩 포함)에서
  `{column}`으로 쓴 컬럼. `${NAME}`과 헤더는 세지 않는다.
- 분류: 컬럼 이름, 보낼 레코드부터 최대 1,000건의 값(이메일, 휴대폰, 주민등록번호, 카드번호, 시크릿 패턴),
  작업 디렉터리의 `sensitivity.yaml`(데이터셋 이름은 스펙의 `name`). 숫자·날짜·불리언 컬럼은 값을 보지 않고
  이름으로만 판단한다(19자리 id가 카드번호로 걸리지 않게).
- `pilum plan`의 `sample_keys`에서 숫자가 아닌 키 값은 미리보기 규칙을 따른다. 민감한 키 컬럼(예: `key: [email]`)은
  `***`로 보인다.
- 보낼 것이 없는 실행도 점검한다. 업그레이드 뒤 첫 실행에서 멈추지, 데이터가 바뀌는 날 멈추지 않는다.
- 건너뛰는 실행 옵션은 없다. `--confirm-*`로 풀리지 않는다.

**올리기 전에 확인한다.** 0.9를 설치한 뒤 스펙마다 `pilum plan`을 돌린다. 거부될 컬럼이 있으면 stderr에
경고가 나오고 종료 코드는 0이다.

```bash
pilum plan dispatch/alerts.yaml
```

**고치는 법** (하나를 고른다):

1. `body`로 필요한 컬럼만 보낸다. 끝점이 이메일을 필요로 하지 않으면 이것이 맞다.

   ```yaml
   destination:
     type: http
     url: https://api.example.com/v1/alerts
     body: { id: "{customer_id}", score: "{risk_score}" }
   ```

2. 끝점이 그 컬럼을 받아야 한다면 스펙에 적는다. 리뷰와 `censor audit --dispatch`에서 보인다.

   ```yaml
   safety:
     allow_sensitive: [email]   # 컬럼 이름 전체, 대소문자 무시
   ```

3. 분류가 틀렸다면(예: 개인 정보가 없는 내부 참조 번호인데 이름 때문에 걸린 `account_ref`) 작업 디렉터리의
   `sensitivity.yaml`로 바로잡는다. 민감한 이름의 컬럼을 `plain`·`categorical`로 낮추면 Censor가 경고한다.

   ```yaml
   columns:
     "alerts.account_ref": plain
   ```

## 3. Augur: 다시 색인한다

`augur index`가 색인할 때 컬럼을 분류해서, `categorical`이면서 `sensitive`가 아닌 컬럼의 표본만
`catalog.json`에 저장하고 프롬프트에 붙인다. 0.8에서 만든 카탈로그도 읽히지만 표본이 걸러지지 않은
상태이므로 `augur ask`가 매번 경고한다.

```bash
augur index sources.yaml          # 또는 augur index --aquila aquila.db
augur index sources.yaml --no-samples   # 표본을 하나도 저장하지 않으려면
```

- `sensitivity.yaml`을 고친 뒤에도 다시 색인한다. 색인 때와 다르면 `augur ask`가 경고한다.
- Aquila에서 `pii=true` 태그가 붙은 데이터셋은 자유 텍스트 컬럼도 `sensitive`로 본다.
- 정확도: 상품 이름처럼 `free_text`로 분류된 컬럼의 값은 이제 프롬프트에 없다. 값이 행마다 다른 작은
  차원 테이블의 이름 컬럼(7행에 7개 상품명)이 이렇게 분류된다. 그런 값으로 거르는 질문은 SQL이 틀릴 수 있다.
  검색도 질문 단어를 표본과 맞춰 테이블을 고르므로 테이블을 놓칠 수 있다. 이름 리터럴 eval 8건
  (claude-sonnet-5-5, 3회 평균)에서 정답이 v0.8.2 4.3건 → 0.9.0 기본값 1.7건이었다. 고객 이름은 형식
  (`cust_001`)을 몰라 모델이 `UNANSWERABLE`로 답한다. 개인정보가 아닌 라벨 컬럼은 `sensitivity.yaml`에서
  `categorical`로 올린다. 0.9.0에서 `products.product_name: categorical`을 넣으면 2.7건으로, 회복되지만 0.8에는
  못 미친다. 기존 34건은 30.7(v0.8.2) → 30.3(0.9.0) → 30.0(override)건이다. 쓰는 질문 세트가 있으면
  업그레이드 전후로 `augur eval`을 돌려 비교한다.
  - 처음 이 가이드에 적었던 수치(0.8 2.0건, 0.9 1.3건, 34건 30 → 31건)는 `v0.8.2` 태그로 다시 잰 결과와
    맞지 않아 고쳤다. 측정 기록: [docs/plans/2026-12-03-augur-eval-rerun.md](plans/2026-12-03-augur-eval-rerun.md).
  - 다음 패치(CHANGELOG의 Unreleased)에서 작은 조회 테이블의 라벨 컬럼(50행 이하, 이름이 `name`·`title`·`category`
    등으로 끝나고 값이 짧은 컬럼)은 기본으로 `categorical`이 되고, 여러 단어 표본값도 검색에 맞으며, 표본 상한이
    5 → 20개다. 같은 eval에서 `sensitivity.yaml` 없이 5.7건, 기존 34건 30.3건이다. 고객 이름 3건은 여전히 틀린다.

  ```yaml
  # sensitivity.yaml
  columns:
    products.product_name: categorical
  ```
- 수정 프롬프트로 다시 보내는 DuckDB 오류의 따옴표 안 값, PII, 시크릿은 가려진다. `trace.error`도 같다.

## 4. 에이전트 가이드: `arsenal peek`

새 명령 `arsenal peek SOURCE [--rows N] [--dataset NAME]`이 스키마, 분류, NULL 비율, `plain` 컬럼의
min/max, 표본 행을 보여 준다. 민감 값은 `***`, 인젝션 의심 텍스트는 `[의심 텍스트 생략: N자]`다.
SOURCE는 경로·glob 또는 `<file>.duckdb:<table>`이다.

```bash
arsenal peek './data/clean/*.parquet' --rows 10
arsenal peek '.arsenal/dataset.duckdb:published'
```

`ask`, `start`, `transform`, `detect`, `trust` 가이드는 원본 행을 `SELECT * LIMIT` 대신 `arsenal peek`으로
본다. 가이드가 0.9.0을 요구하므로 플러그인이나 `AGENTS.md`를 새로 받았다면 CLI도 0.9.0으로 올린다.
`arsenal query`의 결과는 가리지 않는다.

## 5. Censor: 새 security 항목

| 항목 | 단계 | 상태 |
|---|---|---|
| `sensitivity.yaml`이 민감한 이름의 컬럼을 `plain`·`categorical`로 낮춤 | 모든 단계 | 경고 |
| `--dispatch <spec>`(여러 번 가능)으로 준 Pilum 스펙의 `allow_sensitive` | 모든 단계 | 정보 |
| 데이터 대상의 민감 컬럼 | `standard` | 정보 |
| 텍스트 컬럼(민감 컬럼 포함)의 프롬프트 인젝션 의심 | `standard` | 프로젝트는 경고, 단독 데이터셋은 정보 |

정보 항목은 점수에 들어가지 않는다. 그래서 `sensitivity.yaml`이 없고 인젝션 의심 텍스트도 없는
프로젝트의 등급은 0.8과 같다. `sensitivity.yaml`이 있으면 override 항목이 security 점수에 들어가고(낮춘
것이 없으면 통과), 인젝션 의심 텍스트는 찾았을 때만 경고로 들어간다.

`--dispatch`를 쓰려면 Censor와 같은 환경에 `de-pilum`이 있어야 한다
(`uv tool install "de-arsenal[dispatch]" --with de-censor`). `--dispatch`로 준 경로가 없으면 오류(종료
코드 2)다. 근거에는 컬럼 이름과 건수만 남고 값은 없다.

## 6. 선택 — Vigil에서 clawscan 이벤트 읽기

```bash
vigil unpack --format clawscan events.jsonl --out data/events/clawscan.parquet
```

clawscan GuardEvent JSONL을 기존 `events` 컬럼으로 옮긴다. 시작용 룰 3개(에이전트의 시크릿 읽기,
`curl|wget ... | sh`, 거부 뒤 같은 세션의 재시도)가 함께 들어 있다. 쓰지 않으면 아무것도 달라지지 않는다.

## 7. 롤백

패키지를 0.8.2로 다시 설치한다. 상태 DB는 그대로다. 단, 0.8의 Pilum은 스펙의 모르는 필드를 거부하므로
`safety.allow_sensitive`를 적었다면 지워야 한다. `sensitivity.yaml`은 0.8이 읽지 않으니 남겨 둬도 된다.
0.9로 만든 `catalog.json`은 0.8 Augur도 읽는다(표본이 적을 뿐이다).
