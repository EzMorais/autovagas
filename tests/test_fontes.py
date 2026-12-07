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
