# PL-ADR-6 — 민감 컬럼은 스펙의 `allow_sensitive`에 적힌 것만 내보낸다

- 상태: 승인 (2026-12-02)
- 관련: `packages/pilum/`, [설계](../plans/2026-12-02-data-egress-boundary-design.md) G7

## 맥락

`body`가 없는 http 스펙은 레코드 전체(`dict(record)`)를 보낸다. 소스에 이메일·전화번호 같은
컬럼이 섞여 있어도 어떤 컬럼이 외부로 나가는지 점검하는 곳이 없었다.

## 결정

`pilum run`은 `plan` 계산과 `check_safety` 뒤, 첫 요청 전에 `check_sensitive`를 돈다.

1. 나가는 컬럼: `body`와 `text`가 없으면 레코드의 모든 컬럼. 있으면 `url`, `text`,
   `delete.url`, 그리고 `body` 안 어디든(중첩된 dict·list 포함) `{column}`으로 참조한 컬럼.
   `${NAME}`은 환경 변수이고 `body` 안에서는 글자 그대로 남으며, 헤더 값은 레코드로 채우지
   않으므로 어느 것도 컬럼으로 세지 않는다.
2. 원본 앞 1,000행(`SENSITIVE_SAMPLE_ROWS`) 표본으로 각 컬럼의 프로필(타입은 값에서 추정,
   고유값·NULL 아닌 행·최소 출현 수는 같은 표본에서)을 만들어 `arsenal_core.security.classify`로
   분류한다. 작업 디렉터리의 `sensitivity.yaml`을 적용하고, 데이터셋 이름은 스펙의 `name`이다.
   원본이 비어 있어도 키 컬럼은 이름으로 분류한다(mirror 삭제 URL로 나갈 수 있다).
3. `sensitive`인데 `safety.allow_sensitive`에 없으면 `FatalError`로 거부한다. 메시지에는 컬럼
   이름과 고치는 법(`body`로 필요한 컬럼만 고르기, 또는 `allow_sensitive`에 적기)만 쓰고 값은
   넣지 않는다. `allow_sensitive`는 대소문자를 무시하고 컬럼 이름 전체로 맞춘다
   (`sensitivity.yaml` 키, DuckDB 식별자와 같은 규칙).

`--confirm-*` 같은 실행 옵션으로 우회하지 않는다. 허용은 스펙 파일에만 남겨 리뷰와 Censor에서
보이게 한다. `pilum plan`은 거부하지 않고 같은 내용을 stderr에 경고로 보여 준다.

## 결과

`body` 없이 민감 컬럼이 든 소스를 보내던 스펙은 업그레이드 뒤 멈춘다. `body`로 필요한
컬럼만 고르거나 `allow_sensitive`에 적어야 다시 나간다. 보낼 것이 없는 실행도 같은 점검을
받으므로, 데이터가 바뀌는 날에야 처음 멈추는 일은 없다. 표본에 없는 행의 PII 값은 이름 규칙이나
`sensitivity.yaml`로만 잡힌다.
