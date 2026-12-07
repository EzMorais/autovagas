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


def test_retry_nao_repete_4xx_nao_429_e_cai_para_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "chave-invalida")
    chamadas_401 = 0

    def handler_401(request: httpx.Request) -> httpx.Response:
        nonlocal chamadas_401
        chamadas_401 += 1
        return httpx.Response(401, text="Unauthorized")

    class _ReservaOk(LLM):
        nome = "reserva"

        def complete(self, system: str, user: str) -> str:
            return "ok reserva"

    atrasos: list[float] = []
    primario = OpenAILLM(
        modelo="gpt-teste",
        client=httpx.Client(transport=httpx.MockTransport(handler_401)),
    )
    combo = RetryFallbackLLM(
        [primario, _ReservaOk()],
        max_tentativas=3,
        backoff_inicial=0.5,
        sleep_fn=atrasos.append,
    )
    assert combo.complete("s", "u") == "ok reserva"
    assert chamadas_401 == 1
    assert atrasos == []


def test_retry_nao_repete_403_anthropic_e_400_gemini_mas_repete_429(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "chave-a")
    monkeypatch.setenv("GEMINI_API_KEY", "chave-g")
    chamadas_ant = 0
    chamadas_gem = 0
    chamadas_429 = 0

    def handler_ant(request: httpx.Request) -> httpx.Response:
        nonlocal chamadas_ant
        chamadas_ant += 1
        return httpx.Response(403, text="Forbidden")

    def handler_gem(request: httpx.Request) -> httpx.Response:
        nonlocal chamadas_gem
        chamadas_gem += 1
        return httpx.Response(400, text="Bad Request")

    def handler_429(request: httpx.Request) -> httpx.Response:
        nonlocal chamadas_429
        chamadas_429 += 1
        if chamadas_429 < 2:
            return httpx.Response(429, text="Too Many Requests")
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok apos 429"}}]})

    ant = AnthropicLLM(modelo="c", client=httpx.Client(transport=httpx.MockTransport(handler_ant)))
    gem = GeminiLLM(modelo="g", client=httpx.Client(transport=httpx.MockTransport(handler_gem)))
    oai = OpenAILLM(modelo="o", api_key_env=None, client=httpx.Client(transport=httpx.MockTransport(handler_429)))

    atrasos: list[float] = []
    combo = RetryFallbackLLM([ant, gem, oai], max_tentativas=3, backoff_inicial=0.5, sleep_fn=atrasos.append)
    assert combo.complete("s", "u") == "ok apos 429"
    assert chamadas_ant == 1
    assert chamadas_gem == 1
    assert chamadas_429 == 2
    assert atrasos == [0.5]


def test_provedores_erros_rede_e_fabrica(monkeypatch: pytest.MonkeyPatch) -> None:
    from autovagas.config import LLMConfig, PapeisLLM, ProvedorLLMConfig
    from autovagas.llm.factory import criar_llm_para_papel, criar_provedor

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    ant_sem_chave = AnthropicLLM(modelo="c")
    with pytest.raises(LLMError) as exc_ant:
        ant_sem_chave.complete("s", "u")
    assert getattr(exc_ant.value, "retryable", True) is False

    def handler_500(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="Server Error")

    oll = OllamaLLM(modelo="llama3.1", client=httpx.Client(transport=httpx.MockTransport(handler_500)))
    with pytest.raises(LLMError) as exc_oll:
        oll.complete("s", "u")
    assert getattr(exc_oll.value, "retryable", True) is True

    def fake_run_err(cmd, input, text, capture_output, timeout, encoding):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="falhou")

    monkeypatch.setattr(subprocess, "run", fake_run_err)
    with pytest.raises(LLMError):
        CLILLM(comando="opencode run").complete("s", "u")

    cfg = LLMConfig(
        provedores={
            "gem": ProvedorLLMConfig(tipo="gemini", modelo="gemini-2.0-flash"),
            "oll": ProvedorLLMConfig(tipo="ollama", modelo="llama3.1"),
            "cli": ProvedorLLMConfig(tipo="cli", comando=["echo"]),
            "falso": ProvedorLLMConfig(tipo="falso"),
        },
        papeis=PapeisLLM(redator=["gem"], auditor=["oll"], extrator=["cli"]),
    )
    assert isinstance(criar_provedor(cfg.provedores["gem"]), GeminiLLM)
    assert isinstance(criar_provedor(cfg.provedores["oll"]), OllamaLLM)
    assert isinstance(criar_provedor(cfg.provedores["cli"]), CLILLM)
    combo = criar_llm_para_papel(cfg, "extrator")
    assert "cli" in combo.nome
    with pytest.raises(KeyError):
        criar_llm_para_papel(cfg, "redator", override="inexistente")
