"""Testes do bot do Telegram e notificações com API do Telegram mockada."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from autovagas.cli import app as cli_app
from autovagas.config import LLMConfig, Perfil, Regras, salvar_llm_config, salvar_perfil, salvar_regras
from autovagas.db import RepositorioVagas
from autovagas.notificacoes import EventoNotificacao
from autovagas.vagas import Vaga


def _setup_projeto(tmp_path: Path, chat_ids: list[int]) -> RepositorioVagas:
    perfil = Perfil(
        nome="Maria Exemplo",
        cidade="Cidade Exemplo/UF",
        objetivo_padrao="Analista de Operações",
        resumo_padrao="Profissional com experiência em operações administrativas e acompanhamento de indicadores.",
    )
    regras = Regras(
        cidades_aceitas=["Cidade Exemplo/UF"],
        areas={"operacoes": ["operacoes", "processos"]},
    )
    regras.notificacoes.telegram_chat_ids = chat_ids
    salvar_perfil(perfil, tmp_path / "perfil.yaml")
    salvar_regras(regras, tmp_path / "regras.yaml")
    salvar_llm_config(LLMConfig(), tmp_path / "llm.yaml")

    repo = RepositorioVagas(tmp_path / "dados" / "autovagas.db")
    cv_html = tmp_path / "saida" / "cv1.html"
    cv_html.parent.mkdir(parents=True, exist_ok=True)
    cv_html.write_text("<html><body>Currículo Maria Exemplo</body></html>", encoding="utf-8")

    repo.adicionar(
        Vaga(
            empresa="Empresa Alfa",
            titulo="Analista de Operações",
            cidade="Cidade Exemplo/UF",
            modalidade="hibrido",
            status="PENDENTE",
            observacao="Exige CAPTCHA",
            curriculo_html=str(cv_html),
            descricao="Atuação em operações.",
        )
    )
    repo.adicionar(
        Vaga(
            empresa="Beta Logística",
            titulo="Assistente de Processos",
            cidade="Cidade Exemplo/UF",
            modalidade="presencial",
            status="NOVA",
            descricao="Organização de processos operacionais.",
        )
    )
    return repo


def test_telegram_whitelist_bloqueia_chat_nao_autorizado_e_registra(tmp_path: Path) -> None:
    from autovagas.telegram_bot import BotTelegram

    _setup_projeto(tmp_path, chat_ids=[11111])
    chamadas: list[tuple[str, dict]] = []
    logs: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        acao = request.url.path.rsplit("/", 1)[-1]
        payload = json.loads(request.content.decode("utf-8")) if request.content else {}
        chamadas.append((acao, payload))
        return httpx.Response(200, json={"ok": True, "result": []})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    bot = BotTelegram(token="tok-teste", pasta_base=tmp_path, client=client, log_fn=logs.append)

    bot.processar_update(
        {
            "update_id": 1,
            "message": {"chat": {"id": 99999}, "text": "/status"},
        }
    )
    assert not any(acao == "sendMessage" for acao, _ in chamadas)
    assert any("99999" in ln for ln in logs)


def test_telegram_comandos_status_pendencias_vaga_acoes_rodar_pausar_adicionar(tmp_path: Path) -> None:
    from autovagas.telegram_bot import BotTelegram

    repo = _setup_projeto(tmp_path, chat_ids=[11111])
    chamadas: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        acao = request.url.path.rsplit("/", 1)[-1]
        corpo = request.content.decode("utf-8", errors="ignore")
        chamadas.append((acao, corpo))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    bot = BotTelegram(token="tok-teste", pasta_base=tmp_path, client=client, llm_override="falso")

    def enviar(texto: str, uid: int) -> None:
        bot.processar_update({"update_id": uid, "message": {"chat": {"id": 11111}, "text": texto}})

    # /status
    enviar("/status", 1)
    assert any(a == "sendMessage" and "PENDENTE" in c for a, c in chamadas)

    # /pendencias com botões inline
    chamadas.clear()
    enviar("/pendencias", 2)
    assert any(a == "sendMessage" and "inline_keyboard" in c for a, c in chamadas)

    # /vaga 1 envia detalhe + documento HTML
    chamadas.clear()
    enviar("/vaga 1", 3)
    assert any(a == "sendMessage" and "Empresa Alfa" in c for a, c in chamadas)
    assert any(a == "sendDocument" for a, _ in chamadas)

    # /aprovar 1, /enviada 1, /pular 2 motivo
    enviar("/aprovar 1", 4)
    assert repo.obter(1).status == "PRONTA"
    enviar("/enviada 1", 5)
    assert repo.obter(1).status == "ENVIADA"
    enviar("/pular 2 Fora do perfil", 6)
    v2 = repo.obter(2)
    assert v2.status == "PULADA"
    assert "Fora do perfil" in v2.observacao

    # Callback de botão inline
    chamadas.clear()
    bot.processar_update(
        {
            "update_id": 7,
            "callback_query": {
                "id": "cb1",
                "message": {"chat": {"id": 11111}},
                "data": "aprovar:2",
            },
        }
    )
    assert repo.obter(2).status == "PRONTA"
    assert any(a == "answerCallbackQuery" for a, _ in chamadas)

    # /pausar e /retomar
    enviar("/pausar", 8)
    assert repo.obter_estado_agendador()["pausado"] is True
    enviar("/retomar", 9)
    assert repo.obter_estado_agendador()["pausado"] is False

    # /adicionar <url> em 2 mensagens
    enviar("/adicionar https://portal.exemplo.com/vagas/555", 10)
    enviar("Empresa: Empresa Nova\nVaga: Analista de Operações\nCidade: Cidade Exemplo/UF\nModalidade: remoto\nProcessos.", 11)
    vagas = repo.listar()
    assert any("Empresa Nova" in v.empresa for v in vagas)

    # /rodar dispara pipeline
    chamadas.clear()
    enviar("/rodar", 12)
    assert any(a == "sendMessage" and "Pipeline concluída" in c for a, c in chamadas)


def test_telegram_notificador_e_cli_uma_vez(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from autovagas.telegram_bot import BotTelegram, NotificadorTelegram

    _setup_projeto(tmp_path, chat_ids=[11111])
    enviadas: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        acao = request.url.path.rsplit("/", 1)[-1]
        if acao == "getUpdates":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "result": [
                        {"update_id": 50, "message": {"chat": {"id": 11111}, "text": "/status"}}
                    ],
                },
            )
        if acao == "sendMessage":
            enviadas.append(request.content.decode("utf-8"))
        return httpx.Response(200, json={"ok": True, "result": {}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    notif = NotificadorTelegram(token="tok-teste", chat_ids=[11111], client=client)
    notif.notificar(EventoNotificacao(tipo="vaga_pronta", titulo="Vaga pronta", mensagem="Empresa Alfa", vaga_id=1))
    notif.notificar(EventoNotificacao(tipo="pendencia", titulo="Pendência", mensagem="CAPTCHA", vaga_id=1))
    notif.notificar(EventoNotificacao(tipo="erro_llm", titulo="Erro LLM", mensagem="Timeout"))
    assert len(enviadas) == 3

    bot = BotTelegram(token="tok-teste", pasta_base=tmp_path, client=client)
    processados = bot.executar_ciclo_polling()
    assert processados == 1
    assert len(enviadas) == 4

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AUTOVAGAS_TELEGRAM_TOKEN", "tok-cli")
    monkeypatch.setattr(httpx, "Client", lambda **kw: client)
    runner = CliRunner()
    res = runner.invoke(cli_app, ["telegram", "--uma-vez", "--pasta", str(tmp_path)])
    assert res.exit_code == 0
