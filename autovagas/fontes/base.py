"""Interface base para fontes plugáveis de vagas."""

from __future__ import annotations

from abc import ABC, abstractmethod

from autovagas.config import Regras
from autovagas.vagas import Vaga


class Fonte(ABC):
    """Interface que qualquer adaptador de portal de vagas deve implementar."""

    nome: str = "fonte"

    @abstractmethod
    def buscar(self, regras: Regras) -> list[Vaga]:
        """Busca vagas públicas compatíveis com os parâmetros básicos das regras."""
