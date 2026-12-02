"""Unit tests for GeminiTaskClient defaults, API key precedence, and 429/404 fallback."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from pydantic import BaseModel

from task_factory import llm_client
from task_factory.llm_client import GeminiSynthesisError, GeminiTaskClient


class _DummySchema(BaseModel):
    answer: str


def test_defaults_and_api_key_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TASK_FACTORY_PROPOSAL_MODEL", raising=False)
    monkeypatch.delenv("TASK_FACTORY_SYNTH_MODEL", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "gem-key-123")
    monkeypatch.setenv("GOOGLE_API_KEY", "goog-key-999")

    with patch("task_factory.llm_client.genai.Client") as mock_client_cls:
        client = GeminiTaskClient()
        mock_client_cls.assert_called_once_with(api_key="gem-key-123")
        assert client.proposal_model == "gemini-3.8-flash"
        assert client.synth_model == "gemini-3.8-flash"


def test_google_api_key_fallback_when_gemini_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_API_KEY", "goog-key-only")

    with patch("task_factory.llm_client.genai.Client") as mock_client_cls:
        GeminiTaskClient()
        mock_client_cls.assert_called_once_with(api_key="goog-key-only")


def test_immediate_fallback_on_429_limit_zero_and_404(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "gem-key")
    caplog.set_level(logging.INFO, logger="task_factory.llm_client")

    seen_models: list[str] = []

    def fake_generate_content(*, model: str, contents: str, config: object) -> SimpleNamespace:
        seen_models.append(model)
        if model == "gemini-3.8-flash":
            raise RuntimeError("429 RESOURCE_EXHAUSTED: Quota exceeded for quota metric, limit: 0")
        if model == "gemini-3.5-flash":
            raise RuntimeError("404 NOT_FOUND: models/gemini-3.5-flash is not found")
        return SimpleNamespace(text='{"answer": "ok-from-2.5"}')

    mock_genai = MagicMock()
    mock_genai.models.generate_content.side_effect = fake_generate_content

    sleep_calls: list[float] = []
    monkeypatch.setattr(llm_client.time, "sleep", sleep_calls.append)

    with patch("task_factory.llm_client.genai.Client", return_value=mock_genai):
        client = GeminiTaskClient()
        result = client._generate_structured("gemini-3.8-flash", "hello", _DummySchema, 0.2)

    assert result.answer == "ok-from-2.5"
    assert seen_models == ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-2.5-flash"]
    assert client.last_used_model == "gemini-2.5-flash"
    # Immediate fallback on 429 limit:0 and 404 should not waste backoff sleeps
    assert sleep_calls == []
    assert "succeeded with model 'gemini-2.5-flash'" in caplog.text


def test_transient_rpm_backoff_then_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "gem-key")

    def fake_generate_content(*, model: str, contents: str, config: object) -> SimpleNamespace:
        if model == "gemini-3.8-flash":
            raise RuntimeError("429 RESOURCE_EXHAUSTED: Per-minute RPM limit exceeded")
        return SimpleNamespace(text='{"answer": "ok-from-3.5"}')

    mock_genai = MagicMock()
    mock_genai.models.generate_content.side_effect = fake_generate_content

    sleep_calls: list[float] = []
    monkeypatch.setattr(llm_client.time, "sleep", sleep_calls.append)

    with patch("task_factory.llm_client.genai.Client", return_value=mock_genai):
        client = GeminiTaskClient(max_retries=3)
        result = client._generate_structured("gemini-3.8-flash", "hello", _DummySchema, 0.2)

    assert result.answer == "ok-from-3.5"
    assert client.last_used_model == "gemini-3.5-flash"
    assert sleep_calls == [2.0, 5.0]


def test_all_models_exhausted_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "gem-key")

    mock_genai = MagicMock()
    mock_genai.models.generate_content.side_effect = RuntimeError("404 NOT_FOUND")
    monkeypatch.setattr(llm_client.time, "sleep", lambda _: None)

    with patch("task_factory.llm_client.genai.Client", return_value=mock_genai):
        client = GeminiTaskClient(max_retries=2)
        with pytest.raises(GeminiSynthesisError, match="failed across models"):
            client._generate_structured("gemini-4-argon", "hello", _DummySchema, 0.2)
