"""Filtragem determinística de vagas com base em regras.yaml."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import re

from autovagas.config import Regras
from autovagas.db import RepositorioVagas
from autovagas.utils import normalizar_texto
from autovagas.vagas import Vaga


@dataclass
class ResultadoFiltro:
    """Resultado da avaliação de uma vaga pelas regras configuradas."""

    aceita: bool
    motivo: str = ""
    area_identificada: str | None = None


def _cidade_bate(cidade_vaga: str, cidades_aceitas: list[str]) -> bool:
    vaga_norm = normalizar_texto(cidade_vaga)
    if not vaga_norm:
        return False
    for aceita in cidades_aceitas:
        aceita_norm = normalizar_texto(aceita)
        base_cidade = normalizar_texto(aceita.split("/")[0])
        if aceita_norm in vaga_norm or (base_cidade and base_cidade in vaga_norm):
            return True
    return False


def filtrar_vaga(
    vaga: Vaga,
    regras: Regras,
    repo: RepositorioVagas | None = None,
    hoje: date | None = None,
) -> ResultadoFiltro:
    """Aplica todas as regras de filtro e retorna motivo caso deva ser PULADA."""
    hoje_ref = hoje or date.today()

    # 1. Duplicata no repositório
    if repo is not None and repo.existe_duplicata(vaga):
        return ResultadoFiltro(False, "Vaga duplicada já registrada no banco.")

    # 2. Empresa bloqueada
    empresa_norm = normalizar_texto(vaga.empresa)
    for bloqueada in regras.empresas_bloqueadas:
        bloq_norm = normalizar_texto(bloqueada)
        if bloq_norm and bloq_norm in empresa_norm:
            return ResultadoFiltro(False, f"Empresa bloqueada pela regra: {bloqueada}.")

    # 3. Modalidade
    mod_norm = normalizar_texto(vaga.modalidade)
    if regras.modalidades_aceitas and mod_norm:
        if mod_norm not in regras.modalidades_aceitas:
            return ResultadoFiltro(
                False,
                f"Modalidade '{vaga.modalidade}' fora das aceitas ({', '.join(regras.modalidades_aceitas)}).",
            )

    # 4. Cidade (exigida quando não for remoto, ou quando cidades_aceitas estiver preenchido)
    if regras.cidades_aceitas and mod_norm != "remoto":
        if not _cidade_bate(vaga.cidade, regras.cidades_aceitas):
            return ResultadoFiltro(
                False,
                f"Cidade '{vaga.cidade or 'não informada'}' fora das cidades aceitas.",
            )

    # 5. Idade máxima da publicação
    if regras.max_dias_publicacao is not None and vaga.data_publicacao is not None:
        dias = (hoje_ref - vaga.data_publicacao).days
        if dias > regras.max_dias_publicacao:
            return ResultadoFiltro(
                False,
                f"Vaga publicada há {dias} dias (limite: {regras.max_dias_publicacao} dias).",
            )

    # 5.5. Tipos de vaga excluídos
    if regras.tipos_vaga_excluidos:
        texto_vaga = normalizar_texto(f"{vaga.titulo} {vaga.descricao}")
        for tipo in regras.tipos_vaga_excluidos:
            tipo_norm = normalizar_texto(tipo)
            if tipo_norm and re.search(rf"\b{re.escape(tipo_norm)}\b", texto_vaga):
                return ResultadoFiltro(False, f"Tipo de vaga excluído pela regra: {tipo}.")

    # 6. Área / palavras-chave
    area_encontrada = identificar_area(vaga, regras)
    if regras.areas and area_encontrada is None:
        return ResultadoFiltro(
            False,
            "Nenhuma palavra-chave das áreas configuradas encontrada no título/descrição.",
        )

    return ResultadoFiltro(True, "", area_encontrada)


def identificar_area(vaga: Vaga, regras: Regras) -> str | None:
    """Identifica a área da vaga de acordo com as palavras-chave em regras.yaml."""
    if not regras.areas:
        return None
    texto_vaga = normalizar_texto(f"{vaga.titulo} {vaga.descricao}")
    for area, palavras in regras.areas.items():
        for kw in palavras:
            kw_norm = normalizar_texto(kw)
            if kw_norm and kw_norm in texto_vaga:
                return area
    return None
