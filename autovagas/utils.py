"""Utilitários compartilhados de texto, datas e JSON."""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import date, datetime
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse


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


def _tentar_parsear_json(texto: str) -> dict | list | None:
    limpo = texto.strip()
    if not limpo:
        return None
    try:
        dados = json.loads(limpo)
        if isinstance(dados, (dict, list)):
            return dados
    except json.JSONDecodeError:
        pass

    decoder = json.JSONDecoder()
    for idx, ch in enumerate(limpo):
        if ch in "{[":
            try:
                dados, _ = decoder.raw_decode(limpo, idx)
                if isinstance(dados, (dict, list)):
                    return dados
            except json.JSONDecodeError:
                continue
    return None


def extrair_json(resposta: str) -> dict | list:
    """Extrai o primeiro objeto ou lista JSON válido de uma resposta de LLM."""
    texto = (resposta or "").strip()

    # Prioriza blocos ```json ... ``` e depois blocos ``` ... ``` genéricos
    for padrao in (r"```json\s*([\s\S]*?)```", r"```\w*\s*([\s\S]*?)```"):
        for match in re.finditer(padrao, texto, re.IGNORECASE):
            parsed = _tentar_parsear_json(match.group(1))
            if parsed is not None:
                return parsed

    # Trata também cerca ```json sem fechamento ou JSON direto com texto em volta
    sem_cerca = re.sub(r"^```(?:json)?\s*", "", texto, flags=re.IGNORECASE)
    for candidato in (sem_cerca, texto):
        parsed = _tentar_parsear_json(candidato)
        if parsed is not None:
            return parsed

    raise ValueError(f"Não foi possível extrair JSON válido da resposta: {resposta[:200]!r}")


_PARAMS_RASTREAMENTO = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "utm_id",
    "fbclid",
    "gclid",
    "dclid",
    "mc_cid",
    "mc_eid",
    "ref",
    "ref_src",
    "trk",
    "trkinfo",
    "source",
}


def normalizar_url(url: str) -> str:
    """Normaliza URL para detecção de duplicatas (remove www, esquema, fragmento e tracking)."""
    bruto = (url or "").strip()
    if not bruto:
        return ""
    parsed = urlparse(bruto)
    if not parsed.netloc:
        return bruto.rstrip("/").lower()
    host = parsed.hostname.lower() if parsed.hostname else parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    porta = f":{parsed.port}" if parsed.port and parsed.port not in (80, 443) else ""
    caminho = re.sub(r"/+", "/", parsed.path or "").rstrip("/")
    query_filtrada = sorted(
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in _PARAMS_RASTREAMENTO and not k.lower().startswith("utm_")
    )
    query_str = urlencode(query_filtrada)
    return urlunparse(("https", f"{host}{porta}", caminho, "", query_str, "")).lower()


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
