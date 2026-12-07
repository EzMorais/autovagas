"""Fontes plugáveis de vagas."""

from autovagas.config import Regras
from autovagas.fontes.base import Fonte
from autovagas.fontes.greenhouse import FonteGreenhouse
from autovagas.fontes.gupy import FonteGupy
from autovagas.fontes.lever import FonteLever


def construir_fontes(
    regras: Regras,
    gupy_extras: list[str] | None = None,
) -> list[Fonte]:
    """Constrói a lista de fontes plugáveis configuradas em regras.yaml + extras CLI/web."""
    fontes: list[Fonte] = []
    urls_gupy = list(dict.fromkeys([*regras.fontes.gupy, *(gupy_extras or [])]))
    if urls_gupy:
        fontes.append(FonteGupy(urls_portais=urls_gupy))
    if regras.fontes.greenhouse:
        fontes.append(FonteGreenhouse(boards=list(regras.fontes.greenhouse)))
    if regras.fontes.lever:
        fontes.append(FonteLever(empresas=list(regras.fontes.lever)))
    return fontes


__all__ = ["Fonte", "FonteGupy", "FonteGreenhouse", "FonteLever", "construir_fontes"]
