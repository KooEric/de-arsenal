"""Cloudflare AI Gateway 경유 — 켜지 않으면 기존 직접 호출 그대로, 켜면 주소와 헤더만 바뀐다."""

import json
import typing as t

import httpx
import pytest
import respx
from httpx import Response

from arsenal_core.errors import FatalError
from augur.gateway import (
    Gateway,
    current_tags,
    gateway_from_env,
    parse_gateway,
    parse_metadata,
    tagged,
)
from augur.llm import (
    ANTHROPIC_URL,
    AnthropicProvider,
    OpenAIProvider,
    provider_from_name,
)

GW = "https://gateway.ai.cloudflare.com/v1/acc123/evals"
ANTHROPIC_OK = {
    "model": "claude-sonnet-5-5",
    "content": [{"type": "text", "text": "SELECT 1"}],
    "usage": {"input_tokens": 10, "output_tokens": 2},
}
OPENAI_OK = {
    "model": "gpt-4o-mini",
    "choices": [{"message": {"content": "SELECT 2"}}],
    "usage": {"prompt_tokens": 7, "completion_tokens": 1},
}


def _req(route: respx.Route) -> httpx.Request:
    return t.cast(httpx.Request, route.calls[0].request)  # pyright: ignore[reportUnknownMemberType]


@pytest.mark.parametrize("value", ["acc123/evals", GW, GW + "/"])
def test_parse_gateway_accepts_short_form_and_url(value: str) -> None:
    assert parse_gateway(value) == ("acc123", "evals")


@pytest.mark.parametrize("value", ["acc123", "a/b/c", "https://example.com/v1/a/b", "acc 1/evals"])
def test_parse_gateway_rejects_other_shapes(value: str) -> None:
    with pytest.raises(FatalError, match="AUGUR_AI_GATEWAY"):
        parse_gateway(value)


def test_no_gateway_unless_configured() -> None:
    assert gateway_from_env() is None
    assert gateway_from_env("") is None


def test_gateway_from_env_reads_token_and_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUGUR_AI_GATEWAY", "acc123/evals")
    monkeypatch.setenv("CF_AIG_TOKEN", "cf-secret")
    gw = gateway_from_env()
    assert gw == Gateway("acc123", "evals", token="cf-secret")
    assert "cf-secret" not in repr(gw)
    assert gateway_from_env("other/gw") == Gateway("other", "gw", token="cf-secret")


def test_headers_default_to_metadata_only_and_no_cache() -> None:
    h = Gateway("a", "g", token="tok").headers()
    assert h["cf-aig-authorization"] == "Bearer tok"
    assert h["cf-aig-collect-log-payload"] == "false"
    assert h["cf-aig-skip-cache"] == "true"
    assert json.loads(h["cf-aig-metadata"]) == {"app": "augur"}
    h = Gateway("a", "g", log_payload=True, cache=True).headers()
    assert "cf-aig-authorization" not in h and "cf-aig-skip-cache" not in h
    assert h["cf-aig-collect-log-payload"] == "true"


def test_tags_nest_and_reset() -> None:
    with tagged(run_id="r1"):
        with tagged(case_id="c1"):
            assert current_tags() == {"app": "augur", "run_id": "r1", "case_id": "c1"}
        assert current_tags() == {"app": "augur", "run_id": "r1"}
    assert current_tags() == {"app": "augur"}


def test_tags_respect_gateway_limit() -> None:
    with pytest.raises(FatalError, match="at most 5"), tagged(a="1", b="2", c="3", d="4", e="5"):
        pass


def test_parse_metadata_handles_string_object_and_junk() -> None:
    assert parse_metadata('{"run_id":"r","n":1}') == {"run_id": "r", "n": "1"}
    assert parse_metadata({"run_id": "r"}) == {"run_id": "r"}
    assert parse_metadata("not json") == {} and parse_metadata(None) == {}


@respx.mock
def test_anthropic_without_gateway_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant")
    route = respx.post(ANTHROPIC_URL).mock(return_value=Response(200, json=ANTHROPIC_OK))
    c = AnthropicProvider().complete("s", "u")
    req = _req(route)
    assert req.headers["x-api-key"] == "sk-ant"
    assert not any(k.startswith("cf-aig") for k in req.headers)
    assert c.gateway_log_id == ""


@respx.mock
def test_anthropic_through_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant")
    route = respx.post(f"{GW}/anthropic/v1/messages").mock(
        return_value=Response(200, json=ANTHROPIC_OK, headers={"cf-aig-log-id": "log-1"})
    )
    gw = Gateway("acc123", "evals", token="cf-tok")
    with tagged(run_id="r1", case_id="c1"):
        c = AnthropicProvider(gateway=gw).complete("s", "u")
    req = _req(route)
    assert req.headers["x-api-key"] == "sk-ant"  # 공급자 키는 그대로 전달
    assert req.headers["cf-aig-authorization"] == "Bearer cf-tok"
    assert json.loads(req.headers["cf-aig-metadata"]) == {
        "app": "augur",
        "run_id": "r1",
        "case_id": "c1",
    }
    assert (c.text, c.gateway_log_id) == ("SELECT 1", "log-1")


@respx.mock
def test_gateway_without_provider_key_uses_stored_key() -> None:
    """BYOK·Unified Billing: 공급자 키 없이 게이트웨이 토큰만으로 호출한다."""
    route = respx.post(f"{GW}/openai/chat/completions").mock(
        return_value=Response(200, json=OPENAI_OK, headers={"cf-aig-log-id": "log-2"})
    )
    c = OpenAIProvider(gateway=Gateway("acc123", "evals", token="cf-tok")).complete("s", "u")
    req = _req(route)
    assert "authorization" not in req.headers
    assert req.headers["cf-aig-authorization"] == "Bearer cf-tok"
    assert c.gateway_log_id == "log-2"


def test_without_gateway_a_missing_key_still_fails() -> None:
    with pytest.raises(FatalError, match="ANTHROPIC_API_KEY"):
        AnthropicProvider().complete("s", "u")


def test_local_provider_refuses_gateway() -> None:
    with pytest.raises(FatalError, match="local provider does not go through"):
        provider_from_name("local", "qwen", gateway=Gateway("a", "g"))


def test_cli_passes_gateway_and_skips_key_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    """게이트웨이를 켜면 키를 묻지 않고(BYOK일 수 있다) 프로바이더에 게이트웨이를 넘긴다."""
    import augur.cli as cli

    def resolve(provider: str, *, prompt: bool = True) -> str:
        raise AssertionError("must not prompt for a key when the gateway is on")

    monkeypatch.setattr(cli, "resolve_api_key", resolve)

    def no_key(name: str) -> None:
        return None

    monkeypatch.setattr(cli, "key_source", no_key)
    prov = cli._provider("anthropic", None, "acc123/evals")  # pyright: ignore[reportPrivateUsage]
    assert isinstance(prov, AnthropicProvider)
    assert prov.gateway == Gateway("acc123", "evals") and prov.api_key == ""


def test_cli_route_names_the_gateway_or_direct() -> None:
    import augur.cli as cli

    gw = AnthropicProvider(gateway=Gateway("acc123", "augur-eval"))
    assert cli._route(gw) == "gateway:augur-eval"  # pyright: ignore[reportPrivateUsage]
    assert cli._route(AnthropicProvider()) == "direct"  # pyright: ignore[reportPrivateUsage]


@respx.mock
def test_workers_ai_through_gateway_compat(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "cf-api")
    route = respx.post(f"{GW}/compat/chat/completions").mock(
        return_value=Response(200, json=OPENAI_OK, headers={"cf-aig-log-id": "log-w"})
    )
    prov = provider_from_name("workers-ai", gateway=Gateway("acc123", "evals", token="cf-tok"))
    assert prov.name == "workers-ai:llama-3.3-70b-instruct-fp8-fast"
    with tagged(run_id="r1"):
        c = prov.complete("s", "u")
    req = _req(route)
    body = json.loads(req.content)
    assert body["model"] == "workers-ai/@cf/meta/llama-3.3-70b-instruct-fp8-fast"
    assert body["max_tokens"] > 0
    assert req.headers["authorization"] == "Bearer cf-api"
    assert req.headers["cf-aig-authorization"] == "Bearer cf-tok"
    assert json.loads(req.headers["cf-aig-metadata"])["run_id"] == "r1"
    assert c.gateway_log_id == "log-w"


@respx.mock
def test_workers_ai_prefers_its_own_token_and_keeps_a_prefixed_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "cf-api")
    monkeypatch.setenv("CF_WORKERS_AI_TOKEN", "cf-wai")
    route = respx.post(f"{GW}/compat/chat/completions").mock(
        return_value=Response(200, json=OPENAI_OK)
    )
    model = "workers-ai/@cf/qwen/qwen2.5-coder-32b-instruct"
    provider_from_name("workers-ai", model, gateway=Gateway("acc123", "evals")).complete("s", "u")
    req = _req(route)
    assert req.headers["authorization"] == "Bearer cf-wai"
    assert json.loads(req.content)["model"] == model


def test_workers_ai_needs_gateway_and_token() -> None:
    with pytest.raises(FatalError, match="goes through Cloudflare AI Gateway"):
        provider_from_name("workers-ai")
    prov = provider_from_name("workers-ai", gateway=Gateway("a", "g"))
    with pytest.raises(FatalError, match="Workers AI Read"):
        prov.complete("s", "u")


def test_cli_workers_ai_skips_key_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    import augur.cli as cli

    def resolve(provider: str, *, prompt: bool = True) -> str:
        raise AssertionError("workers-ai uses a Cloudflare token, not an augur auth key")

    monkeypatch.setattr(cli, "resolve_api_key", resolve)
    prov = cli._provider("workers-ai", None, "acc123/evals")  # pyright: ignore[reportPrivateUsage]
    assert cli._route(prov) == "gateway:evals"  # pyright: ignore[reportPrivateUsage]
