"""Fonte pública plugável para quadros de vagas Lever (jobs.lever.co, sem login)."""

from __future__ import annotations

import time
from collections.abc import Callable
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import httpx

from autovagas.config import Regras
from autovagas.fontes.base import Fonte
from autovagas.fontes.http_utils import (
    ClienteHttpPolido,
    cidade_aceita_fonte,
    inferir_modalidade,
)
from autovagas.utils import normalizar_texto
from autovagas.vagas import Vaga


class _LeverHTMLParser(HTMLParser):
    """Extrai blocos de vagas (<div class='posting'>) do HTML público do Lever."""

    def __init__(self) -> None:
        super().__init__()
        self.vagas: list[dict[str, str]] = []
        self._in_posting = False
        self._depth = 0
        self._capturando: str | None = None
        self._atual: dict[str, str] = {}
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        classes = set((attr_map.get("class") or "").split())

        if not self._in_posting and "posting" in classes:
            self._in_posting = True
            self._depth = 1
            self._atual = {"titulo": "", "href": "", "local": "", "compromisso": ""}
            return

        if not self._in_posting:
            return

        if tag == "div":
            self._depth += 1

        if tag == "a" and "posting-title" in classes:
            self._atual["href"] = (attr_map.get("href") or "").strip()
        elif tag in {"h5", "h4"}:
            self._capturando = "titulo"
            self._buf = []
        elif "sort-by-location" in classes or "location" in classes:
            self._capturando = "local"
            self._buf = []
        elif "sort-by-commitment" in classes or "workplaceTypes" in classes:
            self._capturando = "compromisso"
            self._buf = []

    def handle_endtag(self, tag: str) -> None:
        if not self._in_posting:
            return
        if self._capturando and tag in {"h5", "h4", "span"}:
            self._atual[self._capturando] = " ".join("".join(self._buf).split())
            self._capturando = None
            self._buf = []

        if tag == "div":
            self._depth -= 1
            if self._depth <= 0:
                if self._atual.get("titulo"):
                    self.vagas.append(self._atual)
                self._in_posting = False
                self._atual = {}

    def handle_data(self, data: str) -> None:
        if self._capturando:
            self._buf.append(data)


def parsear_html_lever(html: str, base_url: str, empresa_padrao: str = "Empresa") -> list[dict[str, str]]:
    """Extrai registros brutos de vagas do HTML público do Lever."""
    parser = _LeverHTMLParser()
    parser.feed(html)
    saida: list[dict[str, str]] = []
    for item in parser.vagas:
        saida.append(
            {
                "empresa": empresa_padrao,
                "titulo": item.get("titulo", "").strip(),
                "local": item.get("local", "").strip(),
                "compromisso": item.get("compromisso", "").strip(),
                "link": urljoin(base_url, item.get("href", "")),
            }
        )
    return saida


def _normalizar_url_lever(entrada: str) -> tuple[str, str]:
    bruto = entrada.strip()
    if bruto.startswith(("http://", "https://")):
        slug = urlparse(bruto).path.strip("/").split("/")[0] or "Lever"
        return bruto, slug.replace("-", " ").title()
    return f"https://jobs.lever.co/{bruto.strip('/')}", bruto.replace("-", " ").title()


class FonteLever(Fonte):
    """Lê páginas públicas do Lever (jobs.lever.co/<empresa>) sem login."""

    nome = "lever"

    def __init__(
        self,
        empresas: list[str] | None = None,
        timeout: float = 20.0,
        client: httpx.Client | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.empresas = empresas or []
        self.timeout = timeout
        self._client = client
        self._sleep_fn = sleep_fn
        self._clock_fn = clock_fn

    def buscar(self, regras: Regras) -> list[Vaga]:
        if not self.empresas:
            return []

        cidades_norm = [normalizar_texto(c.split("/")[0]) for c in regras.cidades_aceitas if c.strip()]
        vagas: list[Vaga] = []

        with ClienteHttpPolido(
            client=self._client,
            timeout=self.timeout,
            intervalo_s=regras.fontes.intervalo_requisicoes_s,
            respeitar_robots=regras.fontes.respeitar_robots,
            sleep_fn=self._sleep_fn,
            clock_fn=self._clock_fn,
        ) as http:
            for entrada in self.empresas:
                url, empresa = _normalizar_url_lever(entrada)
                html = http.get_text(url)
                if not html:
                    continue
                for item in parsear_html_lever(html, url, empresa_padrao=empresa):
                    local = item["local"]
                    compromisso = item["compromisso"]
                    modalidade = inferir_modalidade(f"{item['titulo']} {local} {compromisso}")
                    if not cidade_aceita_fonte(local, modalidade, cidades_norm):
                        continue
                    vagas.append(
                        Vaga(
                            empresa=item["empresa"],
                            titulo=item["titulo"],
                            cidade=local or ("Remoto" if modalidade == "remoto" else ""),
                            modalidade=modalidade,
                            link=item["link"],
                            fonte=self.nome,
                            descricao=f"{item['titulo']} – {local} {compromisso}".strip(),
                            status="NOVA",
                        )
                    )
        return vagas
