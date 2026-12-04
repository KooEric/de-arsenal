# 빠른 시작과 운영 체크리스트

## 한 바퀴 돌기

샘플 CSV로 수집 → 변환 → 미리보기 → 검증까지 명령 4개면 된다.

```bash
arsenal init csv-cleanup     # input/sample.csv가 든 프로젝트를 만든다
arsenal run                  # collect.yaml로 수집한 뒤 transform.yaml로 변환
arsenal peek './data/clean/*.parquet'  # 스키마·NULL 비율·표본 행, 민감한 값은 ***
arsenal check                # 모든 스펙을 실행 없이 검증
```

정상이면 이렇게 끝난다.

```text
$ arsenal run
  collect collect.yaml: fetched=1 written=1 skipped=0
  transform transform.yaml: data/clean
done: 1 pipeline(s), 1 transform(s)

$ arsenal check
ok     collect.yaml: file -> parquet
ok     transform.yaml: compiles
all specs valid
```

자기 데이터로 하려면 `input/sample.csv`를 바꾸고 `collect.yaml`·`transform.yaml`을 고친다.

## 명령은 세 CLI로 나뉜다

| CLI | 맡는 일 | 명령 |
|---|---|---|
| `arsenal` | 프로젝트 전체 (`arsenal.yaml`) | `init`, `check`, `run`, `status`, `query`, `peek`, `dataset preview` / `apply` / `status` |
| `pugio` | 수집. 스펙 파일 하나 단위 | `run <spec>`, `status <spec>`, `dlq list <spec>`, `dlq retry <spec> --unit <id>`, `ddl <spec>` |
| `gladius` | 변환. 스펙 파일 하나 단위 | `compile <spec>`, `run <spec>`, `query <sql>` |

`de-arsenal`을 설치하면 세 명령이 모두 PATH에 올라온다(0.6.15+). `pugio`와 `gladius`는 `arsenal collect`,
`arsenal transform`으로도 같은 명령을 쓸 수 있다(예: `pugio status x.yaml` = `arsenal collect status x.yaml`).
0.6.14 이하에서 `uv tool install de-arsenal`로 설치했다면 `pugio`가 없으니 `arsenal collect …`를 쓴다.

`arsenal run`은 `arsenal.yaml`의 `pipelines:`를 `pugio run`으로, `transforms:`를 `gladius run`으로
차례로 실행한다. 한 단계만 다시 돌리거나 상태를 자세히 볼 때 `pugio`·`gladius`를 직접 쓴다.
`gladius compile`은 변환이 실행할 DuckDB SQL을 출력한다.

## 쓰다가 막히면

- **`arsenal guide`**: 지금 폴더가 어느 단계인지(프로젝트 없음, 아직 실행 안 함, 실행 성공, 확인 필요)와
  다음에 칠 명령을 보여준다. 읽기만 하고 아무것도 바꾸지 않는다.
- **다음 단계 힌트**: 터미널에서 `check`, `run`, `status`, `dataset preview/apply`를 쓰면 끝에
  `hint: ...` 한 줄이 stderr로 나온다. 예: `dataset preview` 뒤에는 그 결과를 그대로 게시하는
  `arsenal dataset apply ... --expect <version>`. 스크립트·cron·에이전트처럼 stderr가 터미널이 아니면
  나오지 않고, stdout(JSON, CSV)과 종료 코드는 힌트와 상관없이 같다. `ARSENAL_HINTS=1`은 어디서나 켜고,
  `ARSENAL_HINTS=0`은 끈다.
- **Tab 자동완성**: `arsenal --install-completion`을 한 번 실행하고 새 셸을 연다(zsh, bash, fish,
  PowerShell). 명령과 옵션 외에 `arsenal init <Tab>`은 레시피 이름, `query --format <Tab>`은 형식,
  `peek <Tab>`과 `dataset preview --files <Tab>`은 파일 경로를 채운다.
- 레시피 이름이나 명령을 잘못 치면 가장 가까운 이름을 제안한다(`Did you mean 'csv-cleanup'?`).

## 운영 체크리스트

테스트하면서 실제로 부딪힌 문제들이다.

- [ ] **실패는 `arsenal status`로, 오래된 데이터는 `pugio status --max-age-seconds`로 감시한다.**
      0.6.12부터 `arsenal status`는 `pipelines:`의 수집 파이프라인마다 unit 상태를 보여 주고, `failed`나
      `quarantined` unit이 있으면 `alert: true`에 exit 1을 낸다. 다만 마지막 성공이 얼마나 오래됐는지는 보지
      않으므로, 수집 스펙마다 `pugio status <spec> --max-age-seconds <n>`도 함께 건다(기준을 넘으면 exit 1).
      **0.6.11 이하**에서는 `arsenal status`가 수집 파이프라인을 보지 않아 수집이 실패해도 exit 0을 낸다.
      그 버전에서는 `pugio status <spec>` 출력의 `failed:`·`quarantined:` 줄을 직접 확인한다.
      `pugio status`는 freshness 초과 때만 exit 1을 내기 때문이다.
- [ ] **`schema_drift: block`을 쓰면 `source.column_types`를 고정한다.** 타입은 파일마다 추론하므로
      빈 값이나 숫자로만 된 문자열 하나로 타입이 바뀌고, `block`이면 그 실행이 실패한다. 우편번호·코드처럼
      문자열이어야 하는 컬럼은 특히 고정한다. 첫 적재 **뒤에** 고정했다면 이미 적재된 파일은 옛 타입으로 남아
      있어 drift로 막힌다. 이때는 `.arsenal/<파이프라인>.db`와 출력 폴더를 지우고 처음부터 다시 적재한다.
- [ ] **`on_violation: split`으로 걸러진 행도 알림 대상이다(0.6.14+).** `pugio status`의 `rejected_rows`,
      `arsenal status`의 alert로 나온다. 원본을 고친 뒤 `pugio dlq retry`로 다시 적재하거나, 검토한 DLQ
      파일(`.arsenal/dlq/<파이프라인>/`)을 지우면 풀린다. 0.6.13까지는 `alert: false`였다.
- [ ] **같은 프로젝트를 동시에 실행하지 않는다.** cron 간격이 실행 시간보다 짧으면 겹친다. 겹친 쪽은
      `pipeline ... is busy`(수집) 또는 `transform ... is busy`(변환) 오류로 멈추고, 데이터는 깨지지
      않지만 그 회차는 건너뛴다. 0.6.12까지는 변환 단계에서, 0.6.13까지는 같은 순간 시작 시 수집 단계에서
      한쪽이 `FileNotFoundError` traceback으로 죽었다(데이터는 정상).
- [ ] **실패한 파일을 지우면 다음 실행 뒤 알림이 풀린다(0.6.13+).** 폴더를 끝까지 읽은 실행이 끝나면 없어진
      파일의 실패 기록은 `withdrawn`이 된다. 0.6.12까지는 같은 이름의 파일이 다시 적재돼야 풀렸다.
- [ ] **비정상 종료 뒤에는 약 1분 기다린다.** `kill -9`, OOM, 전원 차단 뒤에는 실행 락(lease, TTL 60초)이
      만료될 때까지 재실행이 `is busy`로 거절된다. 1분 뒤 다시 돌리면 끝난 unit은 건너뛰고 이어서 한다.
      Ctrl-C는 락을 바로 푼다.
- [ ] **서버 2대는 서버마다 독립 프로젝트로 운영한다.** 진행 상태와 락은 프로젝트 폴더의 SQLite 파일
      (`.arsenal/<프로젝트 이름>.db`)에 있고, SQLite 락은 NFS 같은 네트워크 파일시스템에서 믿을 수 없다.
      두 서버가 한 프로젝트 폴더를 공유하지 말고, 서버마다 프로젝트 폴더와 출력 경로를 따로 둔다.

보장 범위 전체는 [08-limits.md](08-limits.md), 주기 실행 설정은
[examples/deploy/](../examples/deploy/README.md)에 있다.
