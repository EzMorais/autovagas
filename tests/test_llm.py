"""Testes dos provedores LLM com httpx mockado, CLI e retry/fallback."""

import json
import subprocess

import httpx
import pytest

from autovagas.llm.anthropic_provider import AnthropicLLM
from autovagas.llm.base import LLM, LLMError, RetryFallbackLLM
from autovagas.llm.cli_provider import CLILLM
from autovagas.llm.gemini_provider import GeminiLLM
from autovagas.llm.ollama_provider import OllamaLLM
from autovagas.llm.openai_compat import OpenAILLM


def test_openai_compat_httpx_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "chave-teste")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        assert request.headers["Authorization"] == "Bearer chave-teste"
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == "gpt-teste"
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "resposta openai"}}]},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    llm = OpenAILLM(modelo="gpt-teste", client=client)
    assert llm.complete("sys", "usr") == "resposta openai"


def test_anthropic_httpx_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "chave-ant")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/messages"
        assert request.headers["x-api-key"] == "chave-ant"
        return httpx.Response(
            200,
            json={"content": [{"type": "text", "text": "resposta anthropic"}]},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    llm = AnthropicLLM(modelo="claude-teste", client=client)
    assert llm.complete("sys", "usr") == "resposta anthropic"


def test_gemini_httpx_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "chave-gem")

    def handler(request: httpx.Request) -> httpx.Response:
        assert "/models/gemini-teste:generateContent" in request.url.path
        assert request.headers["x-goog-api-key"] == "chave-gem"
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "resposta gemini"}]}}]},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    llm = GeminiLLM(modelo="gemini-teste", client=client)
    assert llm.complete("sys", "usr") == "resposta gemini"


def test_ollama_httpx_mock() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        return httpx.Response(200, json={"message": {"content": "resposta ollama"}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    llm = OllamaLLM(modelo="llama3.1", client=client)
    assert llm.complete("sys", "usr") == "resposta ollama"


def test_cli_provider_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    capturado: dict[str, str] = {}

    def fake_run(cmd, input, text, capture_output, timeout, encoding):
        capturado["cmd"] = " ".join(cmd)
        capturado["input"] = input
        return subprocess.CompletedProcess(cmd, 0, stdout="ok cli\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    llm = CLILLM(comando=["opencode", "run", "-m", "modelo-x"])
    assert llm.complete("sistema", "usuario") == "ok cli"
    assert "sistema" in capturado["input"]
    assert "usuario" in capturado["input"]


def test_retry_com_backoff_e_fallback() -> None:
    class _FalhaSempre(LLM):
        nome = "primario"

        def __init__(self) -> None:
            self.tentativas = 0

        def complete(self, system: str, user: str) -> str:
            self.tentativas += 1
            raise LLMError("falha simulada")

    class _ReservaOk(LLM):
        nome = "reserva"

        def complete(self, system: str, user: str) -> str:
            return "sucesso reserva"

    atrasos: list[float] = []
    primario = _FalhaSempre()
    combo = RetryFallbackLLM(
        [primario, _ReservaOk()],
        max_tentativas=3,
        backoff_inicial=0.5,
        sleep_fn=atrasos.append,
    )
    assert combo.complete("s", "u") == "sucesso reserva"
    assert primario.tentativas == 3
    assert atrasos == [0.5, 1.0]
