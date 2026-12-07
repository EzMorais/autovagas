"""Fonte de exemplo plugável para portais públicos baseados em Gupy (__NEXT_DATA__)."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from autovagas.config import Regras
from autovagas.fontes.base import Fonte
from autovagas.utils import normalizar_texto
from autovagas.vagas import Vaga

NEXT_DATA_RE = re.compile(
    r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>([\s\S]*?)</script>',
    re.IGNORECASE,
)


def extrair_next_data(html: str) -> dict[str, Any]:
    """Extrai o JSON embutido em <script id="__NEXT_DATA__">."""
    match = NEXT_DATA_RE.search(html)
    if not match:
        return {}
    try:
        dados = json.loads(match.group(1))
        return dados if isinstance(dados, dict) else {}
    except json.JSONDecodeError:
        return {}


def _coletar_vagas_recursivo(obj: Any, encontrados: list[dict[str, Any]]) -> None:
    """Procura listas de objetos com estrutura de vaga dentro de __NEXT_DATA__."""
    if isinstance(obj, dict):
        if "name" in obj and ("jobUrl" in obj or "id" in obj) and (
            "city" in obj or "workplaceType" in obj or "careerPageName" in obj
        ):
            encontrados.append(obj)
            return
        for val in obj.values():
            _coletar_vagas_recursivo(val, encontrados)
    elif isinstance(obj, list):
        for item in obj:
            _coletar_vagas_recursivo(item, encontrados)


def _formatar_cidade(item: dict[str, Any]) -> str:
    cidade = str(item.get("city") or "").strip()
    estado = str(item.get("state") or "").strip()
    if cidade and estado:
        return f"{cidade}/{estado}"
    return cidade or estado


def _mapear_modalidade(item: dict[str, Any]) -> str:
    tipo = normalizar_texto(str(item.get("workplaceType") or ""))
    if item.get("isRemoteWork") is True or "remote" in tipo or "remot" in tipo:
        return "remoto"
    if "hybrid" in tipo or "hibrid" in tipo:
        return "hibrido"
    if "on-site" in tipo or "presenc" in tipo or "onsite" in tipo:
        return "presencial"
    return tipo


class FonteGupy(Fonte):
    """Lê páginas públicas do portal Gupy via __NEXT_DATA__ e aplica filtro inicial de cidade."""

    nome = "gupy"

    def __init__(
        self,
        urls_portais: list[str] | None = None,
        timeout: float = 20.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.urls_portais = urls_portais or []
        self.timeout = timeout
        self._client = client

    def buscar(self, regras: Regras) -> list[Vaga]:
        if not self.urls_portais:
            return []

        cidades_norm = [normalizar_texto(c.split("/")[0]) for c in regras.cidades_aceitas if c.strip()]
        vagas: list[Vaga] = []

        close_client = self._client is None
        client = self._client or httpx.Client(timeout=self.timeout, follow_redirects=True)
        try:
            for url in self.urls_portais:
                resp = client.get(url)
                resp.raise_for_status()
                next_data = extrair_next_data(resp.text)
                brutos: list[dict[str, Any]] = []
                _coletar_vagas_recursivo(next_data, brutos)

                for item in brutos:
                    modalidade = _mapear_modalidade(item)
                    cidade_fmt = _formatar_cidade(item)
                    cidade_norm = normalizar_texto(cidade_fmt)

                    # Filtro de cidade na fonte (vagas remotas passam mesmo sem cidade local)
                    if cidades_norm and modalidade != "remoto":
                        if not any(c in cidade_norm for c in cidades_norm):
                            continue

                    link = str(item.get("jobUrl") or "").strip()
                    if not link and item.get("id"):
                        link = f"{url.rstrip('/')}/jobs/{item['id']}"

                    vagas.append(
                        Vaga(
                            empresa=str(item.get("careerPageName") or item.get("companyName") or "Empresa").strip(),
                            titulo=str(item.get("name") or "").strip(),
                            cidade=cidade_fmt or ("Remoto" if modalidade == "remoto" else ""),
                            modalidade=modalidade,
                            link=link,
                            fonte=self.nome,
                            descricao=str(item.get("description") or item.get("name") or "").strip(),
                            data_publicacao=item.get("publishedDate") or None,
                            status="NOVA",
                        )
                    )
        finally:
            if close_client:
                client.close()

        return vagas
