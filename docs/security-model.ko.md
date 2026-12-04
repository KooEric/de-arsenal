# Security model (보안 모델)

[English](security-model.md)

DE Arsenal이 데이터를 내 컴퓨터 밖으로 내보내는 길은 네 개이고, 넷 모두 `arsenal_core.security`의 결정적
규칙 한 벌을 지난다. 컬럼마다 이름, 타입, 값 표본으로 `sensitive` / `categorical` / `free_text` / `plain`
중 하나로 분류한다. `sensitive` 값은 사용자가 쓴 파일이 허락하지 않는 한 이 길로 나가지 않고, `censor`가
그 근거를 보여 준다. 아래에서 "가린다", "빼낸다"고 적은 것마다 테스트가 있다.

| 경로 | 나가는 것 | 막는 것 |
|---|---|---|
| **LLM 프롬프트** (Augur) | 테이블·컬럼 이름, 타입, `categorical` 컬럼의 표본 값 | 다른 컬럼의 표본은 `catalog.json`에 저장하지도, 보내지도 않는다. 100자가 넘거나, PII·시크릿 패턴에 맞거나, 프롬프트 인젝션처럼 보이는 categorical 표본도 뺀다. 실패한 쿼리를 수정하라고 다시 보낼 때 DuckDB 오류의 따옴표 안 값은 가린다(카탈로그와 SQL의 식별자는 남긴다). 시크릿과 PII도 가린다. `augur index --no-samples`는 표본을 하나도 저장하지 않는다 |
| **에이전트 미리보기** (`arsenal peek`) | 컬럼 타입, 분류, NULL 비율, `plain` 컬럼의 min/max, 표본 행 몇 개 | sensitive 칸은 `***`. 자유 텍스트는 40자에서 자르고 PII·시크릿을 가리며, 프롬프트 인젝션처럼 보이면 `[의심 텍스트 생략: N자]`만 보인다. 제어·bidi 문자는 공백이 된다. 에이전트 가이드는 행을 `arsenal peek`으로만 미리 본다. `--show-sensitive`는 터미널 앞의 사람만 쓴다 |
| **에러·로그** | 에러 문구 | Hasta, Pilum, Pugio Redshift sink, Censor의 Postgres 대상은 자기가 가진 자격증명(`${ENV}` 값, URL·DSN 비밀번호)을 공용 `redact` 하나로 가린다. `arsenal peek`, `augur index`, Augur 수정 프롬프트와 trace의 DuckDB 오류는 첫 줄만 남기고 따옴표 안 값, PII, 시크릿 패턴을 가린다. Pilum 소스 오류는 첫 줄만 남기고 PII와 시크릿 패턴을 가린다. `pilum plan`은 숫자가 아닌 표본 키를 `peek`의 칸처럼 보여 준다(민감한 키는 `***`) |
| **Pilum 끝점** | 스펙에 `body`·`text`가 없으면 레코드 전체, 있으면 템플릿이 쓰는 `{column}` 전부 | `safety.allow_sensitive`에 없는 `sensitive` 컬럼을 보내려는 실행은 첫 요청 전에 멈춘다. 메시지에는 컬럼 이름만 있고 값은 없다. 건너뛰는 옵션은 없고, `pilum plan`은 같은 내용을 경고로 보여 준다([PL-ADR-6](adr/PL-ADR-6-sensitive-columns.md)) |

**분류 방법.** 먼저 맞는 것이 이긴다: `sensitivity.yaml`에 적은 값, 민감한 이름(`email`, `phone`,
`card`, `account`, `password`, `token`, `address`, `birth`, `user_name`, `이메일`, `주소` 등), 이메일·한국
휴대폰 번호·주민등록번호·Luhn 검증 카드번호·시크릿 패턴(API 키, 토큰, 개인키)에 맞는 표본 값(문자열 컬럼만
보므로 19자리 id는 카드번호가 아니다), 그다음
문자열이면 `categorical`(고유값 50개 이하이고 값이 반복됨) 또는 `free_text`. 숫자·날짜·불리언은 `plain`이다.
Aquila에서 `pii=true` 태그가 붙은 데이터셋은 Augur가 자유 텍스트 컬럼도 `sensitive`로 본다. Augur는
`augur index` 때 분류한다. `sensitivity.yaml`이 바뀐 뒤에는 다시 색인할 때까지 `augur ask`가 경고한다.

**한계.**

- 분류는 표본으로 한다. Augur, `arsenal peek`, Censor는 첫 10,000행에서 자주 나온 값을, Pilum은 최대
  1,000건(이번에 보낼 레코드부터)을 본다. 평범한 이름의 컬럼에 드물게 섞인 PII 값은 놓칠 수 있다. 그런
  컬럼은 `free_text`가 되어 값이 LLM 프롬프트로는 가지 않고 `peek`도 보이는 부분의 알려진 패턴을 가리지만,
  Pilum은 보낸다. 이런 컬럼은 `sensitivity.yaml`에 적는다.
- 계좌번호는 컬럼 이름으로만 알아본다. 값 패턴은 없다.
- 프롬프트 인젝션 탐지는 영어·한국어 문구 목록이다. 말을 바꾼 지시는 통과한다. 미리보기와 표본에서
  숨길 뿐, 텍스트를 안전하게 만들지는 않는다.
- 규칙이 확신하지 못하면 LLM 프롬프트에는 값을 보내지 않는다. `categorical` 표본만 나간다.

**덮지 않는 것.**

- 사용자가 직접 요청한 출력: `arsenal query`, `gladius query`, `augur ask` 결과, DuckDB CLI, 에이전트가
  데이터 파일을 직접 읽는 경우. 가리는 것은 `arsenal peek`뿐이다. Augur에 하는 질문과 Augur가 쓴 SQL은
  그대로 모델 제공자에게 간다.
- 다른 명령의 에러 문구. `arsenal run`, Gladius 변환, Pugio 소스, Pilum 끝점 오류(위의 자격증명 말고)는
  변환에 실패한 값이나 레코드를 되돌려 주는 응답 본문처럼 데이터 값을 인용할 수 있다.
- 저장 시 암호화, 접근 제어, 사용자·권한 관리.
- 네트워크 수준 차단(방화벽, 프록시). 경계는 DE Arsenal 코드 안의 경로에만 적용되고, 다른 프로그램,
  사용자 UDF, 여기서 실행하는 dbt·dlt 프로젝트는 밖이다.
- LLM으로 하는 분류. 규칙은 결정적이고, 규칙이 놓친 컬럼은 놓친다.
- 전송 기록. 어떤 값이 모델이나 끝점에 갔는지 남기는 곳은 없다.

**`censor`로 확인하기.**

```bash
censor audit . --tier standard --dispatch dispatch/alerts.yaml   # --dispatch는 여러 번 줄 수 있다
```

security 항목에 컬럼 이름과 건수만으로 이렇게 나온다: 민감한 이름의 컬럼을 `plain`·`categorical`로 적은
`sensitivity.yaml` 항목(경고, 모든 단계), Pilum 스펙마다 `safety.allow_sensitive`로 허용한 컬럼(정보. `--dispatch`는 Censor와 같은 환경에
`de-pilum`이 있어야 한다. 예: `uv tool install "de-arsenal[dispatch]" --with de-censor`),
데이터 대상마다의 민감 컬럼(정보, `standard`), 프롬프트 인젝션처럼 보이는 텍스트 값(민감 컬럼 포함 모든 텍스트 컬럼, 프로젝트에서는 경고,
`standard`). 자세한 내용은 [packages/censor/README.md](../packages/censor/README.md#what-can-leave-egress).

**`sensitivity.yaml`** 은 명령을 실행하는 디렉터리에 둔다(Censor는 점검하는 디렉터리):

```yaml
columns:
  "*.memo": sensitive             # 모든 데이터셋: 전화번호가 섞이는 자유 텍스트
  "*.order_status": categorical   # 값이 Augur 프롬프트에 가도 된다
  "*.coupon_code": free_text      # 값을 LLM에 보내지 않는다
  orders.email: sensitive         # 한 데이터셋만
  "orders_*.note": plain          # 데이터셋 이름에 fnmatch 패턴
```

키는 `<데이터셋>.<컬럼>`이고 대소문자를 가리지 않는다. `*`로 시작하는 키는 따옴표로 감싼다. 데이터셋
이름은 도구마다 다르게 정해지므로(Augur: `sources.yaml`의 테이블 이름이나 Aquila 데이터셋, `arsenal peek`:
`--dataset`, 없으면 glob 앞의 마지막 고정 디렉터리, 파일 하나면 파일 이름(확장자 제외),
`<file>.duckdb:<table>`이면 테이블 이름, Pilum: 스펙의 `name`, Censor: 스펙 파일이나 데이터 대상)
어디서나 맞는 것은 `*.<컬럼>` 키다. 더 구체적인 키가 이긴다. 모르는 분류 이름이나 잘못된 파일은 파일
이름과 함께 명령을 멈춘다. 0.8에서 올리는 법: [docs/upgrade-0.9.md](upgrade-0.9.md).
설계: [docs/plans/2026-12-02-data-egress-boundary-design.md](plans/2026-12-02-data-egress-boundary-design.md).
