"""Provedor nativo para Ollama (/api/chat)."""

from __future__ import annotations

import httpx

from autovagas.llm.base import LLM, LLMError


class OllamaLLM(LLM):
    """Cliente HTTP para o endpoint nativo do Ollama."""

    def __init__(
        self,
        modelo: str,
        base_url: str = "http://localhost:11434",
        timeout: float = 120.0,
        temperatura: float = 0.2,
        nome: str = "ollama",
        client: httpx.Client | None = None,
    ) -> None:
        self.modelo = modelo
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.temperatura = temperatura
        self.nome = nome
        self._client = client

    def complete(self, system: str, user: str) -> str:
        url = f"{self.base_url}/api/chat"
        payload = {
            "model": self.modelo,
            "stream": False,
            "options": {"temperature": self.temperatura},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }

        close_client = self._client is None
        client = self._client or httpx.Client(timeout=self.timeout)
        try:
            resp = client.post(url, json=payload)
        except httpx.HTTPError as exc:
            raise LLMError(f"Erro de rede em {self.nome}: {exc}") from exc
        finally:
            if close_client:
                client.close()

        if resp.status_code >= 400:
            raise LLMError(f"HTTP {resp.status_code} em {self.nome}: {resp.text[:300]}")

        dados = resp.json()
        try:
            return dados["message"]["content"]
        except (KeyError, TypeError) as exc:
            raise LLMError(f"Formato inesperado na resposta de {self.nome}: {dados}") from exc
