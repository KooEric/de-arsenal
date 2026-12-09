"""Cloudflare AI Gateway — Augur의 LLM 호출만 게이트웨이를 거치게 한다.

fons·libra·censor·arche는 결정적 도구라 LLM을 부르지 않는다. 게이트웨이는 LLM을 부르는
Augur 옆에만 둔다: 요청마다 비용·지연·성공 여부가 게이트웨이 로그에 남고, 그 로그를
`augur scorecard`가 eval 결과(정확도)·fons 감사 기록(안전)과 합친다.

설정은 환경변수(또는 `--gateway`)로만 받는다. 비밀은 코드·YAML·레포에 두지 않는다.

  AUGUR_AI_GATEWAY            <account_id>/<gateway_id> 또는
                              https://gateway.ai.cloudflare.com/v1/<account_id>/<gateway_id>
  CF_AIG_TOKEN                인증 게이트웨이 토큰(cf-aig-authorization).
                              새 게이트웨이는 인증이 기본이다.
  AUGUR_GATEWAY_LOG_PAYLOAD   1이면 프롬프트·응답 본문도 게이트웨이 로그에 남긴다.
                              기본은 0: 토큰·비용·지연 같은 메타데이터만 남긴다(스키마·질문이
                              Cloudflare 로그에 쌓이지 않게).
  AUGUR_GATEWAY_CACHE         1이면 게이트웨이 캐시를 쓴다. 기본은 0: eval이 캐시 적중으로
                              지연·비용을 실제보다 좋게 재지 않게.

게이트웨이가 공급자 키를 들고 있으면(BYOK·Unified Billing) ANTHROPIC_API_KEY /
OPENAI_API_KEY 없이도 호출된다. 키가 있으면 그대로 공급자에게 전달된다.
"""

import contextlib
import contextvars
import json
import os
import re
import typing as t
from collections.abc import Generator
from dataclasses import dataclass, field

from arsenal_core.errors import FatalError

GATEWAY_ENV = "AUGUR_AI_GATEWAY"
TOKEN_ENV = "CF_AIG_TOKEN"
LOG_PAYLOAD_ENV = "AUGUR_GATEWAY_LOG_PAYLOAD"
CACHE_ENV = "AUGUR_GATEWAY_CACHE"
GATEWAY_HOST = "https://gateway.ai.cloudflare.com/v1"
LOG_ID_HEADER = "cf-aig-log-id"
# 게이트웨이는 요청당 메타데이터 5개까지 저장한다.
MAX_METADATA_ENTRIES = 5
APP_TAG = "augur"

_ID = r"[A-Za-z0-9_-]+"
_SHORT = re.compile(rf"^({_ID})/({_ID})$")
_URL = re.compile(rf"^https://gateway\.ai\.cloudflare\.com/v1/({_ID})/({_ID})/?$")
_TRUE = {"1", "true", "yes", "on"}

# eval이 케이스마다 run_id·case_id를 붙인다. Provider 프로토콜을 바꾸지 않으려고 contextvar.
_TAGS: contextvars.ContextVar[dict[str, str]] = contextvars.ContextVar("augur_gateway_tags")


@dataclass(frozen=True)
class Gateway:
    account_id: str
    gateway_id: str
    token: str = field(default="", repr=False)
    log_payload: bool = False
    cache: bool = False

    @property
    def base_url(self) -> str:
        return f"{GATEWAY_HOST}/{self.account_id}/{self.gateway_id}"

    def anthropic_url(self) -> str:
        return f"{self.base_url}/anthropic/v1/messages"

    def openai_url(self) -> str:
        return f"{self.base_url}/openai/chat/completions"

    def compat_url(self) -> str:
        """OpenAI 호환 통합 경로. Workers AI 모델은 `workers-ai/@cf/...`로 여기서 부른다."""
        return f"{self.base_url}/compat/chat/completions"

    def headers(self) -> dict[str, str]:
        h = {
            "cf-aig-metadata": json.dumps(current_tags(), separators=(",", ":")),
            "cf-aig-collect-log-payload": "true" if self.log_payload else "false",
        }
        if not self.cache:
            h["cf-aig-skip-cache"] = "true"
        if self.token:
            h["cf-aig-authorization"] = f"Bearer {self.token}"
        return h


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in _TRUE


def parse_gateway(value: str) -> tuple[str, str]:
    """'<account>/<gateway>' 또는 게이트웨이 URL → (account_id, gateway_id)."""
    v = value.strip()
    m = _SHORT.match(v) or _URL.match(v)
    if not m:
        raise FatalError(
            f"{GATEWAY_ENV} must be <account_id>/<gateway_id> or "
            f"{GATEWAY_HOST}/<account_id>/<gateway_id>, got {value!r}"
        )
    return m.group(1), m.group(2)


def gateway_from_env(value: str | None = None) -> Gateway | None:
    """value(`--gateway`)가 우선, 없으면 AUGUR_AI_GATEWAY. 둘 다 없으면 None(직접 호출)."""
    raw = value if value is not None else os.environ.get(GATEWAY_ENV, "")
    if not raw.strip():
        return None
    account_id, gateway_id = parse_gateway(raw)
    return Gateway(
        account_id,
        gateway_id,
        token=os.environ.get(TOKEN_ENV, "").strip(),
        log_payload=_flag(LOG_PAYLOAD_ENV),
        cache=_flag(CACHE_ENV),
    )


def current_tags() -> dict[str, str]:
    return {"app": APP_TAG, **_TAGS.get({})}


@contextlib.contextmanager
def tagged(**tags: str) -> Generator[None, None, None]:
    """이 블록 안의 게이트웨이 요청에 메타데이터를 붙인다(app 포함 최대 5개)."""
    merged = {**_TAGS.get({}), **{k: v for k, v in tags.items() if v}}
    if len(merged) + 1 > MAX_METADATA_ENTRIES:
        raise FatalError(f"AI Gateway keeps at most {MAX_METADATA_ENTRIES} metadata entries")
    token = _TAGS.set(merged)
    try:
        yield
    finally:
        _TAGS.reset(token)


def parse_metadata(raw: t.Any) -> dict[str, str]:
    """게이트웨이 로그의 metadata(JSON 문자열 또는 객체) → dict. 못 읽으면 빈 dict."""
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in t.cast(dict[str, t.Any], raw).items()}
    if not isinstance(raw, str) or not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in t.cast(dict[str, t.Any], data).items()}
