"""Provedor compatível com a API Chat Completions da OpenAI.

Funciona com OpenAI, OpenRouter, Groq, DeepSeek, Together, LM Studio e Ollama (/v1).
"""

from __future__ import annotations

import os

import httpx

from autovagas.llm.base import LLM, LLMError, LLMRateLimitError


class OpenAILLM(LLM):
    """Cliente HTTP para endpoints compatíveis com OpenAI /v1/chat/completions."""

    def __init__(
        self,
        modelo: str,
        base_url: str = "https://api.openai.com/v1",
        api_key_env: str | None = "OPENAI_API_KEY",
        timeout: float = 60.0,
        temperatura: float = 0.2,
        headers: dict[str, str] | None = None,
        nome: str = "openai",
        client: httpx.Client | None = None,
    ) -> None:
        self.modelo = modelo
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self.timeout = timeout
        self.temperatura = temperatura
        self.extra_headers = headers or {}
        self.nome = nome
        self._client = client

    def complete(self, system: str, user: str) -> str:
        req_headers = {"Content-Type": "application/json", **self.extra_headers}
        if self.api_key_env:
            chave = os.environ.get(self.api_key_env, "").strip()
            if chave:
                req_headers["Authorization"] = f"Bearer {chave}"

        payload = {
            "model": self.modelo,
            "temperature": self.temperatura,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        url = f"{self.base_url}/chat/completions"

        close_client = self._client is None
        client = self._client or httpx.Client(timeout=self.timeout)
        try:
            resp = client.post(url, headers=req_headers, json=payload)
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
            return dados["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"Formato inesperado na resposta de {self.nome}: {dados}") from exc
