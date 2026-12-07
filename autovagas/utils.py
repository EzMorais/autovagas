"""Utilitários compartilhados de texto, datas e JSON."""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import date, datetime


def normalizar_texto(texto: str) -> str:
    """Remove acentos, normaliza espaços e converte para minúsculas."""
    decomposto = unicodedata.normalize("NFKD", texto or "")
    sem_acentos = "".join(ch for ch in decomposto if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", sem_acentos).strip().lower()


def slugificar(texto: str) -> str:
    """Gera identificador seguro para nomes de arquivo."""
    base = normalizar_texto(texto)
    slug = re.sub(r"[^a-z0-9]+", "-", base).strip("-")
    return slug or "item"


def extrair_json(resposta: str) -> dict | list:
    """Extrai o primeiro objeto ou lista JSON válido de uma resposta de LLM."""
    texto = resposta.strip()
    bloco = re.search(r"```(?:json)?\s*([\s\S]*?)```", texto, re.IGNORECASE)
    if bloco:
        texto = bloco.group(1).strip()

    try:
        return json.loads(texto)
    except json.JSONDecodeError:
        pass

    for abre, fecha in (("{", "}"), ("[", "]")):
        inicio = texto.find(abre)
        fim = texto.rfind(fecha)
        if inicio != -1 and fim > inicio:
            trecho = texto[inicio : fim + 1]
            try:
                return json.loads(trecho)
            except json.JSONDecodeError:
                continue

    raise ValueError(f"Não foi possível extrair JSON válido da resposta: {resposta[:200]!r}")


def parsear_data(valor: str | date | None) -> date | None:
    """Converte strings de data comuns (ISO ou DD/MM/AAAA) para date."""
    if valor is None:
        return None
    if isinstance(valor, date) and not isinstance(valor, datetime):
        return valor
    if isinstance(valor, datetime):
        return valor.date()
    bruto = str(valor).strip()
    if not bruto:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(bruto[:10], fmt).date()
        except ValueError:
            continue
    iso_match = re.search(r"(\d{4}-\d{2}-\d{2})", bruto)
    if iso_match:
        return datetime.strptime(iso_match.group(1), "%Y-%m-%d").date()
    return None
