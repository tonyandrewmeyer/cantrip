"""Tests for defensive ``/models`` catalogue parsing across OpenAI-compatible providers.

Every OpenAI-compatible provider probes ``/models`` while it is being
constructed.  The response comes from an endpoint Cantrip does not
control, so a reply that is valid JSON but not the expected shape must
fall back to the provider's conservative defaults rather than crash
provider construction.
"""

from unittest.mock import MagicMock, patch

import httpx
import pytest

from cantrip.llm import _openai_compat
from cantrip.llm.fireworks import _FALLBACK_CONTEXT_WINDOW as FIREWORKS_FALLBACK
from cantrip.llm.fireworks import FireworksProvider
from cantrip.llm.inference_snap import InferenceSnapProvider
from cantrip.llm.openai_compatible import _FALLBACK_CONTEXT_WINDOW as GENERIC_FALLBACK
from cantrip.llm.openai_compatible import OpenAICompatibleProvider
from cantrip.llm.opencode_zen import OpenCodeZenProvider
from cantrip.llm.openrouter import OpenRouterProvider

# Payloads that are valid JSON but not the ``{"data": [{...}]}`` shape.
MALFORMED_PAYLOADS = [
    pytest.param(None, id="null"),
    pytest.param("not a catalogue", id="string"),
    pytest.param(42, id="number"),
    pytest.param({}, id="empty-object"),
    pytest.param({"data": None}, id="data-null"),
    pytest.param({"data": {"id": "m"}}, id="data-object"),
    pytest.param({"data": "m"}, id="data-string"),
    pytest.param({"data": ["m", 3, None]}, id="data-scalars"),
    pytest.param(["m"], id="bare-list-of-strings"),
]


def _patch_models_response(payload: object):
    """Patch ``httpx.Client`` so ``GET /models`` returns *payload* and anything else 404s."""

    def get(path: str) -> MagicMock:
        resp = MagicMock()
        if path == "/models":
            resp.raise_for_status.return_value = None
            resp.json.return_value = payload
        else:
            request = httpx.Request("GET", f"http://test{path}")
            resp.raise_for_status.side_effect = httpx.HTTPStatusError(
                "not found", request=request, response=httpx.Response(404, request=request)
            )
        return resp

    client = MagicMock()
    client.get.side_effect = get
    client_cls = MagicMock()
    client_cls.return_value.__enter__.return_value = client
    return patch.object(httpx, "Client", client_cls)


class TestModelEntries:
    """``model_entries`` normalises whatever ``/models`` returned into a list of dicts."""

    def test_openai_shape(self):
        payload = {"object": "list", "data": [{"id": "a"}, {"id": "b"}]}
        assert _openai_compat.model_entries(payload) == [{"id": "a"}, {"id": "b"}]

    def test_bare_list_is_accepted(self):
        assert _openai_compat.model_entries([{"id": "a"}]) == [{"id": "a"}]

    def test_non_dict_entries_are_dropped(self):
        payload = {"data": ["a", {"id": "b"}, None, 7]}
        assert _openai_compat.model_entries(payload) == [{"id": "b"}]

    @pytest.mark.parametrize("payload", MALFORMED_PAYLOADS)
    def test_malformed_payloads_yield_no_entries(self, payload):
        assert _openai_compat.model_entries(payload) == []


class TestFindModelEntry:
    """``find_model_entry`` looks a model up by id without trusting the payload shape."""

    def test_finds_matching_entry(self):
        payload = {"data": [{"id": "a"}, {"id": "b", "context_length": 9}]}
        assert _openai_compat.find_model_entry(payload, "b") == {"id": "b", "context_length": 9}

    def test_missing_model_returns_none(self):
        assert _openai_compat.find_model_entry({"data": [{"id": "a"}]}, "b") is None

    @pytest.mark.parametrize("payload", MALFORMED_PAYLOADS)
    def test_malformed_payload_returns_none(self, payload):
        assert _openai_compat.find_model_entry(payload, "m") is None


class TestPositiveInt:
    """``positive_int`` accepts only genuine positive integers."""

    def test_positive_int_passes_through(self):
        assert _openai_compat.positive_int(131_072) == 131_072

    @pytest.mark.parametrize("value", [0, -1, True, False, 1.5, "4096", None, [4096]])
    def test_rejects_everything_else(self, value):
        assert _openai_compat.positive_int(value) is None


class TestProvidersSurviveMalformedCatalogues:
    """Constructing each provider with a malformed ``/models`` reply keeps its defaults."""

    @pytest.mark.parametrize("payload", MALFORMED_PAYLOADS)
    def test_openai_compatible(self, payload):
        with _patch_models_response(payload):
            provider = OpenAICompatibleProvider(
                model="m", base_url="https://example.com/v1", api_key="k"
            )
        assert provider.context_window_tokens == GENERIC_FALLBACK

    @pytest.mark.parametrize("payload", MALFORMED_PAYLOADS)
    def test_fireworks(self, payload):
        with _patch_models_response(payload):
            provider = FireworksProvider(model="m", api_key="k")
        assert provider.context_window_tokens == FIREWORKS_FALLBACK

    @pytest.mark.parametrize("payload", MALFORMED_PAYLOADS)
    def test_openrouter(self, payload):
        with _patch_models_response(payload):
            provider = OpenRouterProvider(model="m", api_key="k")
        assert provider.supports_vision is False
        assert provider._supports_tools is True

    @pytest.mark.parametrize("payload", MALFORMED_PAYLOADS)
    def test_opencode_zen_warns_but_constructs(self, payload, caplog):
        with _patch_models_response(payload):
            provider = OpenCodeZenProvider(model="m", api_key="k")
        assert provider.model_name == "m"
        assert "not listed in /models" in caplog.text

    @pytest.mark.parametrize("payload", MALFORMED_PAYLOADS)
    def test_inference_snap_probe(self, payload):
        with _patch_models_response(payload):
            provider = InferenceSnapProvider(
                snap_name="gemma3", model="explicit", base_url="http://test:8328/v1"
            )
        assert provider.context_window_tokens == 8_192

    @pytest.mark.parametrize("payload", MALFORMED_PAYLOADS)
    def test_inference_snap_detection_falls_back_to_snap_name(self, payload):
        with _patch_models_response(payload):
            provider = InferenceSnapProvider(snap_name="gemma3", base_url="http://test:8328/v1")
        assert provider.model_name == "gemma3"

    def test_inference_snap_detection_skips_non_string_id(self):
        with _patch_models_response({"data": [{"id": 7}]}):
            provider = InferenceSnapProvider(snap_name="gemma3", base_url="http://test:8328/v1")
        assert provider.model_name == "gemma3"


class TestBooleanContextLengthIsIgnored:
    """A ``true`` context length must not become a one-token window."""

    def test_openai_compatible(self):
        with _patch_models_response({"data": [{"id": "m", "context_length": True}]}):
            provider = OpenAICompatibleProvider(
                model="m", base_url="https://example.com/v1", api_key="k"
            )
        assert provider.context_window_tokens == GENERIC_FALLBACK

    def test_openai_compatible_falls_through_to_next_key(self):
        payload = {"data": [{"id": "m", "context_length": True, "max_model_len": 65_536}]}
        with _patch_models_response(payload):
            provider = OpenAICompatibleProvider(
                model="m", base_url="https://example.com/v1", api_key="k"
            )
        assert provider.context_window_tokens == 65_536

    def test_fireworks(self):
        with _patch_models_response({"data": [{"id": "m", "context_length": True}]}):
            provider = FireworksProvider(model="m", api_key="k")
        assert provider.context_window_tokens == FIREWORKS_FALLBACK

    def test_inference_snap(self):
        with patch.object(InferenceSnapProvider, "_probe_server"):
            provider = InferenceSnapProvider(
                snap_name="gemma3", model="test-model", base_url="http://test:8328/v1"
            )
        provider._apply_model_metadata({"data": [{"id": "t", "n_ctx_train": True}]})
        assert provider.context_window_tokens == 8_192


class TestOpenRouterArchitectureShape:
    """OpenRouter's nested ``architecture`` block is not trusted to be a dict."""

    @pytest.mark.parametrize("architecture", ["text+image->text", ["image"], 1])
    def test_non_dict_architecture_keeps_vision_off(self, architecture):
        payload = {
            "data": [
                {
                    "id": "m",
                    "context_length": 128_000,
                    "architecture": architecture,
                    "supported_parameters": ["tools"],
                }
            ]
        }
        with _patch_models_response(payload):
            provider = OpenRouterProvider(model="m", api_key="k")
        assert provider.supports_vision is False
        assert provider.context_window_tokens == 128_000
        assert provider._supports_tools is True
