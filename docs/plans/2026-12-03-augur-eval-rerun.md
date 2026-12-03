# Augur eval 재현 — 0.8.2 vs 0.9 기본값 vs 0.9 + `product_name: categorical`

- 날짜: 2026-12-03
- 브랜치: `claude/dreamy-mayer-lok2wu` (HEAD `2aead23` fix(censor): scan sensitive text columns for prompt injection)
- 목적: `d81952c`가 `docs/upgrade-0.9.md`에 적은 수치(이름 리터럴 8건 정답 0.8 기준 2.0 → 0.9 기본값 1.3 → categorical 2.7,
  기존 34건 30 → 31)를 같은 모델로 다시 재서 맞는지 본다. 제품 코드와 업그레이드 가이드 수치는 바꾸지 않았다.

## 조건과 절차

공통: `--model claude-sonnet-5-5`, provider anthropic, top_k 3(기본값), 케이스는 이 브랜치의 `packages/augur/eval/cases.yaml`
42건(`lit-*` 8건 + 나머지 34건). 픽스처는 `make_fixture.py ./data`로 만들었고, 0.8.2 워크트리에서 만든 Parquet과
md5가 모두 같았다(두 버전의 `make_fixture.py`도 동일). 한 조건당 3회.

| 조건 | 코드 | 카탈로그 | run_id |
|---|---|---|---|
| A. 0.9 기본값 | 이 브랜치 | cwd에 `sensitivity.yaml` 없이 `augur index` | `v09-default-{1,2,3}` |
| B. 0.9 + categorical | 이 브랜치 | cwd에 `columns: {products.product_name: categorical}` 두고 재색인, 끝난 뒤 파일 삭제 | `v09-cat-{1,2,3}` |
| C. 0.8.2 | `git worktree add ../v082 v0.8.2`, 그 안에서 `uv sync` | 0.8.2의 augur로 픽스처·카탈로그 생성 | `v082-{1,2,3}` |

- C의 케이스 파일은 0.8.2 태그의 34건이 아니라 이 브랜치의 42건을 복사해 넘겼다. 0.8.2는 이 파일을 거부하지 않았다
  (스키마 변화 없음, 9회 모두 exit 0, n=42).
- 출력 경로를 나눴다: A·B는 `data/augur/eval-rerun/`, C는 `../v082/data/augur/eval-rerun/`. B는 별도 카탈로그 사본을
  `--catalog`로 넘겼다. A와 C는 동시에, B는 A가 끝난 뒤 돌렸다.
- 키·모델 확인용 `augur ask` 1회("How many orders are there in total?" → 400, 정답)를 먼저 했다.
- 9회 모두 API 오류, rate limit, 크레딧 문제 없이 끝났다. repair 시도는 9회 모두 0건이었다.

카탈로그에서 확인한 차이(프롬프트에 들어가는 표본값):

| 컬럼 | 0.8.2 | 0.9 기본값 | 0.9 + categorical |
|---|---|---|---|
| `products.product_name` | Monitor, Cloud Credits, VPN Subscription, IDE License, Keyboard | 없음(`free_text`) | Cloud Credits, Headset, IDE License, Keyboard, Monitor (`categorical`) |
| `customers.name` | cust_004, cust_008, cust_011, cust_016, cust_023 | 없음(`sensitive`) | 없음(`sensitive`) |

상품은 7개인데 `MAX_SAMPLE_VALUES = 5`라 표본에서 2개가 빠진다. 빠지는 값이 버전마다 다르다. 0.8.2에는
'VPN Subscription'이 있고 0.9 categorical에는 없다(대신 Headset).

## 결과 — run별

| 조건 | run | lit 8건 정답 | 나머지 34건 정답 | 42건 정답 | 입력 토큰 | 출력 토큰 | 시간(초) |
|---|---|---|---|---|---|---|---|
| A. 0.9 기본값 | 1 | 2 | 31 | 33 | 16,804 | 3,735 | 54 |
| | 2 | 2 | 30 | 32 | 16,804 | 3,602 | 53 |
| | 3 | 1 | 30 | 31 | 16,804 | 3,550 | 52 |
| B. 0.9 + categorical | 1 | 2 | 30 | 32 | 17,383 | 4,168 | 54 |
| | 2 | 3 | 30 | 33 | 17,383 | 3,921 | 54 |
| | 3 | 3 | 30 | 33 | 17,383 | 3,857 | 52 |
| C. 0.8.2 | 1 | 4 | 31 | 35 | 18,133 | 3,512 | 51 |
| | 2 | 4 | 31 | 35 | 18,133 | 3,393 | 50 |
| | 3 | 5 | 30 | 35 | 18,133 | 3,650 | 53 |

시간은 `augur eval` 1회의 벽시계(uv 기동 포함)다.

## 평균과 기록값 비교

| 조건 | lit 8건 (재현) | lit 8건 (기록) | 나머지 34건 (재현) | 나머지 34건 (기록) |
|---|---|---|---|---|
| 0.8 기준 | **4.3** (0.8.2) | 2.0 | 30.7 | 30 |
| 0.9 기본값 | **1.7** | 1.3 | 30.3 | 31 |
| 0.9 + categorical | **2.7** | 2.7 | 30.0 | — |

- **0.9 + categorical 2.7**: 기록과 같다.
- **0.9 기본값 1.7 vs 1.3**: 방향은 같고 차이는 run당 1건 안팎이다. 3회 표본의 흔들림 범위 안이다(아래 lit-006 참고).
- **0.8 기준 4.3 vs 2.0**: 재현되지 않았다. 0.8.2에서는 lit 4건(001, 004, 005, 007)이 3회 모두 맞았고 008이 1회 더
  맞았다. 그래서 "categorical을 넣으면 0.8보다 나았다(2.7 > 2.0)"는 이번 측정에서는 성립하지 않는다(2.7 < 4.3).
  기록의 0.8 수치를 어떤 코드·카탈로그로 쟀는지는 `d81952c`에 남아 있지 않아 원인을 확정할 수 없다. 이번 C는
  `v0.8.2` 태그 코드와 그 코드로 만든 카탈로그다.
- **나머지 34건**: 0.8.2 30.7, 0.9 기본값 30.3, categorical 30.0. 기록의 "30 → 31(떨어지지 않음)"과 달리 이번에는
  0.9 쪽이 0.3~0.7건 낮다. 차이는 모두 l3-003 한 케이스에서 나온다(아래). 그 밖의 34건 실패는 세 조건이 같다.

## 실패 모드 집계 (run별, 42건)

| run | CORRECT | RETRIEVAL_MISS | UNANSWERABLE | WRONG_SHAPE | WRONG_RESULT |
|---|---|---|---|---|---|
| v09-default-1 | 33 | 3 | 2 | 4 | 0 |
| v09-default-2 | 32 | 3 | 4 | 2 | 1 |
| v09-default-3 | 31 | 3 | 4 | 3 | 1 |
| v09-cat-1 | 32 | 2 | 3 | 4 | 1 |
| v09-cat-2 | 33 | 2 | 3 | 3 | 1 |
| v09-cat-3 | 33 | 2 | 3 | 3 | 1 |
| v082-1 | 35 | 2 | 1 | 2 | 2 |
| v082-2 | 35 | 2 | 1 | 2 | 2 |
| v082-3 | 35 | 2 | 1 | 2 | 2 |

## lit 케이스별 결과 (3회)

| 케이스 | 0.8.2 | 0.9 기본값 | 0.9 + categorical |
|---|---|---|---|
| lit-001 vpn subscription 가격 | 3/3 | 1/3 (WRONG_SHAPE 2) | 0/3 (WRONG_SHAPE 3) |
| lit-002 cloud credits 주문 수 | 0/3 RETRIEVAL_MISS | 0/3 RETRIEVAL_MISS | 0/3 RETRIEVAL_MISS |
| lit-003 IDE license 매출 | 0/3 RETRIEVAL_MISS | 0/3 RETRIEVAL_MISS | 0/3 RETRIEVAL_MISS |
| lit-004 keyboard 판매량 | 3/3 | 0/3 RETRIEVAL_MISS | 3/3 |
| lit-005 cust_5 도시 | 3/3 | 0/3 | 2/3 |
| lit-006 cust_12 주문 수 | 0/3 WRONG_RESULT | 1/3 | 0/3 UNANSWERABLE |
| lit-007 cust_030 세그먼트(대조군) | 3/3 | 3/3 | 3/3 |
| lit-008 cust_021 지출 합계 | 1/3 | 0/3 UNANSWERABLE | 0/3 UNANSWERABLE |

## trace로 본 실패 원인

1. **lit-002/003은 버전과 무관한 검색 실패다.** `LexicalScorer`는 표본값 전체를 소문자로 만든 뒤 질문 토큰 집합에
   있는지 본다(`retrieve.py`). 'Cloud Credits', 'IDE License'처럼 두 단어인 값은 한 토큰과 같을 수 없어서
   0.8.2에서 표본에 있어도 맞지 않는다. 검색은 `orders`만 돌려주고 모델은 `SELECT 'UNANSWERABLE'`로 답한다. 표본을 다시
   넣어도 이 두 건은 회복되지 않는다. 그래서 categorical의 상한은 8건 중 6건이다.
2. **lit-004는 표본 제거의 직접 비용이다.** 'Keyboard'는 한 토큰이라 질문의 'keyboards'(접미사 s 제거)와 맞는다.
   0.8.2와 categorical에서는 `products`가 검색되어 3/3 정답이다. 0.9 기본값에서는 `orders`만 검색되어
   UNANSWERABLE(분류상 RETRIEVAL_MISS)이다.
3. **lit-001 WRONG_SHAPE는 표본에 'VPN Subscription'이 없을 때 생긴다.** 0.8.2는 표본에서 표기를 보고
   `LOWER(product_name) = 'vpn subscription'`, `price` 한 컬럼을 돌려 정답이다. 0.9(두 조건 모두)는 `LIKE '%vpn%'`로
   값은 맞게 찾지만 `product_name, price` 두 컬럼을 내는 경우가 많고, 분류기는 이를 WRONG_SHAPE로 센다. 답 자체는
   맞으므로 분류기가 엄격한 쪽의 실패다. categorical의 표본 5개에 VPN이 빠진 것도 원인이다.
4. **고객 이름(lit-005/006/008)은 0.9 두 조건 모두 `customers.name`이 `sensitive`라 표본이 없다.** 모델은
   `cust_005`처럼 0을 채운 형식을 모르고 `name = 'cust_5'`(0행, WRONG_SHAPE)를 쓰거나 UNANSWERABLE로 답한다.
   lit-008은 리터럴 `cust_021`이 질문에 그대로 있는데도 0.9에서는 6/6 UNANSWERABLE이다. 표본이 없으면 모델이
   `name` 컬럼이 그 값을 담는지 확신하지 못한다. 0.9에서 맞은 경우는 `customer_id = 5`/`= 12`로 숫자를 추측해 우연히
   맞은 것이다(픽스처에서 `cust_005`의 id가 5). lit-006 기본값 1/3과 lit-005 categorical 2/3이 그렇다. 이 운이
   1.3과 1.7의 차이를 만든다.
5. **0.8.2의 lit-006/008 WRONG_RESULT**: 표본(cust_004 등)이 있어도 모델이 `name = 'cust_12'`로 0 채움을 빠뜨리거나,
   lit-008에서 질문에 없는 `status = 'paid'` 필터를 넣었다(2/3).
6. **나머지 34건 중 조건 간 차이가 난 것은 l3-003("Revenue by product category.") 하나다.** 골든은 상태 필터가
   없는데 모델이 `WHERE o.status = 'paid'`를 넣는다. 0.8.2 1/3, 0.9 기본값 2/3, categorical 3/3 실패다. 표본 변화와
   직접 관련 없는 모델의 해석 흔들림으로 보인다. 다만 0.9 쪽에 몰린 이유는 3회로는 판단할 수 없다.
   l2-008, l3-006(WRONG_SHAPE), l5-002(UNANSWERABLE)는 9회 모두 같은 실패다.

## 비용·시간

- 토큰 합계(9회 + 확인 호출 1회 제외): 입력 156,960, 출력 33,388.
- claude-sonnet-5-5 단가 $2 / $10 per MTok 기준 약 **$0.65**(run당 약 $0.07). 캐시 미사용 가정이다.
- run당 50~54초. A·C 병렬, B 순차로 실측 벽시계는 약 6분이다.

## 한계

- 조건당 3회뿐이다. lit 정답은 run마다 ±1건 흔들리고, 1.3/1.7 같은 차이는 그 범위 안이다.
- 0.8 기준은 `v0.8.2` 태그로 쟀다. 기록의 2.0을 만든 정확한 코드·카탈로그는 알 수 없다.
- 분류기는 정답 값에 컬럼이 더 붙은 경우(lit-001)를 WRONG_SHAPE로 센다. "정답 수"는 이 엄격함을 포함한 숫자다.
- 표본 5개 상한 때문에 categorical로 올려도 7개 상품 중 2개는 프롬프트에 없다. 결과는 어떤 값이 빠지는지에 달려 있다.
- top_k 3 한 설정만 쟀다. 픽스처는 seed 고정 합성 데이터 1종이다.

## 결론

- 0.9 기본값(1.7)과 0.9 + categorical(2.7)은 기록(1.3, 2.7)과 맞는다.
- 0.8 기준은 재현되지 않았다. 0.8.2 태그로 재면 lit 4.3/8로, 기록 2.0보다 높고 categorical보다도 높다.
  업그레이드 가이드의 "2.7건으로 0.8보다 나았다"는 이번 측정과 맞지 않는다(가이드 수치는 이 문서에서 고치지 않음).
- 남은 손실은 고객 이름(`customers.name`이 `sensitive`로 분류되어 표본 없음)과 표본 상한 5개에서 온다.
  lit-002/003은 다단어 값을 맞추지 못하는 검색기의 한계라 버전과 무관하다.
- 나머지 34건은 30.0~30.7로 조건 간 차이가 l3-003 한 케이스의 흔들림에 그친다.

## 수정 후 재측정 (ebcdd4e)

`ebcdd4e` fix(augur): match multi-word sample values and keep 20 samples 이후 같은 방법으로 다시 쟀다.
바뀐 점은 두 가지다. 여러 단어로 된 표본값은 단어가 모두 질문에 있으면 맞은 것으로 본다(`retrieve.py`).
categorical 컬럼 표본 상한이 5 → 20이다(`catalog.py`). 카탈로그를 새로 만들었다. 기본값 카탈로그는 `sensitivity.yaml` 없이,
categorical 카탈로그는 파일을 둔 채 색인한 뒤 파일을 지웠다. 이제 `products.product_name` 표본에 7개 상품이 모두 들어간다.
기본값 카탈로그에서는 여전히 `free_text`라 표본이 없다. 0.8.2는 다시 돌리지 않고 위 C 결과를 기준으로 썼다.
run은 `fix-default-{1,2,3}`(A2), `fix-cat-{1,2,3}`(B2)이고 출력은 `data/augur/eval-fix/`에 있다. 6회 모두 오류 없이 끝났다.
(B2 eval 때 cwd에 `sensitivity.yaml`이 없어 "changed since … was built" 경고가 나왔다. 색인 때 쓴 카탈로그를 `--catalog`로
넘겼으므로 결과에는 영향이 없다.)

### run별

| 조건 | run | lit 8건 | 나머지 34건 | 42건 | 입력 토큰 | 출력 토큰 | 시간(초) |
|---|---|---|---|---|---|---|---|
| A2. 수정 후 기본값 | 1 | 2 | 31 | 33 | 16,804 | 3,888 | 57 |
| | 2 | 2 | 30 | 32 | 16,804 | 3,667 | 55 |
| | 3 | 2 | 30 | 32 | 16,804 | 3,701 | 55 |
| B2. 수정 후 categorical | 1 | 7 | 30 | 37 | 17,855 | 4,110 | 59 |
| | 2 | 5 | 31 | 36 | 17,855 | 4,400 | 58 |
| | 3 | 6 | 30 | 36 | 17,855 | 3,911 | 53 |

| run | CORRECT | RETRIEVAL_MISS | UNANSWERABLE | WRONG_SHAPE | WRONG_RESULT |
|---|---|---|---|---|---|
| fix-default-1 | 33 | 3 | 2 | 4 | 0 |
| fix-default-2 | 32 | 3 | 3 | 3 | 1 |
| fix-default-3 | 32 | 3 | 3 | 3 | 1 |
| fix-cat-1 | 37 | 0 | 2 | 2 | 1 |
| fix-cat-2 | 36 | 0 | 4 | 2 | 0 |
| fix-cat-3 | 36 | 0 | 3 | 2 | 1 |

### 평균 비교

| 조건 | lit 8건 | 나머지 34건 | 42건 |
|---|---|---|---|
| 0.8.2 | 4.3 | 30.7 | 35.0 |
| 0.9 기본값 (A) | 1.7 | 30.3 | 32.0 |
| 0.9 categorical (B) | 2.7 | 30.0 | 32.7 |
| 수정 후 기본값 (A2) | 2.0 | 30.3 | 32.3 |
| 수정 후 categorical (B2) | **6.0** | 30.3 | **36.3** |

### lit 케이스별 (3회 중 정답)

| 케이스 | 0.8.2 | A | B | A2 | B2 |
|---|---|---|---|---|---|
| lit-001 vpn subscription | 3 | 1 | 0 | 0 | **3** |
| lit-002 cloud credits | 0 | 0 | 0 | 0 | **3** |
| lit-003 IDE license | 0 | 0 | 0 | 0 | **3** |
| lit-004 keyboard | 3 | 0 | 3 | 0 | 3 |
| lit-005 cust_5 | 3 | 0 | 2 | 0 | 2 |
| lit-006 cust_12 | 0 | 1 | 0 | 3 | 1 |
| lit-007 cust_030 (대조군) | 3 | 3 | 3 | 3 | 3 |
| lit-008 cust_021 | 1 | 0 | 0 | 0 | 0 |

### trace 확인

- **lit-002/003 (여러 단어)**: B2에서 3/3 정답이다. 검색이 `['orders', 'products']`를 돌려주고 모델이
  `p.product_name = 'Cloud Credits'`, `'IDE License'`로 정확한 표기를 쓴다. A2에서는 표본이 없어 여전히 `orders`만
  검색되고 UNANSWERABLE(RETRIEVAL_MISS)이다. 검색 수정은 표본이 있는 컬럼에서만 효과가 있다.
- **lit-001 (VPN)**: B2 표본에 'VPN Subscription'이 들어가 3/3 모두 `LOWER(product_name) = 'vpn subscription'`,
  `price` 한 컬럼으로 정답이다. A2는 전과 같이 `LIKE '%vpn%'`에 `product_name, price` 두 컬럼을 내 WRONG_SHAPE 3/3이다.
- **고객 이름 (lit-005/006/008)**: 변화가 없다. `customers.name`은 `sensitive`라 두 조건 모두 표본이 없다. 정답이 나온
  경우는 모두 `customer_id = 5`/`= 12`로 숫자를 추측한 것이다. A2 lit-006 3/3과 B2 lit-005 2/3, lit-006 1/3이 그렇다.
  lit-008은 6/6 UNANSWERABLE이다.
- **회귀**: 나머지 34건의 실패 집합은 수정 전과 같다(l2-008, l3-006 WRONG_SHAPE, l5-002 UNANSWERABLE 매회,
  l3-003 간헐). l3-003은 A2 2/3, B2 2/3 실패로 여전히 `status = 'paid'`를 덧붙인다. 수정 전과 같은 흔들림이다.
  새로 실패한 케이스는 없다. 표본 20개로 categorical 카탈로그의 입력이 run당 17,383 → 17,855 토큰(+472, +2.7%) 늘었다.

### 비용

6회 합계 입력 103,977, 출력 23,677 토큰. $2 / $10 per MTok 기준 약 **$0.45**(run당 약 $0.07). A2·B2를 병렬로 돌려
벽시계 약 3분이다.

### 결론

- `products.product_name: categorical`을 넣으면 lit 정답이 2.7 → **6.0/8**로 올라 0.8.2(4.3)보다 높다. 상품 4건
  (001~004)은 3회 모두 정답이다(12/12).
- 기본값(override 없음)은 1.7 → 2.0으로 사실상 변화가 없다. 수정은 표본이 있어야 효과가 있다. `product_name`이
  `free_text`로 분류되는 한 기본 설정 사용자에게는 이득이 없다.
- 남은 손실은 고객 이름 3건(lit-005/006/008)이다. `customers.name`이 `sensitive`로 분류되어 표본이 없고, 맞는 경우도
  `customer_id` 추측에 기대므로 이번 수정으로 고칠 수 없다.
- 나머지 34건은 30.3으로 회귀가 없다. 42건 전체는 B2가 36.3으로 0.8.2(35.0)를 넘는다.

## 기본 분류 변경 후 재측정 (60fe776)

`60fe776` feat(security): classify label columns of small lookup tables as categorical 이후 `sensitivity.yaml` 없이 쟀다.
이 커밋은 50행 이하 테이블에서 이름이 라벨 단어(name, title, category 등)로 끝나고, 모든 값이 짧은 라벨(40자, 4단어 이하)인
컬럼을 categorical로 본다. 색인한 카탈로그(`overrides_digest` 빈 값)를 확인했다. `products.product_name`은 `categorical`이고
7개 상품 표본이 모두 있다. `customers.name`은 `sensitive`이고 표본이 없다. 카탈로그는 `overrides_digest`만 빼면 B2 카탈로그와
완전히 같았다. run은 `label-default-{1,2,3}`이고 출력은 `data/augur/eval-label/`에 있다. 3회 모두 오류 없이 끝났다.

### run별

| run | lit 8건 | 나머지 34건 | 42건 | CORRECT | UNANSWERABLE | WRONG_SHAPE | WRONG_RESULT | RETRIEVAL_MISS | 입력 | 출력 | 초 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| label-default-1 | 6 | 30 | 36 | 36 | 3 | 2 | 1 | 0 | 17,855 | 3,983 | 51 |
| label-default-2 | 5 | 30 | 35 | 35 | 4 | 2 | 1 | 0 | 17,855 | 3,905 | 50 |
| label-default-3 | 6 | 31 | 37 | 37 | 3 | 2 | 0 | 0 | 17,855 | 4,274 | 53 |

### 평균 비교

| 조건 | lit 8건 | 나머지 34건 | 42건 |
|---|---|---|---|
| 0.8.2 | 4.3 | 30.7 | 35.0 |
| 0.9 기본값 (A) | 1.7 | 30.3 | 32.0 |
| 0.9 categorical (B) | 2.7 | 30.0 | 32.7 |
| ebcdd4e 기본값 (A2) | 2.0 | 30.3 | 32.3 |
| ebcdd4e categorical (B2) | 6.0 | 30.3 | 36.3 |
| **60fe776 기본값** | **5.7** | **30.3** | **36.0** |

### lit 케이스별 (3회 중 정답)

| 케이스 | 0.8.2 | A | B | A2 | B2 | 60fe776 |
|---|---|---|---|---|---|---|
| lit-001 vpn subscription | 3 | 1 | 0 | 0 | 3 | **3** |
| lit-002 cloud credits | 0 | 0 | 0 | 0 | 3 | **3** |
| lit-003 IDE license | 0 | 0 | 0 | 0 | 3 | **3** |
| lit-004 keyboard | 3 | 0 | 3 | 0 | 3 | **3** |
| lit-005 cust_5 | 3 | 0 | 2 | 0 | 2 | 1 |
| lit-006 cust_12 | 0 | 1 | 0 | 3 | 1 | 1 |
| lit-007 cust_030 (대조군) | 3 | 3 | 3 | 3 | 3 | 3 |
| lit-008 cust_021 | 1 | 0 | 0 | 0 | 0 | 0 |

### 확인

- 상품 4건(lit-001~004)은 override 없이 3회 모두 정답(12/12)이다. B2와 같다. lit-002/003은 매회 `['orders', 'products']`가
  검색되고 정확한 표기로 JOIN한다.
- 고객 이름 3건은 그대로다. 정답 2건(lit-005 run 3, lit-006 run 1)은 모두 `customer_id = 5`/`= 12` 추측이다. 나머지는
  UNANSWERABLE이다. B2(lit 6.0)와의 0.3건 차이는 이 추측의 흔들림이다. 카탈로그가 같으므로 코드 차이로 볼 근거가 없다.
- 나머지 34건은 B2 대비 회귀가 없다. 실패 집합이 같다(l2-008, l3-006 WRONG_SHAPE와 l5-002 UNANSWERABLE 매회,
  l3-003 `status = 'paid'` 추가 2/3).
- 비용: 입력 53,565, 출력 12,162 토큰, 약 **$0.23**(run당 약 $0.08). 벽시계 약 2.6분이다.

### 결론

- `60fe776`으로 기본 설정만으로 B2(override 사용)와 같은 카탈로그가 나온다. lit 5.7/8, 42건 36.0으로 0.8.2(4.3, 35.0)보다
  높다. `sensitivity.yaml`에 `products.product_name: categorical`을 적을 필요가 이 픽스처에서는 없어졌다.
- 남은 손실은 고객 이름 3건뿐이다. `customers.name`이 `sensitive`로 남는 것은 의도한 동작이고, 이 3건은 표본 없이는
  풀 수 없는 비용으로 남는다.
