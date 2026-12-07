"""Bot do Telegram via long polling httpx para controle e notificações pelo celular."""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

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
from autovagas.notificacoes import EventoNotificacao, Notificador
from autovagas.pipeline import rodar_pipeline
from autovagas.vagas import STATUS_VALIDOS, extrair_vaga_texto

logger = logging.getLogger("autovagas.telegram")


class TelegramClient:
    """Cliente fino sobre a Bot API do Telegram usando httpx."""

    def __init__(
        self,
        token: str,
        *,
        base_url: str = "https://api.telegram.org",
        timeout: float = 35.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.token = token.strip()
        self.api_base = f"{base_url.rstrip('/')}/bot{self.token}"
        self._client_externo = client
        self._client = client or httpx.Client(timeout=timeout)

    def close(self) -> None:
        if self._client_externo is None:
            self._client.close()

    def get_updates(self, offset: int | None = None, timeout: int = 25) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {"timeout": timeout}
        if offset is not None:
            payload["offset"] = offset
        resp = self._client.post(f"{self.api_base}/getUpdates", json=payload)
        resp.raise_for_status()
        dados = resp.json()
        if not dados.get("ok"):
            return []
        return list(dados.get("result") or [])

    def send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text[:4096]}
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        resp = self._client.post(f"{self.api_base}/sendMessage", json=payload)
        resp.raise_for_status()
        return resp.json()

    def send_document(self, chat_id: int, arquivo: Path, caption: str = "") -> dict[str, Any]:
        with arquivo.open("rb") as fh:
            files = {"document": (arquivo.name, fh)}
            data = {"chat_id": str(chat_id)}
            if caption:
                data["caption"] = caption[:1024]
            resp = self._client.post(f"{self.api_base}/sendDocument", data=data, files=files)
        resp.raise_for_status()
        return resp.json()

    def answer_callback_query(self, callback_id: str, text: str = "") -> dict[str, Any]:
        payload: dict[str, Any] = {"callback_query_id": callback_id}
        if text:
            payload["text"] = text[:200]
        resp = self._client.post(f"{self.api_base}/answerCallbackQuery", json=payload)
        resp.raise_for_status()
        return resp.json()


class NotificadorTelegram(Notificador):
    """Envia notificações da pipeline para os chat_ids permitidos no Telegram."""

    def __init__(
        self,
        token: str,
        chat_ids: list[int],
        *,
        client: httpx.Client | None = None,
    ) -> None:
        self.chat_ids = list(chat_ids)
        self.tg = TelegramClient(token, client=client)

    def notificar(self, evento: EventoNotificacao) -> None:
        if not self.chat_ids:
            return
        prefixos = {
            "vaga_pronta": "[PRONTA]",
            "pendencia": "[PENDÊNCIA]",
            "erro_llm": "[ERRO LLM]",
        }
        cab = prefixos.get(evento.tipo, "[AVISO]")
        texto = f"{cab} {evento.titulo}\n{evento.mensagem}"
        for cid in self.chat_ids:
            self.tg.send_message(cid, texto)


class BotTelegram:
    """Processador de comandos do Telegram com whitelist obrigatória de chat_id."""

    def __init__(
        self,
        token: str,
        pasta_base: Path = Path("."),
        *,
        client: httpx.Client | None = None,
        llm_override: str | None = None,
        log_fn: Callable[[str], None] | None = None,
    ) -> None:
        self.pasta_base = pasta_base.resolve()
        self.tg = TelegramClient(token, client=client)
        self.llm_override = llm_override
        self.log_fn = log_fn
        self._offset: int | None = None
        self._aguardando_texto_url: dict[int, str] = {}
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def _log(self, msg: str) -> None:
        logger.info(msg)
        if self.log_fn is not None:
            self.log_fn(msg)

    def _carregar_regras(self) -> Regras:
        caminho = self.pasta_base / "regras.yaml"
        return carregar_regras(caminho) if caminho.exists() else Regras()

    def _repo(self) -> RepositorioVagas:
        return RepositorioVagas(self.pasta_base / "dados" / "autovagas.db")

    def _chat_permitido(self, chat_id: int) -> bool:
        permitidos = set(self._carregar_regras().notificacoes.telegram_chat_ids)
        if not permitidos or chat_id not in permitidos:
            self._log(f"Telegram: mensagem ignorada de chat não autorizado (chat_id={chat_id}).")
            return False
        return True

    def _resolver_llm(self, papel: str):
        if self.llm_override == "falso":
            return FakeLLM()
        llm_path = self.pasta_base / "llm.yaml"
        cfg = carregar_llm_config(llm_path) if llm_path.exists() else LLMConfig()
        if cfg.provedores or self.llm_override:
            return criar_llm_para_papel(cfg, papel, override=self.llm_override)
        return FakeLLM()

    def _resolver_arquivo(self, caminho_str: str) -> Path | None:
        if not caminho_str:
            return None
        p = Path(caminho_str)
        if p.is_absolute() and p.exists():
            return p
        rel = self.pasta_base / p
        return rel if rel.exists() else None

    def processar_update(self, update: dict[str, Any]) -> None:
        if "callback_query" in update:
            self._processar_callback(update["callback_query"])
            return

        msg = update.get("message") or update.get("edited_message")
        if not isinstance(msg, dict):
            return
        chat = msg.get("chat") or {}
        chat_id = chat.get("id")
        if not isinstance(chat_id, int):
            return
        if not self._chat_permitido(chat_id):
            return

        texto = (msg.get("text") or "").strip()
        if not texto:
            return

        # Fluxo em 2 etapas para /adicionar <url>
        if chat_id in self._aguardando_texto_url and not texto.startswith("/"):
            url = self._aguardando_texto_url.pop(chat_id)
            self._executar_adicionar(chat_id, url, texto)
            return

        self._despachar_comando(chat_id, texto)

    def _processar_callback(self, cb: dict[str, Any]) -> None:
        msg = cb.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        cb_id = str(cb.get("id") or "")
        if not isinstance(chat_id, int) or not self._chat_permitido(chat_id):
            return
        data = str(cb.get("data") or "")
        if ":" not in data:
            return
        acao, id_str = data.split(":", 1)
        try:
            vaga_id = int(id_str)
        except ValueError:
            return

        repo = self._repo()
        if acao == "aprovar":
            atual = repo.atualizar_status(vaga_id, "PRONTA", observacao="Aprovada via Telegram.")
            resposta = f"Vaga #{atual.id} marcada como PRONTA."
        elif acao == "enviada":
            atual = repo.atualizar_status(vaga_id, "ENVIADA", observacao="Marcada como enviada via Telegram.")
            resposta = f"Vaga #{atual.id} marcada como ENVIADA."
        elif acao == "pular":
            atual = repo.atualizar_status(vaga_id, "PULADA", observacao="Pulada via Telegram.")
            resposta = f"Vaga #{atual.id} marcada como PULADA."
        elif acao == "vaga":
            self.tg.answer_callback_query(cb_id, f"Abrindo vaga #{vaga_id}")
            self._cmd_vaga(chat_id, vaga_id)
            return
        else:
            resposta = "Ação desconhecida."

        if cb_id:
            self.tg.answer_callback_query(cb_id, resposta)
        self.tg.send_message(chat_id, resposta)

    def _despachar_comando(self, chat_id: int, texto: str) -> None:
        linhas = texto.splitlines()
        primeira = linhas[0].strip()
        partes = primeira.split(maxsplit=2)
        cmd = partes[0].split("@")[0].lower()

        if cmd in {"/start", "/ajuda", "/help"}:
            self.tg.send_message(
                chat_id,
                "Comandos AutoVagas:\n"
                "/status - contagem por status\n"
                "/pendencias - listar pendências com botões\n"
                "/vaga <id> - detalhes e currículo\n"
                "/aprovar <id> - marcar PRONTA\n"
                "/enviada <id> - marcar ENVIADA\n"
                "/pular <id> <motivo> - marcar PULADA\n"
                "/rodar - executar pipeline agora\n"
                "/pausar | /retomar - agendador\n"
                "/adicionar <url> - cadastrar vaga por texto",
            )
        elif cmd == "/status":
            cont = self._repo().contar_por_status()
            linhas_resp = [f"Resumo ({cont['TOTAL']} vagas):"]
            for st in STATUS_VALIDOS:
                linhas_resp.append(f"- {st}: {cont.get(st, 0)}")
            self.tg.send_message(chat_id, "\n".join(linhas_resp))
        elif cmd == "/pendencias":
            self._cmd_pendencias(chat_id)
        elif cmd == "/vaga":
            vaga_id = self._parse_id(partes, 1)
            if vaga_id is None:
                self.tg.send_message(chat_id, "Uso: /vaga <id>")
                return
            self._cmd_vaga(chat_id, vaga_id)
        elif cmd == "/aprovar":
            vaga_id = self._parse_id(partes, 1)
            if vaga_id is None:
                self.tg.send_message(chat_id, "Uso: /aprovar <id>")
                return
            atual = self._atualizar_seguro(chat_id, vaga_id, "PRONTA", "Aprovada via Telegram.")
            if atual:
                self.tg.send_message(chat_id, f"Vaga #{atual.id} ({atual.empresa}) marcada como PRONTA.")
        elif cmd == "/enviada":
            vaga_id = self._parse_id(partes, 1)
            if vaga_id is None:
                self.tg.send_message(chat_id, "Uso: /enviada <id>")
                return
            atual = self._atualizar_seguro(chat_id, vaga_id, "ENVIADA", "Marcada como enviada via Telegram.")
            if atual:
                self.tg.send_message(chat_id, f"Vaga #{atual.id} ({atual.empresa}) marcada como ENVIADA.")
        elif cmd == "/pular":
            vaga_id = self._parse_id(partes, 1)
            if vaga_id is None:
                self.tg.send_message(chat_id, "Uso: /pular <id> <motivo>")
                return
            motivo = partes[2].strip() if len(partes) > 2 else "Pulada via Telegram."
            atual = self._atualizar_seguro(chat_id, vaga_id, "PULADA", motivo)
            if atual:
                self.tg.send_message(chat_id, f"Vaga #{atual.id} marcada como PULADA ({motivo}).")
        elif cmd == "/pausar":
            self._repo().atualizar_estado_agendador(pausado=True, ultimo_status="PAUSADO")
            self.tg.send_message(chat_id, "Agendador pausado.")
        elif cmd == "/retomar":
            self._repo().atualizar_estado_agendador(pausado=False, ultimo_status="ATIVO")
            self.tg.send_message(chat_id, "Agendador retomado.")
        elif cmd == "/rodar":
            self._cmd_rodar(chat_id)
        elif cmd == "/adicionar":
            url = partes[1].strip() if len(partes) > 1 else ""
            if len(linhas) > 1:
                resto_texto = "\n".join(linhas[1:]).strip()
                self._executar_adicionar(chat_id, url, resto_texto)
            else:
                self._aguardando_texto_url[chat_id] = url
                self.tg.send_message(chat_id, "Envie agora o texto completo do anúncio da vaga.")
        else:
            self.tg.send_message(chat_id, "Comando não reconhecido. Envie /ajuda para ver os comandos.")

    @staticmethod
    def _parse_id(partes: list[str], idx: int) -> int | None:
        if len(partes) <= idx:
            return None
        try:
            return int(partes[idx].lstrip("#"))
        except ValueError:
            return None

    def _atualizar_seguro(self, chat_id: int, vaga_id: int, status: str, obs: str):
        try:
            return self._repo().atualizar_status(vaga_id, status, observacao=obs)
        except KeyError:
            self.tg.send_message(chat_id, f"Vaga #{vaga_id} não encontrada.")
            return None

    def _cmd_pendencias(self, chat_id: int) -> None:
        repo = self._repo()
        pendentes = [
            *repo.listar(status="PENDENTE_REVISAO"),
            *repo.listar(status="PENDENTE"),
            *repo.listar(status="PRONTA"),
        ]
        if not pendentes:
            self.tg.send_message(chat_id, "Nenhuma pendência no momento.")
            return
        for vaga in pendentes[:8]:
            assert vaga.id is not None
            texto = (
                f"#{vaga.id} [{vaga.status}] {vaga.empresa} – {vaga.titulo}\n"
                f"{vaga.cidade or '-'} ({vaga.modalidade or '-'})\n"
                f"{vaga.observacao or ''}"
            ).strip()
            teclado = {
                "inline_keyboard": [
                    [
                        {"text": "Ver/Currículo", "callback_data": f"vaga:{vaga.id}"},
                        {"text": "Aprovar", "callback_data": f"aprovar:{vaga.id}"},
                    ],
                    [
                        {"text": "Enviada", "callback_data": f"enviada:{vaga.id}"},
                        {"text": "Pular", "callback_data": f"pular:{vaga.id}"},
                    ],
                ]
            }
            self.tg.send_message(chat_id, texto, reply_markup=teclado)

    def _cmd_vaga(self, chat_id: int, vaga_id: int) -> None:
        vaga = self._repo().obter(vaga_id)
        if vaga is None:
            self.tg.send_message(chat_id, f"Vaga #{vaga_id} não encontrada.")
            return
        detalhe = (
            f"Vaga #{vaga.id} [{vaga.status}]\n"
            f"Empresa: {vaga.empresa}\n"
            f"Título: {vaga.titulo}\n"
            f"Local: {vaga.cidade or '-'} ({vaga.modalidade or '-'})\n"
            f"Link: {vaga.link or '-'}\n"
            f"Obs: {vaga.observacao or '-'}\n\n"
            f"{vaga.descricao[:1500]}"
        )
        self.tg.send_message(chat_id, detalhe)

        pdf = self._resolver_arquivo(vaga.curriculo_pdf)
        html = self._resolver_arquivo(vaga.curriculo_html)
        alvo = pdf or html
        if alvo is not None:
            self.tg.send_document(chat_id, alvo, caption=f"Currículo vaga #{vaga.id}")

    def _cmd_rodar(self, chat_id: int) -> None:
        perfil_path = self.pasta_base / "perfil.yaml"
        if not perfil_path.exists():
            self.tg.send_message(chat_id, "Configure perfil.yaml antes de rodar a pipeline.")
            return
        regras = self._carregar_regras()
        perfil = carregar_perfil(perfil_path)
        repo = self._repo()
        exec_id = repo.registrar_execucao_inicio(origem="telegram")
        try:
            resumo = rodar_pipeline(
                perfil=perfil,
                regras=regras,
                repo=repo,
                redator=self._resolver_llm("redator"),
                auditor=self._resolver_llm("auditor"),
                fontes=construir_fontes(regras),
                pasta_saida=self.pasta_base / "saida",
                gerar_pdf=False,
            )
            repo.registrar_execucao_fim(exec_id, resumo=resumo)
            self.tg.send_message(
                chat_id,
                f"Pipeline concluída: buscadas={resumo.buscadas}, novas={resumo.novas_salvas}, "
                f"prontas={resumo.prontas}, puladas={resumo.puladas}, "
                f"pendentes={resumo.pendentes}, revisao={resumo.pendentes_revisao}.",
            )
        except Exception as exc:  # noqa: BLE001
            repo.registrar_execucao_fim(exec_id, erro=str(exc))
            self.tg.send_message(chat_id, f"Erro ao rodar pipeline: {exc}")

    def _executar_adicionar(self, chat_id: int, url: str, texto: str) -> None:
        try:
            vaga = extrair_vaga_texto(
                texto=texto,
                llm=self._resolver_llm("extrator"),
                url=url,
                fonte="telegram",
            )
            salva = self._repo().adicionar(vaga)
            self.tg.send_message(
                chat_id,
                f"Vaga #{salva.id} salva: {salva.empresa} – {salva.titulo} ({salva.cidade}).",
            )
        except Exception as exc:  # noqa: BLE001
            self.tg.send_message(chat_id, f"Erro ao extrair vaga: {exc}")

    def executar_ciclo_polling(self, timeout: int = 25) -> int:
        """Executa uma chamada getUpdates e processa todas as mensagens recebidas."""
        updates = self.tg.get_updates(offset=self._offset, timeout=timeout)
        for upd in updates:
            uid = upd.get("update_id")
            if isinstance(uid, int):
                self._offset = uid + 1
            self.processar_update(upd)
        return len(updates)

    def iniciar_em_background(self) -> threading.Thread:
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.is_set():
                try:
                    self.executar_ciclo_polling(timeout=20)
                except Exception as exc:  # noqa: BLE001
                    self._log(f"Telegram polling erro: {exc}")
                    self._stop_event.wait(3.0)

        self._thread = threading.Thread(target=_loop, daemon=True)
        self._thread.start()
        return self._thread

    def parar(self) -> None:
        self._stop_event.set()
        self.tg.close()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)


def criar_telegram_se_configurado(
    pasta_base: Path,
    *,
    log_fn: Callable[[str], None] | None = None,
) -> tuple[BotTelegram | None, NotificadorTelegram | None]:
    """Cria bot e notificador do Telegram se token env e chat_ids estiverem configurados."""
    regras_path = pasta_base / "regras.yaml"
    if not regras_path.exists():
        return None, None
    regras = carregar_regras(regras_path)
    chat_ids = list(regras.notificacoes.telegram_chat_ids)
    env_nome = regras.notificacoes.telegram_env or "AUTOVAGAS_TELEGRAM_TOKEN"
    token = os.environ.get(env_nome, "").strip()
    if not token or not chat_ids:
        return None, None
    bot = BotTelegram(token=token, pasta_base=pasta_base, log_fn=log_fn)
    notif = NotificadorTelegram(token=token, chat_ids=chat_ids)
    return bot, notif
