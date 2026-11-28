"""LLM provider adapters, exercised through the real ``openai`` SDK.

A validating loopback server (``tests/support/loopback_llm.py``) stands in for the
remote provider. It rejects wrong routes, models, auth and malformed payloads, so
a passing call proves the wire request was well formed.
"""

from __future__ import annotations

import base64
import hashlib
import logging
from io import BytesIO
from typing import Any

import pytest
from PIL import Image

from nest.adapters.llm_provider import (
    DEFAULT_AZURE_API_VERSION,
    DEFAULT_ENDPOINT,
    AzureOpenAIAdapter,
    AzureOpenAIVisionAdapter,
    LLMConfig,
    OpenAIAdapter,
    OpenAIVisionAdapter,
    create_llm_provider,
    create_vision_provider,
    legacy_llm_env_vars,
    resolve_llm_config,
)
from nest.core.models import LLMCompletionResult
from support.loopback_llm import (
    API_KEY,
    AZURE_API_VERSION,
    TEXT_MODEL,
    USAGE_BY_KIND,
    VISION_MODEL,
    LoopbackLLMServer,
)

# Mirrors the vision model the loopback server expects for each request.
_PNG = BytesIO()
Image.new("RGB", (8, 8), "navy").save(_PNG, format="PNG")
IMAGE_BYTES = _PNG.getvalue()
IMAGE_B64 = base64.b64encode(IMAGE_BYTES).decode("ascii")
IMAGE_SHA256 = hashlib.sha256(IMAGE_BYTES).hexdigest()

AZURE_HOST_ENDPOINT = "https://myorg.openai.azure.com"


def _use_loopback(monkeypatch: pytest.MonkeyPatch, server: LoopbackLLMServer) -> None:
    for name, value in server.env_vars().items():
        monkeypatch.setenv(name, value)


class _Call:
    """One adapter call, so every behavior runs against all four adapters."""

    def __init__(self, label: str, flavor: str, kind: str) -> None:
        self.label = label
        self.flavor = flavor
        self.kind = kind

    def __repr__(self) -> str:
        return self.label

    def adapter(self, server: LoopbackLLMServer, *, api_key: str = API_KEY) -> Any:
        if self.flavor == "openai":
            cls = OpenAIAdapter if self.kind == "text" else OpenAIVisionAdapter
            model = TEXT_MODEL if self.kind == "text" else VISION_MODEL
            return cls(api_key=api_key, endpoint=server.base_url, model=model)
        cls = AzureOpenAIAdapter if self.kind == "text" else AzureOpenAIVisionAdapter
        model = TEXT_MODEL if self.kind == "text" else VISION_MODEL
        return cls(
            api_key=api_key,
            endpoint=server.azure_endpoint,
            deployment=model,
            api_version=AZURE_API_VERSION,
        )

    def invoke(self, adapter: Any) -> LLMCompletionResult | None:
        if self.kind == "text":
            return adapter.complete("You are a summarizer.", "Summarize: alpha")
        return adapter.complete_with_image("Describe this", IMAGE_B64, "image/png")


CALLS = [
    _Call("openai-text", "openai", "text"),
    _Call("openai-vision", "openai", "vision"),
    _Call("azure-text", "azure", "text"),
    _Call("azure-vision", "azure", "vision"),
]


def _server_for(call: _Call, **kwargs: Any) -> LoopbackLLMServer:
    return LoopbackLLMServer(flavor=call.flavor, **kwargs)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Wire behavior of all four adapters
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("call", CALLS, ids=repr)
class TestAdapterWireBehavior:
    def test_returns_text_and_usage_from_a_valid_request(self, call: _Call) -> None:
        with _server_for(call, text_reply="Generated text", vision_reply="A dog in a park") as s:
            result = call.invoke(call.adapter(s))

            expected_text = "Generated text" if call.kind == "text" else "A dog in a park"
            prompt_tokens, completion_tokens = USAGE_BY_KIND[call.kind]  # type: ignore[index]
            assert result == LLMCompletionResult(
                text=expected_text, prompt_tokens=prompt_tokens, completion_tokens=completion_tokens
            )
            [request] = s.requests
            assert request.kind == call.kind
            if call.kind == "text":
                assert request.system_prompt == "You are a summarizer."
                assert request.user_text == "Summarize: alpha"
            else:
                assert request.user_text == "Describe this"
                assert request.image_sha256 == IMAGE_SHA256
                assert request.image_mime == "image/png"

    @pytest.mark.parametrize(
        ("fault", "log_fragment"),
        [("empty_choices", "empty choices"), ("null_content", "None content")],
    )
    def test_unusable_response_returns_none_and_logs(
        self, call: _Call, fault: str, log_fragment: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        with _server_for(call) as s:
            s.fault = fault  # type: ignore[assignment]
            with caplog.at_level(logging.WARNING, logger="nest.adapters.llm_provider"):
                result = call.invoke(call.adapter(s))

        assert result is None
        assert log_fragment in caplog.text

    def test_missing_usage_counts_zero_tokens(self, call: _Call) -> None:
        with _server_for(call) as s:
            s.fault = "no_usage"
            result = call.invoke(call.adapter(s))

        assert result is not None
        assert (result.prompt_tokens, result.completion_tokens) == (0, 0)
        assert result.text

    def test_rejected_key_returns_none_without_leaking_the_key(
        self, call: _Call, caplog: pytest.LogCaptureFixture
    ) -> None:
        secret = "wrong-secret-key"
        with _server_for(call) as s:
            with caplog.at_level(logging.WARNING, logger="nest.adapters.llm_provider"):
                result = call.invoke(call.adapter(s, api_key=secret))
            errors = s.take_errors()

        assert result is None
        assert "call failed" in caplog.text
        assert secret not in caplog.text
        assert any("401" in error for error in errors)

    def test_malformed_response_body_returns_none(self, call: _Call) -> None:
        with _server_for(call) as s:
            s.fault = "bad_json"
            assert call.invoke(call.adapter(s)) is None


def test_unreachable_endpoint_returns_none_and_logs(caplog: pytest.LogCaptureFixture) -> None:
    with LoopbackLLMServer() as server:
        adapter = OpenAIAdapter(api_key=API_KEY, endpoint=server.base_url, model=TEXT_MODEL)
    # The server is closed: the connection is refused.
    adapter._client.max_retries = 0  # type: ignore[attr-defined]  # keep the failure fast

    with caplog.at_level(logging.WARNING, logger="nest.adapters.llm_provider"):
        assert adapter.complete("system", "user") is None

    assert "LLM call failed" in caplog.text


def test_vision_request_sends_the_given_mime_type() -> None:
    with LoopbackLLMServer() as server:
        adapter = OpenAIVisionAdapter(api_key=API_KEY, endpoint=server.base_url, model=VISION_MODEL)
        adapter.complete_with_image("Describe", IMAGE_B64, "image/webp")
        adapter.complete_with_image("Describe", IMAGE_B64)

        assert [r.image_mime for r in server.requests] == ["image/webp", "image/png"]


def test_validating_server_rejects_a_vision_request_without_an_image(
    loopback_llm: LoopbackLLMServer,
) -> None:
    """Guards the helper: a text-only call on the vision path must not be accepted."""
    adapter = OpenAIVisionAdapter(
        api_key=API_KEY, endpoint=loopback_llm.base_url, model=VISION_MODEL
    )

    assert adapter.complete_with_image("Describe", "not-base64-image-bytes!") is None

    assert loopback_llm.requests == []
    assert any("image" in error for error in loopback_llm.take_errors())


def test_validating_server_rejects_the_wrong_model(loopback_llm: LoopbackLLMServer) -> None:
    adapter = OpenAIAdapter(api_key=API_KEY, endpoint=loopback_llm.base_url, model="other")

    assert adapter.complete("system", "user") is None

    assert any("model" in error for error in loopback_llm.take_errors())


def test_azure_adapters_use_the_deployment_route_api_version_and_key_header() -> None:
    with LoopbackLLMServer(flavor="azure") as server:
        adapter = AzureOpenAIAdapter(
            api_key=API_KEY,
            endpoint=server.azure_endpoint,
            deployment=TEXT_MODEL,
            api_version=AZURE_API_VERSION,
        )
        assert adapter.complete("system", "user") is not None
        assert adapter.model_name == TEXT_MODEL

        wrong_version = AzureOpenAIAdapter(
            api_key=API_KEY,
            endpoint=server.azure_endpoint,
            deployment=TEXT_MODEL,
            api_version="1999-01-01",
        )
        assert wrong_version.complete("system", "user") is None
        assert any("api-version" in error for error in server.take_errors())


# ---------------------------------------------------------------------------
# Configuration resolution
# ---------------------------------------------------------------------------


class TestResolveLLMConfig:
    def test_returns_none_without_api_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("NEST_LLM_MODEL", "gpt-4o")
        assert resolve_llm_config() is None

    def test_legacy_nest_ai_vars_are_reported_but_never_configure_an_llm(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert legacy_llm_env_vars() == []
        monkeypatch.setenv("NEST_AI_API_KEY", "old-key")
        monkeypatch.setenv("NEST_AI_MODEL", "old-model")
        assert resolve_llm_config() is None
        assert legacy_llm_env_vars() == ["NEST_AI_API_KEY", "NEST_AI_MODEL"]

    def test_reports_which_variable_supplied_the_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("NEST_API_KEY", "legacy-key")
        config = resolve_llm_config()
        assert config is not None
        assert config.api_key_var == "NEST_API_KEY"
        assert config.endpoint == DEFAULT_ENDPOINT
        assert config.text_model is None

    def test_api_key_is_hidden_from_repr(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("NEST_LLM_API_KEY", "super-secret")
        assert "super-secret" not in repr(resolve_llm_config())

    @pytest.mark.parametrize(
        ("endpoint", "is_azure"),
        [
            ("https://myorg.openai.azure.com", True),
            ("https://MyOrg.OpenAI.Azure.COM/openai/deployments", True),
            ("https://api.openai.com/v1", False),
            ("https://jbb-ai-proxy.azurewebsites.net/v1", False),
            ("", False),
        ],
    )
    def test_azure_is_chosen_only_by_the_openai_azure_host(
        self, endpoint: str, is_azure: bool
    ) -> None:
        config = LLMConfig("k", "NEST_LLM_API_KEY", endpoint, "m", "m")
        assert config.is_azure is is_azure


class TestProviderFactoriesThroughTheWire:
    """Environment precedence is observed by what the server receives."""

    def test_text_provider_uses_the_nest_llm_variables(
        self, monkeypatch: pytest.MonkeyPatch, loopback_llm: LoopbackLLMServer
    ) -> None:
        _use_loopback(monkeypatch, loopback_llm)

        provider = create_llm_provider()

        assert isinstance(provider, OpenAIAdapter)
        assert provider.model_name == TEXT_MODEL
        assert provider.complete("system", "user") is not None
        assert loopback_llm.count("text") == 1

    def test_vision_provider_uses_the_nest_llm_variables(
        self, monkeypatch: pytest.MonkeyPatch, loopback_llm: LoopbackLLMServer
    ) -> None:
        _use_loopback(monkeypatch, loopback_llm)

        provider = create_vision_provider()

        assert isinstance(provider, OpenAIVisionAdapter)
        assert provider.model_name == VISION_MODEL
        assert provider.complete_with_image("Describe", IMAGE_B64) is not None
        assert loopback_llm.count("vision") == 1

    def test_current_variables_win_over_their_older_fallbacks(
        self, monkeypatch: pytest.MonkeyPatch, loopback_llm: LoopbackLLMServer
    ) -> None:
        _use_loopback(monkeypatch, loopback_llm)
        monkeypatch.setenv("NEST_API_KEY", "other-key")
        monkeypatch.setenv("NEST_BASE_URL", "http://127.0.0.1:9/v1")
        monkeypatch.setenv("NEST_TEXT_MODEL", "other-text")
        monkeypatch.setenv("NEST_VISION_MODEL", "other-vision")

        text = create_llm_provider()
        vision = create_vision_provider()

        assert text is not None
        assert vision is not None
        assert text.complete("system", "user") is not None
        assert vision.complete_with_image("Describe", IMAGE_B64) is not None
        assert [r.kind for r in loopback_llm.requests] == ["text", "vision"]

    def test_older_variables_configure_the_provider_when_current_ones_are_absent(
        self, monkeypatch: pytest.MonkeyPatch, loopback_llm: LoopbackLLMServer
    ) -> None:
        monkeypatch.setenv("NEST_API_KEY", API_KEY)
        monkeypatch.setenv("NEST_BASE_URL", loopback_llm.base_url)
        monkeypatch.setenv("NEST_TEXT_MODEL", TEXT_MODEL)
        monkeypatch.setenv("NEST_VISION_MODEL", VISION_MODEL)

        text = create_llm_provider()
        vision = create_vision_provider()

        assert text is not None
        assert vision is not None
        assert text.complete("system", "user") is not None
        assert vision.complete_with_image("Describe", IMAGE_B64) is not None

    def test_vision_model_falls_back_to_the_text_model(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with LoopbackLLMServer(vision_model=TEXT_MODEL) as server:
            monkeypatch.setenv("NEST_LLM_API_KEY", API_KEY)
            monkeypatch.setenv("NEST_LLM_ENDPOINT", server.base_url)
            monkeypatch.setenv("NEST_LLM_MODEL", TEXT_MODEL)

            vision = create_vision_provider()

            assert vision is not None
            assert vision.complete_with_image("Describe", IMAGE_B64) is not None

    def test_endpoint_defaults_to_the_public_openai_api(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("NEST_LLM_API_KEY", "key")
        config = resolve_llm_config()
        assert config is not None
        assert config.endpoint == "https://api.openai.com/v1"

    def test_foreign_provider_variables_configure_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "openai-key")
        monkeypatch.setenv("OPENAI_MODEL", "gpt-4o")
        monkeypatch.setenv("AZURE_OPENAI_API_KEY", "azure-key")

        assert create_llm_provider() is None
        assert create_vision_provider() is None

    @pytest.mark.parametrize(
        ("factory", "fragment"),
        [(create_llm_provider, "No LLM model"), (create_vision_provider, "No vision model")],
    )
    def test_key_without_model_returns_none_and_explains(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        factory: Any,
        fragment: str,
    ) -> None:
        monkeypatch.setenv("NEST_LLM_API_KEY", "key")

        with caplog.at_level(logging.WARNING, logger="nest.adapters.llm_provider"):
            assert factory() is None

        assert fragment in caplog.text

    def test_azure_host_selects_the_azure_adapters_with_the_default_api_version(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("NEST_LLM_API_KEY", "azure-key")
        monkeypatch.setenv("NEST_LLM_ENDPOINT", AZURE_HOST_ENDPOINT)
        monkeypatch.setenv("NEST_LLM_MODEL", "text-deploy")
        monkeypatch.setenv("NEST_LLM_VISION_MODEL", "vision-deploy")

        text = create_llm_provider()
        vision = create_vision_provider()

        assert isinstance(text, AzureOpenAIAdapter)
        assert isinstance(vision, AzureOpenAIVisionAdapter)
        assert (text.model_name, vision.model_name) == ("text-deploy", "vision-deploy")
        assert str(text._client._base_url).startswith(AZURE_HOST_ENDPOINT)  # type: ignore[attr-defined]
        assert text._client._custom_query == {"api-version": DEFAULT_AZURE_API_VERSION}  # type: ignore[attr-defined]
