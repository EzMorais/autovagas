"""Provedor via comando externo (CLI) recebendo o prompt por stdin."""

from __future__ import annotations

import shlex
import subprocess

from autovagas.llm.base import LLM, LLMError


class CLILLM(LLM):
    """Executa um comando externo (ex.: opencode run -m X ou llm) enviando prompt via stdin."""

    def __init__(
        self,
        comando: list[str] | str,
        timeout: float = 120.0,
        nome: str = "cli",
    ) -> None:
        if isinstance(comando, str):
            self.comando = shlex.split(comando)
        else:
            self.comando = list(comando)
        if not self.comando:
            raise ValueError("Provedor 'cli' exige um comando não vazio.")
        self.timeout = timeout
        self.nome = nome

    def complete(self, system: str, user: str) -> str:
        prompt_completo = f"[SISTEMA]\n{system.strip()}\n\n[USUÁRIO]\n{user.strip()}\n"
        try:
            proc = subprocess.run(
                self.comando,
                input=prompt_completo,
                text=True,
                capture_output=True,
                timeout=self.timeout,
                encoding="utf-8",
            )
        except FileNotFoundError as exc:
            raise LLMError(
                f"Comando CLI não encontrado ({self.comando[0]}): {exc}",
                retryable=False,
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise LLMError(f"Timeout no provedor CLI {self.nome} após {self.timeout}s") from exc

        if proc.returncode != 0:
            stderr = (proc.stderr or "").strip()
            raise LLMError(f"Provedor CLI {self.nome} retornou código {proc.returncode}: {stderr[:300]}")

        return (proc.stdout or "").strip()
