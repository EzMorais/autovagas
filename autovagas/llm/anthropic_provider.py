"""Provedor para Anthropic Messages API."""

from __future__ import annotations

import os

import httpx

from autovagas.llm.base import LLM, LLMError, LLMRateLimitError


class AnthropicLLM(LLM):
    """Cliente HTTP para a API Anthropic (/v1/messages)."""

    def __init__(
        self,
        modelo: str,
        base_url: str = "https://api.anthropic.com",
        api_key_env: str | None = "ANTHROPIC_API_KEY",
        timeout: float = 60.0,
        temperatura: float = 0.2,
        max_tokens: int = 2048,
        nome: str = "anthropic",
        client: httpx.Client | None = None,
    ) -> None:
        self.modelo = modelo
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self.timeout = timeout
        self.temperatura = temperatura
        self.max_tokens = max_tokens
        self.nome = nome
        self._client = client

    def complete(self, system: str, user: str) -> str:
        chave = os.environ.get(self.api_key_env or "", "").strip() if self.api_key_env else ""
        if not chave:
            raise LLMError(f"Variável de ambiente '{self.api_key_env}' não definida para {self.nome}.")

        headers = {
            "x-api-key": chave,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        payload = {
            "model": self.modelo,
            "max_tokens": self.max_tokens,
            "temperature": self.temperatura,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        url = f"{self.base_url}/v1/messages"

        close_client = self._client is None
        client = self._client or httpx.Client(timeout=self.timeout)
        try:
            resp = client.post(url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise LLMError(f"Erro de rede em {self.nome}: {exc}") from exc
        finally:
            if close_client:
                client.close()

        if resp.status_code == 429:
            raise LLMRateLimitError(f"Limite atingido (429) em {self.nome}: {resp.text[:200]}")
        if resp.status_code >= 400:
            raise LLMError(f"HTTP {resp.status_code} em {self.nome}: {resp.text[:300]}")

        dados = resp.json()
        try:
            blocos = dados["content"]
            textos = [b["text"] for b in blocos if b.get("type") == "text"]
            return "\n".join(textos)
        except (KeyError, TypeError) as exc:
            raise LLMError(f"Formato inesperado na resposta de {self.nome}: {dados}") from exc
