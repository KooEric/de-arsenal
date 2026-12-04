# 0.9 → 1.0 업그레이드 가이드

1.0.0은 첫 안정 버전이다. 이제부터 명령, 옵션, 스펙 필드, 종료 코드, 저장 형식, 상태 파일은 major 버전에서만
호환되지 않게 바뀐다. experimental로 표시된 패키지(Pilum, Vigil, Libra)는 그 약속 밖에 있다.

**상태 DB는 바뀌지 않는다.** StateStore, `aquila.db`, Pilum 원장, `.arsenal/dataset.duckdb` 모두 그대로이고
마이그레이션도 백업도 일어나지 않는다.

## 1. 한꺼번에 설치한다

교차 패키지 핀이 `>=1.0,<1.1`로 이동했다. 일부만 올리면 resolver가 거부한다.

```bash
uv tool install --force de-arsenal
uv tool install --force "de-arsenal[streaming,distributed,catalog,dispatch]"
uv tool install --force de-arsenal --with de-censor   # Censor를 쓰고 있었다면
uv tool install --force de-vigil                      # Vigil을 쓰고 있었다면
uv tool install de-libra                              # 새 도구 (Databricks: 'de-libra[databricks]')
```

## 2. 종료 코드: "정확히 1"을 보던 스크립트만 고친다

모든 도구가 0(정상), 1(검사가 문제를 찾음), 2(명령을 실행할 수 없음)를 쓴다. `arsenal`, `pugio`,
`gladius`, `hasta`, `onager`, `pilum`, `aquila`, `ballista`, `augur`는 0.9에서 모든 실패에 1을 냈고, 이제
잘못된 스펙, 없는 파일, 닿지 않는 원천, 잘못된 옵션, 실패한 실행에 2를 낸다. 1이 남는 경우는
[exit-codes.md](exit-codes.md)에 있다.

- 0이 아니면 실패로 보는 스케줄러(cron, Airflow, GitHub Actions 등)는 고칠 것이 없다.
- `[ $? -eq 1 ]`처럼 정확히 1을 실패로 보던 스크립트는 `-ne 0`으로 바꾼다.

## 3. 그 밖에 눈에 띄는 변화

- 스펙의 `${VAR}`는 YAML을 파싱한 뒤 치환된다. 값이 글자 그대로 들어가므로 ` #`, `: `, `*`가 든 비밀이나
  숫자로만 된 비밀이 이제 제대로 읽힌다. 환경 변수로 YAML 키나 구조 전체를 넣던 스펙은 더 이상 동작하지
  않는다(배포된 예제 중에는 없다).
- `arsenal dataset`의 오류 메시지와 CLI 도움말이 영어로 바뀌었다. 메시지 문구를 grep하던 스크립트는 확인한다.
- Python 3.13을 CI에서 시험한다.

## 4. 새 도구: Libra

AI나 사람이 바꾼 SQL을 믿기 전에, 이전·이후 SQL을 웨어하우스 안에서 둘 다 돌려 결과가 어떻게 달라지는지
집계 숫자로 본다. 원본 행은 웨어하우스 밖으로 나오지 않는다.

```bash
libra diff models/orders.sql --git main --key order_id --engine databricks
```

사용법은 [packages/libra/README.md](../packages/libra/README.md), 에이전트 가이드는 `verify`.
