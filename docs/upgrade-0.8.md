# 0.7 → 0.8 업그레이드 가이드

0.8.0은 15번째 패키지 **Vigil**(`de-vigil`, 탐지 룰 실행, experimental)을 추가하는 minor 릴리스다.
기존 명령, 옵션, YAML 필드, 저장 형식은 바뀌지 않는다. **상태 DB도 바뀌지 않는다.** StateStore는 v3,
`aquila.db`는 v4 그대로이고 마이그레이션도 백업도 일어나지 않는다.

## 1. 한꺼번에 설치한다

교차 패키지 핀이 `>=0.8,<0.9`로 이동했다. 일부만 올리면 resolver가 거부한다.

```bash
uv tool install --force de-arsenal
uv tool install --force "de-arsenal[streaming,distributed,catalog,dispatch]"
uv tool install --force de-arsenal --with de-censor   # Censor를 쓰고 있었다면
```

스펙 파일과 `.arsenal/` 디렉터리는 손대지 않아도 된다.

## 2. 선택 — Vigil

```bash
uv tool install de-vigil     # `vigil` 명령
pip install de-vigil         # 같은 환경에 넣을 때
```

```bash
arsenal init cloudtrail-detect && arsenal run       # 합성 CloudTrail 샘플 → data/events
vigil test                                          # 룰마다 픽스처로 검증
vigil run --events data/events --out data/alerts    # 새 alert만 기록
vigil coverage --events data/events                 # 룰이 없는 ATT&CK 기법
```

- 룰은 YAML 파일 하나다. `events`를 읽는 SELECT 한 개와, 걸려야 하는 케이스·걸리면 안 되는 케이스를 담는다.
- 룰 SQL은 `events` 말고는 읽지 못한다. 파일과 네트워크 접근을 끈 메모리 DuckDB에서 실행한다.
- stdout에는 JSON, stderr에는 사람이 읽는 줄이 나온다.
- 종료 코드: 0 정상, 1 룰 테스트 실패·실행 중 룰 오류·`--fail-on` 이상의 새 alert, 2 사용법이나 입력 오류.
- `de-arsenal`은 `de-vigil`에 의존하지 않는다. 레시피 `cloudtrail-detect`는 파일만 만들고, 룰을 실행하려면
  `de-vigil`을 따로 설치한다.

설치하지 않으면 아무것도 달라지지 않는다.

**아직 없는 것**: 실시간 처리, CloudTrail 외의 로그 소스, 알림 전송, Sigma 룰 호환, 같은 출력 디렉터리에
대한 동시 실행 보호. experimental이므로 룰 파일 형식, alert 컬럼, 커버리지 리포트는 0.x에서 바뀔 수 있다.
자세한 한계는 [packages/vigil/README.md](../packages/vigil/README.md)에 있다.

## 3. 롤백

패키지를 0.7.3으로 다시 설치하면 된다. 0.8이 기존 상태 DB에 쓰는 것이 없으므로 복원할 파일이 없다.
`vigil run`이 만든 alerts 디렉터리는 0.7이 읽지 않으니 남겨 둬도 되고 지워도 된다.
