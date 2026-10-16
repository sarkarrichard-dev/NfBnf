"""OpenRouter provider in index_ai.llm: request shape, parsing, and that it never fires without a key."""

from __future__ import annotations

import httpx
import pytest

from index_ai import llm


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "OPENROUTER_MODEL"):
        monkeypatch.delenv(k, raising=False)


def test_disabled_without_any_key_and_never_calls_out(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("must not make a network call without a key")

    monkeypatch.setattr(httpx, "post", boom)
    assert llm.enabled() is False
    assert llm.ask("s", "p") is None


def test_openrouter_request_and_parse(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    seen = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        seen.update(url=url, headers=headers, body=json)
        return httpx.Response(200, json={"choices": [{"message": {"content": " OK "}}]},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    assert llm.enabled() is True
    assert llm.ask("be terse", "say ok", max_tokens=20) == "OK"
    assert seen["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert seen["headers"]["Authorization"] == "Bearer test-key"
    assert seen["body"]["model"] == "openai/gpt-4o-mini" and seen["body"]["max_tokens"] == 20
    assert [m["role"] for m in seen["body"]["messages"]] == ["system", "user"]


def test_model_override_and_failures_return_none(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("OPENROUTER_MODEL", "anthropic/claude-haiku")
    bodies = []

    def bad(url, headers=None, json=None, timeout=None):
        bodies.append(json)
        return httpx.Response(401, json={"error": "no"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", bad)
    assert llm.ask("s", "p") is None and bodies[0]["model"] == "anthropic/claude-haiku"
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(
        200, json={"choices": []}, request=httpx.Request("POST", "u")))
    assert llm.ask("s", "p") is None
