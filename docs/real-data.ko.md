# 실데이터로 검증한 것

[English](real-data.md)

테스트가 전부 통과하는 것으로는 부족했다. 실데이터에서만 드러난 버그 때문에 릴리스가 세 번
필요했다. 이 절은 실제 API와 파일에 무엇을 돌렸고, 무엇이 깨졌고, 무엇이 아직 증명되지 않았는지의
기록이다. 실험 환경은 Linux 4 vCPU, 15 GB RAM이다. 모든 숫자는 실제 실행 결과이고, 재현용 스펙은
[experiments/real-data/](../experiments/real-data/README.md), 전체 보고서는
[docs/11-real-data-experiments.md](11-real-data-experiments.md)에 있다.

| | |
|---|---|
| 크래시를 주입한 실행 중 중복·누락으로 끝난 경우 | 4개 실험(1, 2, 4, 5) 중 **0** |
| 실데이터로 찾은 조용한 데이터 손실 버그 (모두 수정) | **5건** (0.5.3에서 2건, 0.6.0에서 3건) |
| 가장 큰 실제 적재 | 955만 행 4.0초, 1,970만 행 변환 5.96초 |
| 운영 DB 테이블을 검토·게시 경로로 | 3,365행. 실제 두 상태 사이에 추가 793, 수정 2,559, 삭제 0 |
| 자동 테스트 | 869개. CI가 Linux·macOS·Windows, Python 3.11·3.12에서 실행. 매주와 PR마다 최신 의존성 릴리스(DuckDB 2.x 포함)로도 실행 |

### 실험

**1. GitHub API 수집 중 강제 종료.** 커밋 169건을 페이지당 5건으로 받다가 `kill -9`.

```text
$ pugio status gh-commits.yaml        # kill -9 직후
done: 8
running: 1
$ pugio run gh-commits.yaml           # 즉시 재실행
error: pipeline 'gh-commits' is busy (lease held by pugio-6b4b… until 02:17:16)
$ pugio run gh-commits.yaml           # lease 만료 후
done: fetched=26 written=26 skipped=8 quarantined=0
$ pugio run gh-commits.yaml           # 완료 후 재실행
done: fetched=1 written=0 skipped=34 quarantined=0      # 0.70s
```

죽은 러너의 lease가 살아 있는 동안 이중 실행이 차단됐고, 재개 시 완료된 8페이지는 건너뛰었다.
최종 169행 = 고유 커밋 id 169개.

**2. GitLab API, 이슈 9,554건, `Link` 헤더 페이지네이션.** 8초 만에 `kill -9`.

```text
$ pugio status gl-issues.yaml         # kill -9 직후
done: 6
running: 1
$ pugio run gl-issues.yaml            # 재개
done: fetched=90 written=90 skipped=0 quarantined=0
$ count(*), count(DISTINCT id)  /  API 헤더 x-total
9554, 9554  /  9554
$ pugio run gl-issues.yaml            # 완료 후 재실행
done: fetched=0 written=0 skipped=0 quarantined=0       # 0.44s
```

Link 모드는 다음 페이지 URL을 미리 알 수 없어서 마지막 커서를 상태에 저장한다. 재개는 저장된
커서에서 이어 갔고 완료된 6페이지는 다시 요청하지 않았다. 96페이지, 39 MB, 초당 5요청 제한.

**3. 지저분한 공개 CSV와 검증 게이트.** 전 세계 공항 86,343행 × 13열. ICAO 코드 87.7%가 비어
있고, 이름은 여러 문자로 적혀 있고, 좌표는 `"lat, lon"` 문자열이다. 대륙별 7개 파일로 나누고 EU
파일 3행의 고도를 `999999`로 오염시켰다.

| 단계 | 결과 |
|---|---|
| 1차 실행 | EU 파일만 격리, 사유 `max:elevation_ft=3`. 나머지 6개 파일 73,701행 적재, 0.50초 |
| 원천 수정 후 | 정상 6개는 건너뛰고 EU만 재처리. 86,343행으로 원본과 같고 `ident` 중복 없음 |
| 변환 | filter, derive(좌표 파싱, ft→m), dedup, select가 CTE 쿼리 하나로 컴파일. 0.29초, 공항 4,572개 |
| 확인 쿼리 | 최고 고도 공항 Daocheng Yading (DCY) 4,411 m. 실제와 일치 |

**4. 스트림을 6번 강제 종료.** 로컬 cursor API(초기 2만 건, 이후 초당 250건)를 받으면서
0.8~2.5초 간격으로 `kill -9` 6회, 그 뒤 정상 종료.

```text
$ hasta status orders.yaml            # 크래시 직후
"status": "stalled", "reasons": ["a runner holds an expired lease (it likely died); it will be taken over"], "fence": 6
$ count(*), count(DISTINCT id), min(id), max(id)
rows=24000 distinct=24000 min=1 max=24000 gaps=0 dups=0
```

**5. NYC 택시 1,970만 행, 세 세대의 스키마** (2019, 2022, 2024).

| 항목 | 결과 |
|---|---|
| 실행 간 스키마 변화 (2022-01 다음 2024-01) | `schema_drift: block`이 차단. 이름이 바뀐 컬럼 1개와 타입이 바뀐 컬럼 6개를 짚었다 |
| 크래시를 넣은 대량 적재 (2024 Q1, 955만 행) | 4.0초, 초당 약 240만 행. 10개 단위 중 5개 완료 시점에 종료: 반쯤 쓰인 파일 없음. 재개 후 행 수(9,554,778)와 `total_amount` 합계(256,692,913.53)가 원본과 일치 |
| 5개 파일 전체 변환 | 1,970만 행 → 1,920만 행, 5.96초. `airport_fee`와 `Airport_fee`가 합쳐졌다 |

**6. 다른 하드웨어에서 벤치마크 재현** (합성 데이터, 웜 캐시, 네트워크 제외. 운영 예상치가 아니라
엔진의 상한이다).

| 워크로드 | M3 Pro 12코어 | Linux 4 vCPU |
|---|---:|---:|
| 1 GB, 1,300만 행 Parquet 변환 | 0.105 s | 0.376 s |
| 스트리밍 100만 이벤트 | 2.99 s | 3.26 s |
| 완료된 스트림 재실행 | 0.9 ms | 0.8 ms |

**7. 자연어 → SQL (Augur).** 같은 평가 34건을 네 모델로 돌렸다. 점수가 높은 것은 모델이
완벽하다는 뜻이 아니라 평가 세트(작은 테이블 3개)가 너무 쉽다는 뜻으로 읽는다.

| 모델 | 정답 | 실패 |
|---|---:|---|
| `gemini-3.1-flash-lite` | 34 / 34 | 없음 |
| `claude-sonnet-5-5` | 30 / 34 | WRONG_SHAPE 2, WRONG_RESULT 1, UNANSWERABLE 1 |
| `Qwen3.8-27B-4bit`, 로컬 | 31 / 34 | WRONG_RESULT 2, WRONG_SHAPE 1 |
| `Qwen3-Coder-30B-A3B-Instruct-4bit`, 로컬 | 26 / 34 | WRONG_RESULT 6, EXEC_ERROR 2 |

Sonnet의 실패 4건은 SQL이 틀렸다기보다 골든 SQL과 해석이 달랐다. 컬럼을 더 돌려준 것이 2건,
"카테고리별 매출"에 `status = 'paid'` 필터를 붙인 것이 1건, "COMPLETED 주문"을 `paid`로
매핑하지 않고 답 불가로 선언한 것이 1건이다(이 케이스가 잡으려는 함정). 실행 전체에 입력
14,655 · 출력 2,545 토큰, repair 0회.

로컬 행은 M3 Pro 36GB의 rapid-mlx에 `augur eval --provider local`(PyPI의 0.8.1)을 API 키 없이
돌린 결과다. 34건에 모델 시간 193초, 입력 13,163 · 출력 4,631 토큰, repair 10회였고 컴퓨터 밖으로
나간 것은 없다. 실패는 대부분 묻지 않은 조건을 더한 것이다. 요청에 없는 `status = 'paid'` 필터가 3건,
"전체 주문 수"에 `GROUP BY status … LIMIT 1`을 붙인 것이 1건, "2025년 가입"을 빈 범위(`> 2025-12-31 AND < 2026-01-01`)로 쓴 것이 1건,
COMPLETED 함정에 `status = 'completed'`를 쓴 것이 1건이다. 실행 오류 2건은 테이블을 경로가 아니라
이름(`FROM orders`)으로 불렀고, 한 번의 repair로도 고치지 못했다.

Qwen3.8-27B는 rapid-mlx가 36GB Mac에 권하는 모델이다. 같은 M3 Pro에서
`rapid-mlx/Qwen3.8-27B-4bit-MTP-MLX`로 모델 시간 143초, 입력 9,471 · 출력 1,026 토큰, repair 1회에
31 / 34였고, `mlx-community/Qwen3.8-27B-4bit`로 따로 돌린 실행도 같은 실패 유형으로 31건이었다. 실패
3건은 Sonnet이 틀린 것과 같은 종류다. "software 상품은?"에 `product_id`·`price` 컬럼을 더 돌려준 것,
"카테고리별 매출"에 `status = 'paid'` 필터를 붙인 것(Sonnet도 같았다), COMPLETED 함정에
`status = 'completed'`를 쓴 것이다. 두 로컬 행은 같은 기계에서 돌렸지만 모델마다 1회씩이다.

**8. 운영 Cloudflare D1 테이블을 `arsenal dataset`으로** (PyPI의 0.6.7). 3,365행 × 20열의
카탈로그 테이블을 키 기준 스냅샷으로 내보냈다. 테이블의 실제 두 상태를 차례로 게시했고, DB에는
아무것도 쓰지 않았다.

| 단계 | 결과 |
|---|---|
| 과거 상태 게시 후 현재 상태 미리보기 | 2,572행 게시. 그다음 추가 793, 삭제 0, 수정 2,559 |
| 수정의 내용 | 비활성화(`active` 1 → 0) 384건, 이름 변경 43건, 시각만 바뀐 것 86건 |
| 변경 없이 다시 내보내기 | 파일이 바이트 단위로 같고 변경 0건 |
| 로컬 파일에서 2행 삭제, 2행 수정 | `removed` 2, `updated` 2. 키와 바뀐 필드를 짚었다 |
| JSONL 스냅샷에서 한 열을 전부 NULL로 | 0.6.7은 스키마 변경으로 거부했다. 0.6.8에서 수정: 수정 2,458건으로 보고 |

실제 데이터에는 지워진 행이 없어서 `removed`는 로컬 파일로만 확인했다. 상세와 내보내기
스크립트는 [examples/real-world/d1-snapshot](../examples/real-world/d1-snapshot/README.md)에 있다.

### 실데이터만 찾아낸 버그

아래는 전부 exit code 0과 성공 메시지로 끝났다.

| 발견 | 무슨 일이 있었나 | 증거 | 수정 |
|---|---|---|---|
| `github-issues` 레시피가 한 페이지만 수집 | `mode: offset`이 페이지 번호 파라미터에 행 offset을 보내 page 0 다음에 page 5로 건너뛰었다. e2e 테스트가 `page=0`을 mock해 버그를 정답으로 고정하고 있었다 | 이슈 21건 중 6건만 수집 | 0.5.3: 21건 중 21건. 그런 스펙은 이제 검증 에러 |
| CSV의 `NA`가 파일 분할 방식에 따라 NULL | pyarrow는 `NA`를 null 토큰으로 본다. 컬럼 값이 전부 `NA`인 파일은 타입이 `null`로 추론됐다 | 북미 39,842행(46%)의 `continent` 손실 | 0.5.3: 빈 셀만 null |
| README 첫 네 줄이 실패 | `csv-cleanup` 레시피에 입력이 없었고, 수집은 0행으로 성공을 보고했고, 변환은 DuckDB 원문 에러로 죽었다 | 새 설치에서 exit 1 | 0.6.0: 샘플 데이터 포함, 빈 입력 경로는 에러 |
| CSV 컬럼의 앞자리 0이 사라짐 | 우편번호 컬럼이 정수로 추론됐다 | `01234`가 `1234`로 저장 | 0.6.0: 그런 컬럼은 문자열로 유지. `column_types`로 타입 고정 |
| 평범한 CSV가 Postgres에 들어가지 않음 | sink가 날짜, 시간대 없는 timestamp, 작은 정수, 전부 빈 컬럼을 거부했다 | 실제 Postgres 16에서 `unsupported arrow type` | 0.6.0: 네 가지 모두 적재 |

조용하지 않고 에러로 드러난 것이 하나 더 있다. `arsenal dataset`이 한 열이 전부 비어 있는 JSONL
스냅샷을 거부했고(실험 8), 0.6.8에서 고쳤다.

확인한 한계 두 가지도 0.6.0에서 다뤘다.

- **검증이 단위 전체를 격리했다.** NYC 데이터는 위반 행 1.2%가 모든 덩어리에 섞여 있어, 10개 단위가
  전부 격리되고 955만 행 중 0행이 적재됐다. `on_violation: split`은 통과한 행을 적재하고 위반 행만
  따로 남긴다.
- **한 실행 안의 파일 간 타입 차이를 보지 못했다.** 이제 Pugio가 파일명과 함께 경고하고,
  `schema_drift: block`이면 실패한다.

### 이 실험들이 보여 주는 것과 보여 주지 않는 것

- **보여 준 것:** 시도한 모든 시점의 크래시 뒤에, 재실행 결과가 원본과 같은 행이었고 중복이 없었다.
  페이지 번호형·link형 REST 페이지네이션, 대량 적재, 스트림에서 확인했다. 완료된 실행의
  재실행은 1초 미만의 no-op이다.
- **보여 준 것:** 커버리지 89%는 스펙과 실제 API·파일의 의미 사이에 있는 버그를 잡지 못했다. 그래서
  지금 테스트는 사용자가 받는 레시피와 README의 첫 명령을 그대로 실행한다.
- **보여 주지 않은 것:** 실제 네트워크 소스에서의 처리량. 가장 큰 API 실행이 9,554건이다. 정합성의
  증거이지 속도의 증거가 아니다.
- **보여 주지 않은 것:** 시간에 따른 동작. 위 실험은 모두 단발 실행이다. 몇 주 동안 스케줄로 돌린
  적은 없다.

### sink별 검증 수준

| sink | 무엇으로 검증했나 | 검증하지 못한 것 |
|---|---|---|
| Parquet (로컬) | 위 모든 실험의 실제 파일 | |
| DuckDB | 테스트의 실제 DuckDB 파일 | |
| Postgres | 실제 Postgres 16: 멱등, upsert, 타입 왕복. `arsenal dataset` 게시: 행 교체 시 뷰·권한 유지, 게시 실패 시 양쪽 모두 그대로 | 관리형 서비스 (RDS, Aurora) |
| Redshift (experimental) | `insert` 경로는 같은 SQL을 받는 Postgres에서 실행, `copy` 경로는 발행하는 SQL문 | **실제 Redshift 클러스터** |
| Iceberg (experimental) | SQLite 카탈로그와 로컬 저장소의 실제 Iceberg 테이블 | REST·Glue 카탈로그, S3, **Trino에서의 조회** |
| Trino용 `pugio ddl` | 출력되는 문장 | **Trino에서의 실행** |
| Pilum (experimental) | 실제 HTTP로 붙는 로컬 끝점. 응답과 원장 기록 사이의 크래시는 테스트에서 모사 | 실제 외부 API, Slack |
| Ballista | CI의 kind 클러스터, 3행: 정합성만 | 실제 클러스터, 성능 기준선 |
