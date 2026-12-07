"""Testes das regras de filtragem de vagas."""

from datetime import date, timedelta
from pathlib import Path

from autovagas.config import Regras
from autovagas.db import RepositorioVagas
from autovagas.filtro import filtrar_vaga
from autovagas.vagas import Vaga


def _regras_padrao() -> Regras:
    return Regras(
        cidades_aceitas=["Cidade Exemplo/UF"],
        modalidades_aceitas=["presencial", "hibrido", "remoto"],
        areas={"operacoes": ["operacoes", "processos", "analista"]},
        empresas_bloqueadas=["Empresa Bloqueada"],
        max_dias_publicacao=15,
    )


def test_vaga_aceita_identifica_area() -> None:
    regras = _regras_padrao()
    vaga = Vaga(
        empresa="Empresa Alfa",
        titulo="Analista de Processos",
        cidade="Cidade Exemplo/UF",
        modalidade="Híbrido",
        descricao="Apoio em rotinas e processos.",
        data_publicacao=date.today() - timedelta(days=3),
    )
    res = filtrar_vaga(vaga, regras)
    assert res.aceita is True
    assert res.area_identificada == "operacoes"


def test_rejeita_empresa_bloqueada() -> None:
    vaga = Vaga(
        empresa="Empresa Bloqueada Ltda",
        titulo="Analista de Processos",
        cidade="Cidade Exemplo/UF",
        modalidade="presencial",
    )
    res = filtrar_vaga(vaga, _regras_padrao())
    assert res.aceita is False
    assert "bloqueada" in res.motivo.lower()


def test_rejeita_cidade_fora_da_lista_quando_nao_remoto() -> None:
    vaga = Vaga(
        empresa="Empresa Alfa",
        titulo="Analista de Processos",
        cidade="Cidade Distante/ZZ",
        modalidade="presencial",
    )
    res = filtrar_vaga(vaga, _regras_padrao())
    assert res.aceita is False
    assert "cidade" in res.motivo.lower()


def test_aceita_remoto_mesmo_com_outra_cidade() -> None:
    vaga = Vaga(
        empresa="Empresa Alfa",
        titulo="Analista de Operações",
        cidade="Qualquer Lugar/ZZ",
        modalidade="remoto",
    )
    res = filtrar_vaga(vaga, _regras_padrao())
    assert res.aceita is True


def test_rejeita_modalidade_e_idade_e_area_e_duplicata(tmp_path: Path) -> None:
    regras = _regras_padrao()
    regras.modalidades_aceitas = ["remoto"]
    v_mod = Vaga(empresa="Alfa", titulo="Analista", cidade="Cidade Exemplo/UF", modalidade="presencial")
    assert filtrar_vaga(v_mod, regras).aceita is False

    regras = _regras_padrao()
    v_antiga = Vaga(
        empresa="Alfa",
        titulo="Analista",
        cidade="Cidade Exemplo/UF",
        modalidade="hibrido",
        data_publicacao=date.today() - timedelta(days=40),
    )
    assert filtrar_vaga(v_antiga, regras).aceita is False

    v_area = Vaga(
        empresa="Alfa",
        titulo="Desenvolvedor Culinário",
        cidade="Cidade Exemplo/UF",
        modalidade="hibrido",
        descricao="Preparo de receitas.",
    )
    assert filtrar_vaga(v_area, regras).aceita is False

    repo = RepositorioVagas(tmp_path / "test.db")
    existente = Vaga(
        empresa="Alfa",
        titulo="Analista de Operações",
        cidade="Cidade Exemplo/UF",
        modalidade="hibrido",
        link="https://exemplo.com/vaga/1",
    )
    repo.adicionar(existente)
    duplicata = Vaga(
        empresa="Alfa",
        titulo="Analista de Operações",
        cidade="Cidade Exemplo/UF",
        modalidade="hibrido",
        link="https://exemplo.com/vaga/1",
    )
    res_dup = filtrar_vaga(duplicata, regras, repo=repo)
    assert res_dup.aceita is False
    assert "duplicada" in res_dup.motivo.lower()


def test_duplicata_por_link_normalizado(tmp_path: Path) -> None:
    repo = RepositorioVagas(tmp_path / "dup_url.db")
    repo.adicionar(
        Vaga(
            empresa="Empresa Alfa",
            titulo="Analista de Operações",
            cidade="Cidade Exemplo/UF",
            modalidade="hibrido",
            link="https://www.Portal.Exemplo.com/vagas/123/?utm_source=linkedin&utm_medium=social#topo",
        )
    )

    mesma_vaga_url_variante = Vaga(
        empresa="Empresa Alfa Filial",
        titulo="Analista de Operações Pleno",
        cidade="Outra Cidade/UF",
        modalidade="remoto",
        link="http://portal.exemplo.com/vagas/123",
    )
    assert repo.existe_duplicata(mesma_vaga_url_variante) is True
    assert filtrar_vaga(mesma_vaga_url_variante, _regras_padrao(), repo=repo).aceita is False

    # Parâmetro funcional diferente (ex.: id da vaga) NÃO deve ser duplicata
    repo.adicionar(
        Vaga(
            empresa="Empresa Beta",
            titulo="Analista A",
            cidade="Cidade Exemplo/UF",
            link="https://portal.exemplo.com/vaga?id=10&utm_campaign=abc",
        )
    )
    vaga_outro_id = Vaga(
        empresa="Empresa Beta",
        titulo="Analista B",
        cidade="Cidade Exemplo/UF",
        link="https://portal.exemplo.com/vaga?id=20",
    )
    assert repo.existe_duplicata(vaga_outro_id) is False

    # Mesmos parâmetros funcionais em ordem diferente são duplicata
    vaga_mesmo_id_ordem = Vaga(
        empresa="Empresa Gama",
        titulo="Outro Título",
        cidade="Cidade Exemplo/UF",
        link="https://portal.exemplo.com/vaga?ref=feed&id=10",
    )
    assert repo.existe_duplicata(vaga_mesmo_id_ordem) is True
