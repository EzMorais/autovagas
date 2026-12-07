"""Fonte pública plugável para quadros de vagas Greenhouse (sem login)."""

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


class _GreenhouseHTMLParser(HTMLParser):
    """Extrai blocos de vagas (<div class='opening'> ou <tr class='job-post'>) do HTML público."""

    def __init__(self) -> None:
        super().__init__()
        self.vagas: list[dict[str, str]] = []
        self._in_opening = False
        self._depth = 0
        self._in_link = False
        self._in_loc = False
        self._atual: dict[str, str] = {}
        self._buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        cls = attr_map.get("class") or ""
        classes = set(cls.split())

        if not self._in_opening and ("opening" in classes or "job-post" in classes):
            self._in_opening = True
            self._depth = 1
            self._atual = {"titulo": "", "href": "", "local": ""}
            return

        if self._in_opening:
            if tag in {"div", "tr", "li", "section"}:
                self._depth += 1
            if tag == "a" and not self._atual.get("href"):
                self._in_link = True
                self._atual["href"] = (attr_map.get("href") or "").strip()
                self._buf = []
            elif "location" in classes or "body--metadata" in classes:
                self._in_loc = True
                self._buf = []

    def handle_endtag(self, tag: str) -> None:
        if not self._in_opening:
            return
        if tag == "a" and self._in_link:
            self._atual["titulo"] = " ".join("".join(self._buf).split())
            self._in_link = False
            self._buf = []
        elif self._in_loc and tag in {"span", "p", "div"}:
            self._atual["local"] = " ".join("".join(self._buf).split())
            self._in_loc = False
            self._buf = []

        if tag in {"div", "tr", "li", "section"}:
            self._depth -= 1
            if self._depth <= 0:
                if self._atual.get("titulo"):
                    self.vagas.append(self._atual)
                self._in_opening = False
                self._atual = {}

    def handle_data(self, data: str) -> None:
        if self._in_link or self._in_loc:
            self._buf.append(data)


def parsear_html_greenhouse(html: str, base_url: str, empresa_padrao: str = "Empresa") -> list[dict[str, str]]:
    """Extrai registros brutos de vagas do HTML público de um board Greenhouse."""
    parser = _GreenhouseHTMLParser()
    parser.feed(html)
    saida: list[dict[str, str]] = []
    for item in parser.vagas:
        href = urljoin(base_url, item.get("href", ""))
        saida.append(
            {
                "empresa": empresa_padrao,
                "titulo": item.get("titulo", "").strip(),
                "local": item.get("local", "").strip(),
                "link": href,
            }
        )
    return saida


def _normalizar_url_board(entrada: str) -> tuple[str, str]:
    bruto = entrada.strip()
    if bruto.startswith(("http://", "https://")):
        slug = urlparse(bruto).path.strip("/").split("/")[0] or "Greenhouse"
        return bruto, slug.replace("-", " ").title()
    return f"https://boards.greenhouse.io/{bruto.strip('/')}", bruto.replace("-", " ").title()


class FonteGreenhouse(Fonte):
    """Lê páginas públicas do Greenhouse (boards.greenhouse.io/<empresa>) sem login."""

    nome = "greenhouse"

    def __init__(
        self,
        boards: list[str] | None = None,
        timeout: float = 20.0,
        client: httpx.Client | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.boards = boards or []
        self.timeout = timeout
        self._client = client
        self._sleep_fn = sleep_fn
        self._clock_fn = clock_fn

    def buscar(self, regras: Regras) -> list[Vaga]:
        if not self.boards:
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
            for entrada in self.boards:
                url, empresa = _normalizar_url_board(entrada)
                html = http.get_text(url)
                if not html:
                    continue
                for item in parsear_html_greenhouse(html, url, empresa_padrao=empresa):
                    local = item["local"]
                    modalidade = inferir_modalidade(f"{item['titulo']} {local}")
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
                            descricao=f"{item['titulo']} ({local})".strip(),
                            status="NOVA",
                        )
                    )
        return vagas
