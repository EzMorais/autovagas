"""Autenticação por token hash e sessão HttpOnly para o modo --rede."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from pathlib import Path


def gerar_hash_token(token: str) -> str:
    """Gera hash PBKDF2-HMAC-SHA256 com sal aleatório (nunca armazena o token em claro)."""
    sal = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", token.encode("utf-8"), sal, 120_000)
    return f"pbkdf2_sha256${sal.hex()}${digest.hex()}"


def verificar_token_rede(token: str, hash_salvo: str) -> bool:
    """Verifica o token informado contra o hash PBKDF2 armazenado em tempo constante."""
    if not token or not hash_salvo:
        return False
    partes = hash_salvo.split("$")
    if len(partes) != 3 or partes[0] != "pbkdf2_sha256":
        return False
    try:
        sal = bytes.fromhex(partes[1])
        esperado = bytes.fromhex(partes[2])
    except ValueError:
        return False
    calculado = hashlib.pbkdf2_hmac("sha256", token.encode("utf-8"), sal, 120_000)
    return secrets.compare_digest(calculado, esperado)


def carregar_ou_criar_auth_rede(
    pasta_base: Path,
    *,
    novo_token: bool = False,
) -> tuple[str | None, str, bool]:
    """Carrega o hash salvo em dados/.rede_auth.json ou gera um token novo uma única vez."""
    auth_path = pasta_base.resolve() / "dados" / ".rede_auth.json"
    if auth_path.exists() and not novo_token:
        dados = json.loads(auth_path.read_text(encoding="utf-8"))
        hash_salvo = str(dados.get("token_hash") or "")
        if hash_salvo:
            return None, hash_salvo, False

    token = secrets.token_urlsafe(18)
    hash_salvo = gerar_hash_token(token)
    auth_path.parent.mkdir(parents=True, exist_ok=True)
    auth_path.write_text(
        json.dumps({"token_hash": hash_salvo}, indent=2),
        encoding="utf-8",
    )
    try:
        os.chmod(auth_path, 0o600)
    except OSError:
        pass
    return token, hash_salvo, True


class GerenciadorSessoes:
    """Armazena IDs de sessão aleatórios em memória para cookies HttpOnly."""

    def __init__(self) -> None:
        self._sessoes: set[str] = set()

    def criar(self) -> str:
        sid = secrets.token_urlsafe(32)
        self._sessoes.add(sid)
        return sid

    def valida(self, sid: str | None) -> bool:
        return bool(sid) and sid in self._sessoes

    def revogar(self, sid: str | None) -> None:
        if sid:
            self._sessoes.discard(sid)
