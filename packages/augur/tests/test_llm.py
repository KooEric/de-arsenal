"""프로바이더 HTTP 계층 — 응답 파싱은 공식 스키마 기준, 에러는 arsenal_core 분류로."""

import json
import typing as t

import httpx
import pytest
import respx
from httpx import Response

from arsenal_core.errors import AuthExpiredError, FatalError
from augur import llm
from augur.llm import (
    ANTHROPIC_URL,
    DEFAULT_MAX_TOKENS,
    LOCAL_BASE_URL,
    LOCAL_TIMEOUT_SECONDS,
    OPENAI_URL,
    AnthropicProvider,
    LocalProvider,
    OpenAIProvider,
    needs_api_key,
    openai_chat_url,
    provider_from_name,
)

ANTHROPIC_OK = {
    "id": "msg_1",
    "type": "message",
    "role": "assistant",
    "model": "claude-sonnet-5-5",
    "content": [{"type": "text", "text": "SELECT 1"}],
    "stop_reason": "end_turn",
    "usage": {"input_tokens": 12, "output_tokens": 3},
}
OPENAI_OK = {
    "id": "chatcmpl-1",
    "model": "gpt-4o-mini-2024-07-18",
    "choices": [{"index": 0, "message": {"role": "assistant", "content": "SELECT 2"}}],
    "usage": {"prompt_tokens": 20, "completion_tokens": 4},
}


@pytest.fixture
def keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-anthropic-key")
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")


@respx.mock
def test_anthropic_parses_messages_response(keys: None) -> None:
    route = respx.post(ANTHROPIC_URL).mock(return_value=Response(200, json=ANTHROPIC_OK))
    c = AnthropicProvider().complete("sys", "user")
    assert (c.text, c.model) == ("SELECT 1", "claude-sonnet-5-5")
    assert (c.input_tokens, c.output_tokens) == (12, 3)
    req = t.cast(httpx.Request, route.calls[0].request)  # pyright: ignore[reportUnknownMemberType]
    body = json.loads(req.content)
    assert req.headers["x-api-key"] == "test-anthropic-key"
    assert req.headers["anthropic-version"] == "2023-06-01"
    assert body["system"] == "sys" and body["messages"] == [{"role": "user", "content": "user"}]
    assert body["model"] == "claude-sonnet-5-5"
    assert "temperature" not in body  # Claude 5.x는 temperature를 400으로 거부한다


@respx.mock
def test_openai_parses_chat_completion(keys: None) -> None:
    route = respx.post(OPENAI_URL).mock(return_value=Response(200, json=OPENAI_OK))
    c = OpenAIProvider().complete("sys", "user")
    assert (c.text, c.input_tokens, c.output_tokens) == ("SELECT 2", 20, 4)
    req = t.cast(httpx.Request, route.calls[0].request)  # pyright: ignore[reportUnknownMemberType]
    assert req.headers["authorization"] == "Bearer test-openai-key"
    assert json.loads(req.content)["messages"][0] == {"role": "system", "content": "sys"}


@respx.mock
def test_4xx_is_fatal_and_not_retried(keys: None) -> None:
    route = respx.post(ANTHROPIC_URL).mock(
        return_value=Response(400, json={"error": {"message": "bad request"}})
    )
    with pytest.raises(FatalError, match="400"):
        AnthropicProvider().complete("s", "u")
    assert route.call_count == 1


@respx.mock
def test_401_raises_auth_expired_without_retry(keys: None) -> None:
    route = respx.post(OPENAI_URL).mock(return_value=Response(401, text="unauthorized"))
    with pytest.raises(AuthExpiredError):
        OpenAIProvider().complete("s", "u")
    assert route.call_count == 1


@respx.mock
def test_openai_base_url_env_targets_compatible_api(
    keys: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OPENAI_BASE_URL로 OpenAI 호환 API(예: Gemini)를 쓴다. 뒤 슬래시는 무시한다."""
    monkeypatch.setenv("OPENAI_BASE_URL", "https://compat.test/v1beta/openai/")
    route = respx.post("https://compat.test/v1beta/openai/chat/completions").mock(
        return_value=Response(200, json=OPENAI_OK)
    )
    c = OpenAIProvider(model="gemini-flash-latest").complete("sys", "user")
    assert c.text == "SELECT 2"
    assert route.called


@respx.mock
def test_openai_request_has_no_max_tokens(keys: None) -> None:
    """OpenAI 추론 모델은 max_tokens를 400으로 거부한다 — 로컬 전용 상한이 새지 않아야 한다."""
    route = respx.post(OPENAI_URL).mock(return_value=Response(200, json=OPENAI_OK))
    OpenAIProvider().complete("sys", "user")
    body = json.loads(t.cast(httpx.Request, route.calls[0].request).content)  # pyright: ignore[reportUnknownMemberType]
    assert "max_tokens" not in body


TEMPERATURE_REJECTED = {
    "error": {
        "message": "Unsupported value: 'temperature' does not support 0 with this model. "
        "Only the default (1) value is supported.",
        "type": "invalid_request_error",
        "param": "temperature",
        "code": "unsupported_value",
    }
}


@pytest.fixture
def fresh_temperature_memory() -> t.Iterator[None]:
    llm.forget_temperature_rejections()
    yield
    llm.forget_temperature_rejections()


def _bodies(route: respx.Route) -> list[dict[str, t.Any]]:
    calls = t.cast(list[t.Any], route.calls)  # pyright: ignore[reportUnknownMemberType]
    return [json.loads(t.cast(httpx.Request, c.request).content) for c in calls]


@respx.mock
def test_openai_sends_temperature_zero_by_default(
    keys: None, fresh_temperature_memory: None
) -> None:
    """gpt-4o-mini 같은 모델은 temperature 0을 받는다 — eval 재현성을 위해 유지한다."""
    route = respx.post(OPENAI_URL).mock(return_value=Response(200, json=OPENAI_OK))
    OpenAIProvider().complete("sys", "user")
    assert _bodies(route)[0]["temperature"] == 0


@respx.mock
def test_openai_resends_without_temperature_when_model_rejects_it(
    keys: None, fresh_temperature_memory: None
) -> None:
    """추론 모델(gpt-6 계열 등)은 temperature 0을 400으로 거부한다 → 빼고 한 번 다시 보낸다."""
    route = respx.post(OPENAI_URL).mock(
        side_effect=[Response(400, json=TEMPERATURE_REJECTED), Response(200, json=OPENAI_OK)]
    )
    c = OpenAIProvider(model="gpt-6.2-sol").complete("sys", "user")
    assert c.text == "SELECT 2"
    bodies = _bodies(route)
    assert len(bodies) == 2
    assert bodies[0]["temperature"] == 0
    assert "temperature" not in bodies[1]


@respx.mock
def test_openai_remembers_rejection_so_later_calls_skip_the_failed_attempt(
    keys: None, fresh_temperature_memory: None
) -> None:
    """한 번 거부한 모델은 다음부터 temperature 없이 바로 보낸다 — 지연 측정에 헛호출이 없다."""
    route = respx.post(OPENAI_URL).mock(
        side_effect=[
            Response(400, json=TEMPERATURE_REJECTED),
            Response(200, json=OPENAI_OK),
            Response(200, json=OPENAI_OK),
            Response(200, json=OPENAI_OK),
        ]
    )
    OpenAIProvider(model="gpt-6.2-sol").complete("sys", "user")
    OpenAIProvider(model="gpt-6.2-sol").complete("sys", "user")
    OpenAIProvider(model="gpt-4o-mini").complete("sys", "user")
    bodies = _bodies(route)
    assert len(bodies) == 4
    assert "temperature" not in bodies[2]
    assert bodies[3]["temperature"] == 0  # 다른 모델은 영향 없음


@respx.mock
def test_openai_other_400_is_still_fatal_without_resend(
    keys: None, fresh_temperature_memory: None
) -> None:
    route = respx.post(OPENAI_URL).mock(
        return_value=Response(400, json={"error": {"message": "bad request", "param": "messages"}})
    )
    with pytest.raises(FatalError, match="400"):
        OpenAIProvider(model="gpt-6.2-sol").complete("s", "u")
    assert route.call_count == 1


def test_openai_url_defaults_to_openai(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    assert openai_chat_url() == OPENAI_URL


def test_missing_api_key_is_fatal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(FatalError, match="ANTHROPIC_API_KEY"):
        AnthropicProvider().complete("s", "u")


def test_provider_from_name() -> None:
    assert provider_from_name("anthropic", "m").name == "anthropic"
    assert provider_from_name("openai").name == "openai"
    with pytest.raises(FatalError, match="unknown provider"):
        provider_from_name("gemini")


# --- local: OpenAI 호환 로컬 서버(rapid-mlx, mlx_lm.server, Ollama, LM Studio) ---


@pytest.fixture
def no_local_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("AUGUR_LOCAL_BASE_URL", "AUGUR_LOCAL_API_KEY", "AUGUR_LOCAL_TIMEOUT"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


@respx.mock
def test_local_needs_no_api_key_and_hits_default_url(no_local_env: None) -> None:
    route = respx.post(f"{LOCAL_BASE_URL}/chat/completions").mock(
        return_value=Response(200, json=OPENAI_OK)
    )
    c = LocalProvider(model="qwen3-coder").complete("sys", "user")
    assert (c.text, c.input_tokens, c.output_tokens) == ("SELECT 2", 20, 4)
    req = t.cast(httpx.Request, route.calls[0].request)  # pyright: ignore[reportUnknownMemberType]
    assert "authorization" not in req.headers
    body = json.loads(req.content)
    assert body["model"] == "qwen3-coder" and body["temperature"] == 0
    # 상한이 없으면 로컬 서버 기본값(수만 토큰)까지 생성이 폭주한다
    assert body["max_tokens"] == DEFAULT_MAX_TOKENS


@respx.mock
def test_local_base_url_and_key_from_env(
    no_local_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AUGUR_LOCAL_BASE_URL", "http://127.0.0.1:11434/v1/")
    monkeypatch.setenv("AUGUR_LOCAL_API_KEY", "local-secret")
    route = respx.post("http://127.0.0.1:11434/v1/chat/completions").mock(
        return_value=Response(200, json=OPENAI_OK)
    )
    LocalProvider(model="m").complete("s", "u")
    req = t.cast(httpx.Request, route.calls[0].request)  # pyright: ignore[reportUnknownMemberType]
    assert req.headers["authorization"] == "Bearer local-secret"


def test_local_timeout_env(no_local_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    assert LocalProvider(model="m").timeout_seconds() == LOCAL_TIMEOUT_SECONDS
    monkeypatch.setenv("AUGUR_LOCAL_TIMEOUT", "42")
    assert LocalProvider(model="m").timeout_seconds() == 42.0
    monkeypatch.setenv("AUGUR_LOCAL_TIMEOUT", "soon")
    with pytest.raises(FatalError, match="AUGUR_LOCAL_TIMEOUT"):
        LocalProvider(model="m").timeout_seconds()


def test_local_name_carries_model_so_reports_split_by_model() -> None:
    assert LocalProvider(model="qwen3-coder").name == "local:qwen3-coder"


def test_local_provider_requires_model() -> None:
    assert provider_from_name("local", "m").name == "local:m"
    with pytest.raises(FatalError, match="--model"):
        provider_from_name("local")


def test_needs_api_key() -> None:
    assert needs_api_key("anthropic") and needs_api_key("openai")
    assert not needs_api_key("local")
