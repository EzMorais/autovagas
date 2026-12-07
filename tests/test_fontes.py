"""Testes da fonte plugável Gupy com HTML mockado."""

import json

import httpx

from autovagas.config import Regras
from autovagas.fontes.gupy import FonteGupy


def test_fonte_gupy_le_next_data_e_filtra_cidade() -> None:
    next_data = {
        "props": {
            "pageProps": {
                "jobs": [
                    {
                        "id": 101,
                        "name": "Analista de Operações",
                        "careerPageName": "Empresa Alfa",
                        "city": "Cidade Exemplo",
                        "state": "UF",
                        "workplaceType": "hybrid",
                        "jobUrl": "https://empresaalfa.gupy.io/jobs/101",
                        "publishedDate": "2026-12-01",
                    },
                    {
                        "id": 102,
                        "name": "Analista de Operações",
                        "careerPageName": "Empresa Alfa",
                        "city": "Outra Longínqua",
                        "state": "ZZ",
                        "workplaceType": "on-site",
                        "jobUrl": "https://empresaalfa.gupy.io/jobs/102",
                    },
                    {
                        "id": 103,
                        "name": "Especialista Remoto",
                        "careerPageName": "Empresa Alfa",
                        "city": "",
                        "state": "",
                        "workplaceType": "remote",
                        "isRemoteWork": True,
                        "jobUrl": "https://empresaalfa.gupy.io/jobs/103",
                    },
                ]
            }
        }
    }
    html = f'<html><body><script id="__NEXT_DATA__" type="application/json">{json.dumps(next_data)}</script></body></html>'

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=html)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    fonte = FonteGupy(urls_portais=["https://empresaalfa.gupy.io"], client=client)
    regras = Regras(cidades_aceitas=["Cidade Exemplo/UF"])

    vagas = fonte.buscar(regras)
    titulos = [v.titulo for v in vagas]
    assert len(vagas) == 2
    assert "Analista de Operações" in titulos
    assert "Especialista Remoto" in titulos


def test_fonte_greenhouse_e_lever_sobre_fixtures_e_respeito_robots_e_rate_limit() -> None:
    from pathlib import Path

    from autovagas.fontes.greenhouse import FonteGreenhouse
    from autovagas.fontes.lever import FonteLever

    fixtures = Path(__file__).resolve().parent / "fixtures"
    gh_html = (fixtures / "greenhouse_board.html").read_text(encoding="utf-8")
    lv_html = (fixtures / "lever_board.html").read_text(encoding="utf-8")

    pausas: list[float] = []
    chamadas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        chamadas.append(url)
        if url.endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nDisallow: /bloqueada\n")
        if "greenhouse.io" in url:
            return httpx.Response(200, text=gh_html)
        if "lever.co" in url:
            return httpx.Response(200, text=lv_html)
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    regras = Regras(cidades_aceitas=["Cidade Exemplo/UF"])
    regras.fontes.intervalo_requisicoes_s = 1.0
    regras.fontes.respeitar_robots = True

    tempo_falso = [100.0]

    def clock_falso() -> float:
        return tempo_falso[0]

    def sleep_falso(seg: float) -> None:
        pausas.append(seg)
        tempo_falso[0] += seg

    gh = FonteGreenhouse(
        boards=["https://boards.greenhouse.io/empresa-alfa", "https://boards.greenhouse.io/bloqueada"],
        client=client,
        sleep_fn=sleep_falso,
        clock_fn=clock_falso,
    )
    vagas_gh = gh.buscar(regras)
    # 2 vagas válidas em empresa-alfa (local + remoto); bloqueada ignorada pelo robots.txt
    assert len(vagas_gh) == 2
    assert {v.titulo for v in vagas_gh} == {
        "Analista de Operações Júnior",
        "Analista de Processos Remoto",
    }
    assert any(v.link == "https://boards.greenhouse.io/empresa-alfa/jobs/401" for v in vagas_gh)
    assert not any("bloqueada/jobs" in c for c in chamadas)
    # Rate limit acionado entre requisições ao mesmo host
    assert len(pausas) >= 1

    lv = FonteLever(
        empresas=["beta-logistica"],
        client=client,
        sleep_fn=sleep_falso,
        clock_fn=clock_falso,
    )
    vagas_lv = lv.buscar(regras)
    assert len(vagas_lv) == 2
    assert {v.titulo for v in vagas_lv} == {
        "Assistente de Processos Operacionais",
        "Especialista em Suporte",
    }
    assert vagas_lv[0].modalidade == "hibrido"
