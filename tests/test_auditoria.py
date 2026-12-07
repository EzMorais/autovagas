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


def test_extrair_json_com_blocos_markdown_e_texto_extra() -> None:
    from autovagas.utils import extrair_json, parsear_data

    # Bloco ```json com texto antes/depois e chaves no texto fora do JSON
    bruto1 = 'Veja ```text\naviso\n```\nAgora o JSON:\n```json\n{"aprovado": true, "problemas": []}\n```\nNota {fim}'
    assert extrair_json(bruto1) == {"aprovado": True, "problemas": []}

    # Bloco ```json sem fechamento e com texto posterior contendo '}'
    bruto2 = '```json\n{"empresa": "Alfa", "titulo": "Analista"}\nObservacao {extra}'
    assert extrair_json(bruto2) == {"empresa": "Alfa", "titulo": "Analista"}

    assert parsear_data("01/12/2026").isoformat() == "2026-12-01"
    assert parsear_data("Publicado em 2026-12-02T10:00:00").isoformat() == "2026-12-02"
    assert parsear_data("") is None


def test_extracao_e_auditoria_toleram_json_em_cerca_markdown() -> None:
    from autovagas.auditoria import auditar_com_llm
    from autovagas.vagas import extrair_vaga_texto

    class _LLMMarkdown(LLM):
        def complete(self, system: str, user: str) -> str:
            if "auditor" in system.lower():
                return (
                    "Segue auditoria:\n```json\n"
                    '{"aprovado": false, "problemas": ["Termo fora do perfil"], "texto_corrigido": null}\n'
                    "```\nFim."
                )
            return (
                "Resultado:\n```json\n"
                '{"empresa": "Alfa", "titulo": "Analista", "cidade": "Cidade Exemplo/UF", '
                '"modalidade": "remoto", "descricao": "Desc", "data_publicacao": "2026-12-01"}\n'
                "```"
            )

    llm = _LLMMarkdown()
    vaga = extrair_vaga_texto("Vaga de Analista na Alfa", llm=llm, url="https://exemplo.com/1")
    assert vaga.empresa == "Alfa"
    assert vaga.modalidade == "remoto"

    perfil, regras = _perfil_e_regras()
    conteudo = CurriculoGerado(
        objetivo=perfil.objetivo_padrao,
        resumo=perfil.resumo_padrao,
        competencias=[["Operações", "Planilhas"]],
    )
    aprovado, probs, _ = auditar_com_llm(conteudo, perfil, regras, llm)
    assert aprovado is False
    assert probs == ["Termo fora do perfil"]


def test_auditoria_detecta_termo_tecnico_c_sharp_e_c_mais_mais() -> None:
    perfil, regras = _perfil_e_regras()
    vaga = Vaga(empresa="Empresa Alfa", titulo="Dev", descricao="Uso de C# e C++.")
    conteudo_ruim = CurriculoGerado(
        objetivo=perfil.objetivo_padrao,
        resumo=perfil.resumo_padrao + " Experiência com C# e C++ no dia a dia.",
        competencias=[["Sistemas", "C#, C++"]],
    )
    problemas = auditar_deterministico(conteudo_ruim, perfil, regras, vaga=vaga)
    texto_prob = "\n".join(problemas)
    assert "C#" in texto_prob
    assert "C++" in texto_prob


def test_auditoria_resumo_excede_maximo_e_corrigido_pelo_auditor() -> None:
    from autovagas.auditoria import auditar_com_llm

    perfil, regras = _perfil_e_regras()
    regras.tamanho_resumo_max = 120
    conteudo_longo = CurriculoGerado(
        objetivo=perfil.objetivo_padrao,
        resumo="A" * 150,
        competencias=[["Operações", "Planilhas"]],
    )
    probs = auditar_deterministico(conteudo_longo, perfil, regras)
    assert any("excede o limite" in p for p in probs)

    class _AuditorComCorrecao(LLM):
        def complete(self, system: str, user: str) -> str:
            return json.dumps(
                {
                    "aprovado": False,
                    "problemas": ["Resumo longo"],
                    "texto_corrigido": {
                        "objetivo": perfil.objetivo_padrao,
                        "resumo": perfil.resumo_padrao,
                        "competencias": [["Operações", "Padronização de rotinas"]],
                    },
                },
                ensure_ascii=False,
            )

    regras.tamanho_resumo_max = 900
    vaga = Vaga(empresa="Empresa Alfa", titulo="Analista de Operações")
    res = gerar_e_auditar_curriculo(
        perfil,
        vaga,
        regras,
        _RedatorSempreRuim(),
        _AuditorComCorrecao(),
        max_rodadas=1,
    )
    assert res.aprovado is True
    assert res.conteudo.resumo == perfil.resumo_padrao

    class _AuditorNaoDict(LLM):
        def complete(self, system: str, user: str) -> str:
            return '["invalido"]'

    ok, probs2, corr = auditar_com_llm(conteudo_longo, perfil, regras, _AuditorNaoDict())
    assert ok is False
    assert corr is None
    assert "JSON" in probs2[0]
