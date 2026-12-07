"""Fontes plugáveis de busca pública de vagas."""

from autovagas.fontes.base import Fonte
from autovagas.fontes.gupy import FonteGupy

__all__ = ["Fonte", "FonteGupy"]
