"""LLM 제공자 — SDK 없이 httpx. 에러는 arsenal_core 분류 체계로 변환한다.

429/5xx → RetryableError(with_retry가 backoff), 401 → AuthExpiredError, 그 외 4xx →
FatalError. 키는 생성자 인자(augur.keys가 환경변수→설정 파일→프롬프트로 해결) 또는
환경변수(ANTHROPIC_API_KEY / OPENAI_API_KEY). repr·로그·trace에 키 출력 금지.
LocalProvider는 키 없이 내 컴퓨터의 OpenAI 호환 서버를 쓴다.
FakeProvider는 테스트·eval 재현용 — 질문→응답 사전을 그대로 돌려준다.
"""

import os
import typing as t
from dataclasses import dataclass, field

import httpx

from arsenal_core.errors import FatalError, RetryableError, classify_http_status
from arsenal_core.retry import with_retry
from augur.gateway import LOG_ID_HEADER, Gateway

DEFAULT_TIMEOUT_SECONDS = 60.0
DEFAULT_MAX_TOKENS = 1024
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
OPENAI_BASE_URL = "https://api.openai.com/v1"
OPENAI_URL = f"{OPENAI_BASE_URL}/chat/completions"
# OpenAI SDK와 같은 관례: 이 환경변수로 OpenAI 호환 API(Gemini, Groq, OpenRouter, 로컬 서버)를 쓴다.
OPENAI_BASE_URL_ENV = "OPENAI_BASE_URL"
LOCAL_BASE_URL = "http://localhost:8000/v1"
LOCAL_BASE_URL_ENV = "AUGUR_LOCAL_BASE_URL"
LOCAL_API_KEY_ENV = "AUGUR_LOCAL_API_KEY"
LOCAL_TIMEOUT_ENV = "AUGUR_LOCAL_TIMEOUT"
LOCAL_TIMEOUT_SECONDS = 600.0  # 로컬 모델은 프롬프트 처리(prefill)가 느리다
# Workers AI는 Cloudflare API 토큰(Workers AI Read)을 쓴다. augur auth의 공급자 키가 아니다.
WORKERS_AI_TOKEN_ENVS = ("CF_WORKERS_AI_TOKEN", "CLOUDFLARE_API_TOKEN")
WORKERS_AI_DEFAULT_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
KEYLESS_PROVIDERS = frozenset({"local", "workers-ai"})


def openai_chat_url() -> str:
    base = os.environ.get(OPENAI_BASE_URL_ENV) or OPENAI_BASE_URL
    return f"{base.rstrip('/')}/chat/completions"


@dataclass(frozen=True)
class Completion:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    gateway_log_id: str = ""  # Cloudflare AI Gateway를 거쳤으면 그 로그 id


class Provider(t.Protocol):
    @property
    def name(self) -> str: ...

    def complete(self, system: str, user: str) -> Completion: ...


def _raise_for_status(resp: httpx.Response) -> None:
    err = classify_http_status(resp.status_code)
    if err is None:
        return
    body = resp.text[:300]
    raise err(f"{resp.request.method} {resp.request.url.host}: {resp.status_code} {body}")


def _env(key: str) -> str:
    val = os.environ.get(key)
    if not val:
        raise FatalError(f"{key} is not set")
    return val


def _provider_key(api_key: str, env_key: str, gateway: Gateway | None) -> str:
    """게이트웨이를 거치면 키가 없어도 된다(게이트웨이가 BYOK·Unified Billing으로 넣는다)."""
    if api_key:
        return api_key
    if gateway is not None:
        return os.environ.get(env_key, "")
    return _env(env_key)


@dataclass(frozen=True)
class AnthropicProvider:
    model: str = "claude-sonnet-5-5"
    api_key: str = field(default="", repr=False)  # 비어 있으면 환경변수에서 읽는다
    name: str = "anthropic"
    gateway: Gateway | None = None

    def complete(self, system: str, user: str) -> Completion:
        api_key = _provider_key(self.api_key, "ANTHROPIC_API_KEY", self.gateway)
        url = self.gateway.anthropic_url() if self.gateway else ANTHROPIC_URL

        def call() -> Completion:
            headers = {
                "anthropic-version": ANTHROPIC_VERSION,
                "content-type": "application/json",
            }
            if api_key:
                headers["x-api-key"] = api_key
            if self.gateway:
                headers.update(self.gateway.headers())
            try:
                resp = httpx.post(
                    url,
                    headers=headers,
                    json={
                        "model": self.model,
                        "max_tokens": DEFAULT_MAX_TOKENS,
                        # temperature 없음: Claude 5.x 모델은 이 파라미터를 400으로 거부한다.
                        "system": system,
                        "messages": [{"role": "user", "content": user}],
                    },
                    timeout=DEFAULT_TIMEOUT_SECONDS,
                )
            except httpx.TransportError as e:
                raise RetryableError(f"anthropic transport error: {e}") from e
            _raise_for_status(resp)
            data = t.cast(dict[str, t.Any], resp.json())
            text = "".join(
                b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"
            )
            usage = data.get("usage", {})
            return Completion(
                text,
                str(data.get("model", self.model)),
                int(usage.get("input_tokens", 0)),
                int(usage.get("output_tokens", 0)),
                resp.headers.get(LOG_ID_HEADER, ""),
            )

        return with_retry(call)


# temperature 0을 거부한 모델(추론 모델) — 프로세스 안에서 기억해 두고 다음 호출부터 빼고 보낸다.
# 키는 "<label>:<model>"이라 OpenAI 호환 API·로컬 서버의 같은 이름 모델과 섞이지 않는다.
_TEMPERATURE_REJECTED: set[str] = set()


def forget_temperature_rejections() -> None:
    """기억한 거부 모델을 비운다(테스트용)."""
    _TEMPERATURE_REJECTED.clear()


def _rejects_temperature(resp: httpx.Response) -> bool:
    """400 본문이 temperature 값을 거부한다고 말하는가. 다른 400은 그대로 FatalError로 간다."""
    if resp.status_code != 400:
        return False
    try:
        err = t.cast(dict[str, t.Any], resp.json()).get("error")
    except ValueError:
        return False
    if not isinstance(err, dict):
        return False
    err = t.cast(dict[str, t.Any], err)
    return err.get("param") == "temperature" or "'temperature'" in str(err.get("message", ""))


def _chat_completion(
    url: str,
    headers: dict[str, str],
    model: str,
    system: str,
    user: str,
    *,
    timeout: float,
    label: str,
    max_tokens: int | None = None,
) -> Completion:
    """OpenAI Chat Completions 형식 — OpenAI, 호환 API, 로컬 서버가 공유한다.

    max_tokens는 로컬 서버에만 보낸다. OpenAI의 추론 모델(o 계열 등)은 max_tokens를
    거부하므로 openai provider의 요청 본문은 0.8.0과 같게 둔다.

    temperature는 재현성을 위해 0을 보내되, 모델이 400으로 거부하면(gpt-6 계열 등 추론 모델)
    빼고 한 번 다시 보내고 그 모델을 기억한다. 다음 호출부터는 처음부터 빼므로 지연 측정에
    거부된 호출이 섞이는 건 프로세스당 첫 호출 한 번뿐이다.
    """
    body: dict[str, t.Any] = {
        "model": model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    if max_tokens is not None:
        body["max_tokens"] = max_tokens

    memory_key = f"{label}:{model}"
    without_temperature = {k: v for k, v in body.items() if k != "temperature"}

    def post(payload: dict[str, t.Any]) -> httpx.Response:
        try:
            return httpx.post(url, headers=headers, json=payload, timeout=timeout)
        except httpx.TransportError as e:
            raise RetryableError(f"{label} transport error: {e}") from e

    def call() -> Completion:
        if memory_key in _TEMPERATURE_REJECTED:
            resp = post(without_temperature)
        else:
            resp = post(body)
            if _rejects_temperature(resp):
                _TEMPERATURE_REJECTED.add(memory_key)
                resp = post(without_temperature)
        _raise_for_status(resp)
        data = t.cast(dict[str, t.Any], resp.json())
        text = str(data["choices"][0]["message"]["content"])
        usage = t.cast(dict[str, t.Any], data.get("usage") or {})
        return Completion(
            text,
            str(data.get("model", model)),
            int(usage.get("prompt_tokens", 0)),
            int(usage.get("completion_tokens", 0)),
            resp.headers.get(LOG_ID_HEADER, ""),
        )

    return with_retry(call)


@dataclass(frozen=True)
class OpenAIProvider:
    model: str = "gpt-4o-mini"
    api_key: str = field(default="", repr=False)  # 비어 있으면 환경변수에서 읽는다
    name: str = "openai"
    gateway: Gateway | None = None

    def complete(self, system: str, user: str) -> Completion:
        api_key = _provider_key(self.api_key, "OPENAI_API_KEY", self.gateway)
        headers = {"authorization": f"Bearer {api_key}"} if api_key else {}
        if self.gateway:
            headers.update(self.gateway.headers())
        return _chat_completion(
            self.gateway.openai_url() if self.gateway else openai_chat_url(),
            headers,
            self.model,
            system,
            user,
            timeout=DEFAULT_TIMEOUT_SECONDS,
            label="openai",
        )


@dataclass(frozen=True)
class LocalProvider:
    """내 컴퓨터의 OpenAI 호환 서버(rapid-mlx, mlx_lm.server, Ollama, LM Studio).

    키는 선택(AUGUR_LOCAL_API_KEY), 주소는 AUGUR_LOCAL_BASE_URL. 로컬 모델은 첫 토큰이
    느리므로 타임아웃을 길게 잡고 AUGUR_LOCAL_TIMEOUT으로 바꾼다. name에 모델을 넣어
    `augur report`에서 로컬 모델끼리도 구분되게 한다.
    """

    model: str

    @property
    def name(self) -> str:
        return f"local:{self.model}"

    def base_url(self) -> str:
        return (os.environ.get(LOCAL_BASE_URL_ENV) or LOCAL_BASE_URL).rstrip("/")

    def timeout_seconds(self) -> float:
        raw = os.environ.get(LOCAL_TIMEOUT_ENV)
        if not raw:
            return LOCAL_TIMEOUT_SECONDS
        try:
            value = float(raw)
        except ValueError as e:
            raise FatalError(f"{LOCAL_TIMEOUT_ENV} must be seconds, got {raw!r}") from e
        if value <= 0:
            raise FatalError(f"{LOCAL_TIMEOUT_ENV} must be positive, got {raw!r}")
        return value

    def complete(self, system: str, user: str) -> Completion:
        api_key = os.environ.get(LOCAL_API_KEY_ENV)
        headers = {"authorization": f"Bearer {api_key}"} if api_key else {}
        return _chat_completion(
            f"{self.base_url()}/chat/completions",
            headers,
            self.model,
            system,
            user,
            timeout=self.timeout_seconds(),
            label="local",
            max_tokens=DEFAULT_MAX_TOKENS,  # 상한이 없으면 서버 기본값까지 생성이 폭주한다
        )


@dataclass(frozen=True)
class WorkersAIProvider:
    """Cloudflare Workers AI 모델 — AI Gateway의 OpenAI 호환 경로(`/compat`)로만 부른다.

    토큰은 CF_WORKERS_AI_TOKEN, 없으면 CLOUDFLARE_API_TOKEN(Account > Workers AI > Read 권한).
    name에 모델을 넣어 `augur report`에서 Claude·GPT와 나란히 구분되게 한다.
    """

    gateway: Gateway
    model: str = WORKERS_AI_DEFAULT_MODEL

    @property
    def name(self) -> str:
        return f"workers-ai:{self.model.rsplit('/', 1)[-1]}"

    def gateway_model(self) -> str:
        return self.model if self.model.startswith("workers-ai/") else f"workers-ai/{self.model}"

    def complete(self, system: str, user: str) -> Completion:
        token = next((os.environ[k] for k in WORKERS_AI_TOKEN_ENVS if os.environ.get(k)), "")
        if not token:
            raise FatalError(
                "workers-ai needs a Cloudflare API token with Workers AI Read: "
                "set CF_WORKERS_AI_TOKEN or CLOUDFLARE_API_TOKEN"
            )
        headers = {"authorization": f"Bearer {token}", **self.gateway.headers()}
        return _chat_completion(
            self.gateway.compat_url(),
            headers,
            self.gateway_model(),
            system,
            user,
            timeout=DEFAULT_TIMEOUT_SECONDS,
            label="workers-ai",
            max_tokens=DEFAULT_MAX_TOKENS,  # Workers AI의 기본 상한은 짧아 SQL이 잘릴 수 있다
        )


@dataclass(frozen=True)
class FakeProvider:
    """user 프롬프트에 포함된 키(질문 문자열)로 응답을 고른다. 없으면 default."""

    responses: dict[str, str]
    default: str = "SELECT 1"
    name: str = "fake"

    def complete(self, system: str, user: str) -> Completion:
        for key, text in self.responses.items():
            if key in user:
                return Completion(text, "fake", len(user) // 4, len(text) // 4)
        return Completion(self.default, "fake", len(user) // 4, 1)


def needs_api_key(name: str) -> bool:
    return name not in KEYLESS_PROVIDERS


def provider_from_name(
    name: str, model: str | None = None, api_key: str = "", gateway: Gateway | None = None
) -> Provider:
    """api_key가 비어 있으면 호출 시점에 환경변수에서 읽는다. CLI는 augur.keys로 먼저 해결한다.

    gateway는 anthropic·openai만 거친다. 로컬 모델은 내 컴퓨터 밖으로 나가지 않는 게 목적이라
    게이트웨이와 함께 쓰면 에러로 알린다.
    """
    if name == "local":
        if not model:
            raise FatalError("local provider needs --model (the id your local server serves)")
        if gateway is not None:
            raise FatalError("the local provider does not go through AI Gateway; unset it")
        return LocalProvider(model=model)
    if name == "workers-ai":
        if gateway is None:
            raise FatalError(
                "workers-ai goes through Cloudflare AI Gateway: set AUGUR_AI_GATEWAY or --gateway"
            )
        return WorkersAIProvider(gateway=gateway, model=model or WORKERS_AI_DEFAULT_MODEL)
    if name == "anthropic":
        return AnthropicProvider(
            model=model or AnthropicProvider.model, api_key=api_key, gateway=gateway
        )
    if name == "openai":
        return OpenAIProvider(model=model or OpenAIProvider.model, api_key=api_key, gateway=gateway)
    raise FatalError(f"unknown provider: {name!r} (anthropic | openai | local | workers-ai)")
