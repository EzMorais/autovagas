"""Cliente HTTP polido para fontes públicas com suporte a robots.txt e limite de requisições."""

from __future__ import annotations

import time
from collections.abc import Callable
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx

from autovagas.utils import normalizar_texto

USER_AGENT_PADRAO = "AutoVagas/0.1 (+https://github.com/EzMorais/autovagas)"


def cidade_aceita_fonte(cidade_fmt: str, modalidade: str, cidades_norm: list[str]) -> bool:
    """Verifica compatibilidade básica de cidade na fonte (vagas remotas passam sempre)."""
    if not cidades_norm or modalidade == "remoto":
        return True
    cidade_norm = normalizar_texto(cidade_fmt)
    return any(c in cidade_norm for c in cidades_norm)


def inferir_modalidade(texto: str) -> str:
    """Infere modalidade (remoto/hibrido/presencial) a partir de local ou título."""
    norm = normalizar_texto(texto)
    if "remote" in norm or "remot" in norm or "home office" in norm:
        return "remoto"
    if "hybrid" in norm or "hibrid" in norm:
        return "hibrido"
    if "on-site" in norm or "onsite" in norm or "presenc" in norm:
        return "presencial"
    return ""


class ClienteHttpPolido:
    """Wrapper sobre httpx.Client que respeita robots.txt e intervalo mínimo por host."""

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        timeout: float = 20.0,
        intervalo_s: float = 1.5,
        respeitar_robots: bool = True,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
        user_agent: str = USER_AGENT_PADRAO,
    ) -> None:
        self._client_externo = client
        self._client = client or httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": user_agent},
        )
        self.intervalo_s = max(0.0, float(intervalo_s))
        self.respeitar_robots = respeitar_robots
        self.sleep_fn = sleep_fn
        self.clock_fn = clock_fn
        self.user_agent = user_agent
        self._ultimo_acesso: dict[str, float] = {}
        self._robots_cache: dict[str, RobotFileParser | None] = {}

    def close(self) -> None:
        if self._client_externo is None:
            self._client.close()

    def __enter__(self) -> ClienteHttpPolido:
        return self

    def __exit__(self, *args) -> None:
        self.close()

    def _aguardar_rate_limit(self, host: str) -> None:
        if self.intervalo_s <= 0 or not host:
            return
        agora = self.clock_fn()
        anterior = self._ultimo_acesso.get(host)
        if anterior is not None:
            restante = self.intervalo_s - (agora - anterior)
            if restante > 0:
                self.sleep_fn(restante)
        self._ultimo_acesso[host] = self.clock_fn()

    def pode_buscar(self, url: str) -> bool:
        """Verifica no robots.txt do host se a URL pode ser buscada pelo User-Agent."""
        if not self.respeitar_robots:
            return True
        parsed = urlparse(url)
        if not parsed.scheme or not parsed.netloc:
            return False
        origem = f"{parsed.scheme}://{parsed.netloc}"
        if origem not in self._robots_cache:
            parser = RobotFileParser()
            robots_url = f"{origem}/robots.txt"
            try:
                self._aguardar_rate_limit(parsed.netloc.lower())
                resp = self._client.get(robots_url)
                if resp.status_code == 200 and "<html" not in resp.text[:200].lower():
                    parser.parse(resp.text.splitlines())
                    self._robots_cache[origem] = parser
                else:
                    self._robots_cache[origem] = None
            except httpx.HTTPError:
                self._robots_cache[origem] = None
        cached = self._robots_cache[origem]
        if cached is None:
            return True
        return cached.can_fetch(self.user_agent, url)

    def get_text(self, url: str) -> str | None:
        """Executa GET respeitando robots.txt e rate limit; retorna None se bloqueado por robots."""
        if not self.pode_buscar(url):
            return None
        host = (urlparse(url).netloc or "").lower()
        self._aguardar_rate_limit(host)
        resp = self._client.get(url)
        resp.raise_for_status()
        return resp.text
