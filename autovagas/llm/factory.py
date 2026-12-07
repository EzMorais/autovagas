"""Fábrica de provedores e papéis de LLM a partir de llm.yaml."""

from __future__ import annotations

from autovagas.config import LLMConfig, ProvedorLLMConfig
from autovagas.llm.anthropic_provider import AnthropicLLM
from autovagas.llm.base import FakeLLM, LLM, RetryFallbackLLM
from autovagas.llm.cli_provider import CLILLM
from autovagas.llm.gemini_provider import GeminiLLM
from autovagas.llm.ollama_provider import OllamaLLM
from autovagas.llm.openai_compat import OpenAILLM


def criar_provedor(cfg: ProvedorLLMConfig) -> LLM:
    """Instancia um provedor concreto a partir da sua configuração."""
    nome = cfg.nome or cfg.tipo
    if cfg.tipo == "falso":
        return FakeLLM()
    if cfg.tipo == "openai":
        return OpenAILLM(
            modelo=cfg.modelo,
            base_url=cfg.base_url or "https://api.openai.com/v1",
            api_key_env=cfg.api_key_env,
            timeout=cfg.timeout,
            temperatura=cfg.temperatura,
            headers=cfg.headers,
            nome=nome,
        )
    if cfg.tipo == "anthropic":
        return AnthropicLLM(
            modelo=cfg.modelo,
            base_url=cfg.base_url or "https://api.anthropic.com",
            api_key_env=cfg.api_key_env or "ANTHROPIC_API_KEY",
            timeout=cfg.timeout,
            temperatura=cfg.temperatura,
            nome=nome,
        )
    if cfg.tipo == "gemini":
        return GeminiLLM(
            modelo=cfg.modelo,
            base_url=cfg.base_url or "https://generativelanguage.googleapis.com/v1beta",
            api_key_env=cfg.api_key_env or "GEMINI_API_KEY",
            timeout=cfg.timeout,
            temperatura=cfg.temperatura,
            nome=nome,
        )
    if cfg.tipo == "ollama":
        return OllamaLLM(
            modelo=cfg.modelo,
            base_url=cfg.base_url or "http://localhost:11434",
            timeout=cfg.timeout,
            temperatura=cfg.temperatura,
            nome=nome,
        )
    if cfg.tipo == "cli":
        if not cfg.comando:
            raise ValueError(f"Provedor CLI '{nome}' precisa do campo 'comando'.")
        return CLILLM(comando=cfg.comando, timeout=cfg.timeout, nome=nome)
    raise ValueError(f"Tipo de provedor desconhecido: {cfg.tipo}")


def criar_llm_para_papel(
    config: LLMConfig,
    papel: str,
    override: str | None = None,
) -> LLM:
    """Constrói um RetryFallbackLLM para o papel solicitado (redator, auditor, extrator)."""
    if override == "falso":
        return FakeLLM()

    if override:
        nomes = [override]
    else:
        if papel == "extrator" and config.papeis.extrator:
            nomes = config.papeis.extrator
        elif papel == "auditor":
            nomes = config.papeis.auditor
        else:
            nomes = config.papeis.redator

    instancias: list[LLM] = []
    for nome in nomes:
        if nome == "falso":
            instancias.append(FakeLLM())
            continue
        if nome not in config.provedores:
            raise KeyError(f"Provedor '{nome}' referenciado pelo papel '{papel}' não está definido em llm.yaml.")
        instancias.append(criar_provedor(config.provedores[nome]))

    return RetryFallbackLLM(
        provedores=instancias,
        max_tentativas=config.max_tentativas,
        backoff_inicial=config.backoff_inicial,
    )
