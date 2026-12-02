# Vigil `events` 컬럼과 OCSF 필드

Vigil의 `events`는 OCSF를 구현하지 않는다. 탐지 룰에 필요한 컬럼만 평평하게 둔다. 아래 표는 나중에
OCSF(API Activity, class 6003)로 옮길 때 어느 필드에 해당하는지 적은 것이다.

| `events` 컬럼 | 타입 | CloudTrail 원본 | OCSF 필드 |
|---|---|---|---|
| `event_id` | varchar | `eventID` | `metadata.uid` |
| `event_time` | timestamp (UTC) | `eventTime` | `time` |
| `source` | varchar | 상수 `cloudtrail` | `metadata.product.name` |
| `service` | varchar | `eventSource` | `api.service.name` |
| `action` | varchar | `eventName` | `api.operation` |
| `actor_type` | varchar | `userIdentity.type` | `actor.user.type` |
| `actor_id` | varchar | `userIdentity.arn` | `actor.user.uid` |
| `src_ip` | varchar | `sourceIPAddress` | `src_endpoint.ip` |
| `region` | varchar | `awsRegion` | `cloud.region` |
| `outcome` | varchar | `errorCode`가 있으면 `failure`. 로그인 계열은 `responseElements.ConsoleLogin`, `SwitchRole`, `CheckMfa`가 `Failure`일 때도 `failure`. 나머지는 `success` | `status` |
| `mfa_used` | boolean | `additionalEventData.MFAUsed`(`Yes`/`No`), 없으면 `userIdentity.sessionContext.attributes.mfaAuthenticated`(`true`/`false`). 둘 다 없으면 NULL | `actor.session.is_mfa` |
| `resource` | varchar | `requestParameters`의 `bucketName`, `userName`, `name` 중 처음 있는 값 | `resources[].name` |
| `raw` | varchar (JSON) | 이벤트 전체 | `raw_data` |

OCSF 필드명은 https://schema.ocsf.io/ 의 API Activity 클래스 기준이다.

## clawscan GuardEvent

`vigil unpack --format clawscan <events.jsonl> --out <events.parquet>`는 clawscan이 실행마다 쓰는
`events.jsonl`(한 줄에 GuardEvent 하나)을 위 `events` 컬럼에 그대로 넣은 Parquet을 쓴다. 스키마는
바꾸지 않는다. 표에 없는 GuardEvent 필드(`session_key`, `run_id`, `executable` 등)는 `raw`에 남고, 룰은
`json_extract_string(raw, '$.session_key')`처럼 읽는다. 시작용 룰은 패키지 안
`vigil/reference/clawscan-rules/`에 있다.

| `events` 컬럼 | GuardEvent 필드 |
|---|---|
| `event_id` | `id` (필수) |
| `event_time` | `observed_at` (필수, 시간대 오프셋이 있는 ISO 8601). UTC로 바꾼 뒤 시간대 없는 timestamp로 저장 |
| `source` | 상수 `clawscan` |
| `service` | 상수 `clawscan` |
| `action` | `action` (필수, 예: `secret.read`, `exec.spawn`) |
| `actor_type` | 상수 `agent`. GuardEvent 값과 상관없이 항상 `agent`라서 사람과 에이전트를 가르는 데 쓸 수 없다. `agent_id`가 없는 이벤트도 `agent`다 |
| `actor_id` | `agent_id` |
| `src_ip` | NULL |
| `region` | NULL |
| `outcome` | `decision` (예: `allow`, `deny`) |
| `mfa_used` | NULL |
| `resource` | `target` |
| `raw` | 원본 JSON 줄 전체(앞뒤 공백만 뺌) |

빈 줄은 건너뛴다. JSON이 아니거나 필수 필드가 없거나, `observed_at`을 읽을 수 없거나 UTC로 바꿀 수 없거나,
문자열 필드에 짝 없는 서로게이트(`"\ud800"`)가 있는 줄이 있으면 줄 번호를
알리고 멈춘다. GuardEvent에는 명령줄이나 경로 같은 비밀이 들어 있을 수 있어서 오류 메시지에 줄 내용은
넣지 않는다.
