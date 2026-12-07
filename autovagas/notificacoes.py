"""Sistema de notificações de eventos da pipeline (vaga pronta, pendência e erro de LLM)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from autovagas.config import Regras

TipoEvento = Literal["vaga_pronta", "pendencia", "erro_llm"]


@dataclass
class EventoNotificacao:
    """Evento emitido pela pipeline ou agendador."""

    tipo: TipoEvento
    titulo: str
    mensagem: str
    vaga_id: int | None = None


class Notificador(ABC):
    """Interface para destinos de notificação (Telegram, log, testes)."""

    @abstractmethod
    def notificar(self, evento: EventoNotificacao) -> None:
        """Envia ou registra uma notificação."""


class NotificadorComposto(Notificador):
    """Distribui eventos para múltiplos notificadores respeitando filtros de regras.yaml."""

    def __init__(
        self,
        destinos: list[Notificador] | None = None,
        regras: Regras | None = None,
        log_fn: Callable[[str], None] | None = None,
    ) -> None:
        self.destinos = list(destinos or [])
        self.regras = regras
        self.log_fn = log_fn

    def _habilitado(self, tipo: TipoEvento) -> bool:
        if self.regras is None:
            return True
        cfg = self.regras.notificacoes
        if tipo == "vaga_pronta":
            return cfg.notificar_vaga_pronta
        if tipo == "pendencia":
            return cfg.notificar_pendencia
        if tipo == "erro_llm":
            return cfg.notificar_erro_llm
        return True

    def notificar(self, evento: EventoNotificacao) -> None:
        if not self._habilitado(evento.tipo):
            return
        for destino in self.destinos:
            try:
                destino.notificar(evento)
            except Exception as exc:  # noqa: BLE001
                if self.log_fn is not None:
                    self.log_fn(f"Aviso: falha ao enviar notificação ({evento.tipo}): {exc}")
