"""Testes da auditoria determinística e do loop de correção com LLM."""

import json
from pathlib import Path

from autovagas.auditoria import auditar_deterministico, gerar_e_auditar_curriculo
from autovagas.config import carregar_perfil, carregar_regras
from autovagas.curriculo import CurriculoGerado
from autovagas.llm.base import FakeLLM, LLM
from autovagas.vagas import Vaga

EXEMPLOS = Path(__file__).resolve().parent.parent / "exemplos"


def _perfil_e_regras():
    return (
        carregar_perfil(EXEMPLOS / "perfil.example.yaml"),
        carregar_regras(EXEMPLOS / "regras.example.yaml"),
    )


def test_auditoria_deterministica_detecta_alucinacoes() -> None:
    perfil, regras = _perfil_e_regras()
    vaga = Vaga(empresa="Empresa Beta", titulo="Analista SAP", descricao="Uso de SAP e Kubernetes.")

    conteudo_ruim = CurriculoGerado(
        objetivo="Analista de Operações altamente motivada",
        resumo="Profissional com 15 anos de experiência em SAP e Kubernetes na Empresa Beta.",
        competencias=[["Sistemas", "SAP, Kubernetes"]],
    )

    problemas = auditar_deterministico(conteudo_ruim, perfil, regras, vaga=vaga)
    texto_prob = "\n".join(problemas)
    assert "altamente motivada" in texto_prob
    assert "15" in texto_prob
    assert "SAP" in texto_prob
    assert "Kubernetes" in texto_prob
    assert "Beta" in texto_prob or "Empresa Beta" in texto_prob


def test_auditoria_deterministica_aprova_texto_fiel() -> None:
    perfil, regras = _perfil_e_regras()
    conteudo_fiel = CurriculoGerado(
        objetivo=perfil.objetivo_padrao,
        resumo=perfil.resumo_padrao,
        competencias=[[c.titulo, ", ".join(c.itens)] for c in perfil.competencias],
    )
    problemas = auditar_deterministico(conteudo_fiel, perfil, regras)
    assert problemas == []


class _RedatorSequencial(LLM):
    """Na primeira rodada inventa um termo; na segunda corrige usando o perfil."""

    def __init__(self, perfil_resumo: str, perfil_objetivo: str) -> None:
        self.chamadas = 0
        self.perfil_resumo = perfil_resumo
        self.perfil_objetivo = perfil_objetivo

    def complete(self, system: str, user: str) -> str:
        self.chamadas += 1
        if self.chamadas == 1:
            return json.dumps(
                {
                    "objetivo": self.perfil_objetivo,
                    "resumo": self.perfil_resumo + " Experiência com 99 projetos em Docker.",
                    "competencias": [["Operações", "Padronização de rotinas"]],
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "objetivo": self.perfil_objetivo,
                "resumo": self.perfil_resumo,
                "competencias": [["Operações", "Padronização de rotinas"]],
            },
            ensure_ascii=False,
        )


def test_loop_correcao_aprova_na_segunda_rodada() -> None:
    perfil, regras = _perfil_e_regras()
    vaga = Vaga(empresa="Empresa Alfa", titulo="Analista de Operações")
    redator = _RedatorSequencial(perfil.resumo_padrao, perfil.objetivo_padrao)
    auditor = FakeLLM()

    res = gerar_e_auditar_curriculo(perfil, vaga, regras, redator, auditor, max_rodadas=2)
    assert res.aprovado is True
    assert res.rodadas == 2
    assert redator.chamadas == 2


class _RedatorSempreRuim(LLM):
    def complete(self, system: str, user: str) -> str:
        return json.dumps(
            {
                "objetivo": "Cargo",
                "resumo": "Curto demais com 42 ferramentas Kubernetes.",
                "competencias": [["Tech", "Kubernetes"]],
            }
        )


def test_loop_reprova_apos_limite_rodadas() -> None:
    perfil, regras = _perfil_e_regras()
    vaga = Vaga(empresa="Empresa Alfa", titulo="Analista")
    res = gerar_e_auditar_curriculo(
        perfil, vaga, regras, _RedatorSempreRuim(), FakeLLM(), max_rodadas=2
    )
    assert res.aprovado is False
    assert res.rodadas == 2
    assert len(res.problemas) >= 2
