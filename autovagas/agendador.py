"""Agendador interno da pipeline (usado por `autovagas agendar` e `autovagas app`)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime, time as dt_time, timedelta
from pathlib import Path

from autovagas.config import (
    LLMConfig,
    Regras,
    carregar_llm_config,
    carregar_perfil,
    carregar_regras,
)
from autovagas.db import RepositorioVagas
from autovagas.fontes import construir_fontes
from autovagas.llm.base import FakeLLM
from autovagas.llm.factory import criar_llm_para_papel
from autovagas.notificacoes import Notificador
from autovagas.pipeline import ResumoPipeline, rodar_pipeline


def _parse_hhmm(valor: str, padrao: dt_time) -> dt_time:
    partes = (valor or "").strip().split(":")
    if len(partes) != 2:
        return padrao
    try:
        return dt_time(hour=max(0, min(23, int(partes[0]))), minute=max(0, min(59, int(partes[1]))))
    except ValueError:
        return padrao


def dentro_da_janela(agora: datetime, janela_inicio: str, janela_fim: str) -> bool:
    """Verifica se o horário atual está dentro da janela configurada (inclusive noturna)."""
    ini = _parse_hhmm(janela_inicio, dt_time(8, 0))
    fim = _parse_hhmm(janela_fim, dt_time(22, 0))
    hora = agora.time()
    if ini <= fim:
        return ini <= hora <= fim
    return hora >= ini or hora <= fim


class AgendadorPipeline:
    """Gerencia execuções periódicas da pipeline com estado e histórico no SQLite."""

    def __init__(
        self,
        pasta_base: Path = Path("."),
        *,
        llm_override: str | None = None,
        max_rodadas: int = 2,
        gerar_pdf: bool = True,
        log_fn: Callable[[str], None] | None = None,
        notificador: Notificador | None = None,
    ) -> None:
        self.pasta_base = pasta_base.resolve()
        self.llm_override = llm_override
        self.max_rodadas = max_rodadas
        self.gerar_pdf = gerar_pdf
        self.log_fn = log_fn
        self.notificador = notificador
        self._stop_event = threading.Event()
        self._exec_lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def repo(self) -> RepositorioVagas:
        return RepositorioVagas(self.pasta_base / "dados" / "autovagas.db")

    def _log(self, msg: str) -> None:
        if self.log_fn is not None:
            self.log_fn(msg)

    def _carregar_regras(self) -> Regras:
        caminho = self.pasta_base / "regras.yaml"
        return carregar_regras(caminho) if caminho.exists() else Regras()

    def pausar(self) -> dict:
        return self.repo().atualizar_estado_agendador(pausado=True, ultimo_status="PAUSADO")

    def retomar(self) -> dict:
        return self.repo().atualizar_estado_agendador(pausado=False, ultimo_status="ATIVO")

    def executar_se_devido(self, agora: datetime | None = None, forcar: bool = False) -> bool:
        """Verifica regras/estado e executa a pipeline se estiver no momento devido."""
        if not self._exec_lock.acquire(blocking=False):
            return False
        try:
            ref = agora or datetime.now()
            perfil_path = self.pasta_base / "perfil.yaml"
            if not perfil_path.exists():
                return False

            regras = self._carregar_regras()
            repo = self.repo()
            estado = repo.obter_estado_agendador()

            if estado["pausado"] and not forcar:
                return False

            ag_cfg = regras.agendador
            if not forcar:
                if not dentro_da_janela(ref, ag_cfg.janela_inicio, ag_cfg.janela_fim):
                    return False
                if repo.contar_execucoes_agendador_hoje(ref.date()) >= ag_cfg.max_execucoes_dia:
                    return False
                ult_str = estado.get("ultima_execucao_em") or ""
                if ult_str:
                    try:
                        ult_dt = datetime.fromisoformat(ult_str)
                        if (ref - ult_dt).total_seconds() < ag_cfg.intervalo_horas * 3600:
                            return False
                    except ValueError:
                        pass

            perfil = carregar_perfil(perfil_path)
            llm_path = self.pasta_base / "llm.yaml"
            llm_cfg = carregar_llm_config(llm_path) if llm_path.exists() else LLMConfig()

            def _llm(papel: str):
                if self.llm_override == "falso":
                    return FakeLLM()
                if llm_cfg.provedores or self.llm_override:
                    return criar_llm_para_papel(llm_cfg, papel, override=self.llm_override)
                return FakeLLM()

            exec_id = repo.registrar_execucao_inicio(
                origem="agendador",
                agora_em=ref.isoformat(timespec="seconds"),
            )
            self._log(f"Agendador iniciando execução #{exec_id}...")
            try:
                resumo: ResumoPipeline = rodar_pipeline(
                    perfil=perfil,
                    regras=regras,
                    repo=repo,
                    redator=_llm("redator"),
                    auditor=_llm("auditor"),
                    fontes=construir_fontes(regras),
                    pasta_saida=self.pasta_base / "saida",
                    max_rodadas=self.max_rodadas,
                    gerar_pdf=self.gerar_pdf,
                    log_fn=self.log_fn,
                    notificador=self.notificador,
                )
                repo.registrar_execucao_fim(exec_id, resumo=resumo)
                prox = ref + timedelta(hours=max(0.1, float(ag_cfg.intervalo_horas)))
                repo.atualizar_estado_agendador(
                    ultima_execucao_em=ref.isoformat(timespec="seconds"),
                    proxima_execucao_em=prox.isoformat(timespec="seconds"),
                    ultimo_status="CONCLUIDA",
                    ultimo_erro="",
                )
                self._log(
                    f"Agendador concluiu #{exec_id}: prontas={resumo.prontas}, "
                    f"puladas={resumo.puladas}, pendentes={resumo.pendentes}."
                )
                return True
            except Exception as exc:  # noqa: BLE001
                repo.registrar_execucao_fim(exec_id, erro=str(exc))
                repo.atualizar_estado_agendador(
                    ultima_execucao_em=ref.isoformat(timespec="seconds"),
                    ultimo_status="ERRO",
                    ultimo_erro=str(exc),
                )
                self._log(f"Agendador erro em #{exec_id}: {exc}")
                return False
        finally:
            self._exec_lock.release()

    def iniciar_em_background(self, intervalo_verificacao_s: float = 30.0) -> threading.Thread:
        """Inicia thread daemon para checar o agendamento periodicamente."""
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.is_set():
                try:
                    regras = self._carregar_regras()
                    if regras.agendador.ativo:
                        self.executar_se_devido()
                except Exception as exc:  # noqa: BLE001
                    self._log(f"Erro no loop do agendador: {exc}")
                self._stop_event.wait(max(0.5, intervalo_verificacao_s))

        self._thread = threading.Thread(target=_loop, daemon=True)
        self._thread.start()
        return self._thread

    def parar(self) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
