"""Provedor para Google Generative Language API (Gemini)."""

from __future__ import annotations

import os

import httpx

from autovagas.llm.base import LLM, LLMError, LLMRateLimitError


class GeminiLLM(LLM):
    """Cliente HTTP para a API Google Gemini (generateContent)."""

    def __init__(
        self,
        modelo: str,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        api_key_env: str | None = "GEMINI_API_KEY",
        timeout: float = 60.0,
        temperatura: float = 0.2,
        nome: str = "gemini",
        client: httpx.Client | None = None,
    ) -> None:
        self.modelo = modelo
        self.base_url = base_url.rstrip("/")
        self.api_key_env = api_key_env
        self.timeout = timeout
        self.temperatura = temperatura
        self.nome = nome
        self._client = client

    def complete(self, system: str, user: str) -> str:
        chave = os.environ.get(self.api_key_env or "", "").strip() if self.api_key_env else ""
        if not chave:
            raise LLMError(f"Variável de ambiente '{self.api_key_env}' não definida para {self.nome}.")

        url = f"{self.base_url}/models/{self.modelo}:generateContent"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": chave,
        }
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": self.temperatura},
        }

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
            partes = dados["candidates"][0]["content"]["parts"]
            return "\n".join(p["text"] for p in partes if "text" in p)
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"Formato inesperado na resposta de {self.nome}: {dados}") from exc
