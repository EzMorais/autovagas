"""Testes do agendador interno, histórico no SQLite e configurações de automação."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from autovagas.config import Regras, carregar_regras, salvar_regras
from autovagas.db import RepositorioVagas
from autovagas.pipeline import ResumoPipeline


def test_config_agendador_fontes_e_notificacoes_persistem(tmp_path: Path) -> None:
    regras_yaml = tmp_path / "regras.yaml"
    regras_yaml.write_text(
        """
cidades_aceitas:
  - Cidade Exemplo/UF
agendador:
  ativo: true
  intervalo_horas: 6
  janela_inicio: "08:00"
  janela_fim: "20:00"
  max_execucoes_dia: 3
fontes:
  gupy:
    - https://empresaalfa.gupy.io
  greenhouse:
    - empresa-alfa
  lever:
    - empresa-beta
  intervalo_requisicoes_s: 1.0
  respeitar_robots: true
notificacoes:
  telegram_chat_ids:
    - 123456789
  notificar_vaga_pronta: true
  notificar_pendencia: true
  notificar_erro_llm: true
""",
        encoding="utf-8",
    )
    regras = carregar_regras(regras_yaml)
    assert regras.agendador.ativo is True
    assert regras.agendador.intervalo_horas == 6
    assert regras.agendador.janela_inicio == "08:00"
    assert regras.agendador.max_execucoes_dia == 3
    assert regras.fontes.greenhouse == ["empresa-alfa"]
    assert regras.fontes.lever == ["empresa-beta"]
    assert regras.notificacoes.telegram_chat_ids == [123456789]

    copia = tmp_path / "regras_copia.yaml"
    salvar_regras(regras, copia)
    recarregada = carregar_regras(copia)
    assert recarregada.agendador.intervalo_horas == 6
    assert recarregada.notificacoes.telegram_chat_ids == [123456789]


def test_sqlite_historico_execucoes_e_estado_agendador(tmp_path: Path) -> None:
    repo = RepositorioVagas(tmp_path / "db.sqlite")

    estado = repo.obter_estado_agendador()
    assert estado["pausado"] is False

    repo.atualizar_estado_agendador(pausado=True, ultimo_status="PAUSADO")
    assert repo.obter_estado_agendador()["pausado"] is True

    exec_id = repo.registrar_execucao_inicio(origem="agendador")
    resumo = ResumoPipeline(buscadas=10, novas_salvas=3, prontas=2, puladas=1, pendentes=0)
    repo.registrar_execucao_fim(exec_id, resumo=resumo)

    historico = repo.listar_execucoes(limite=10)
    assert len(historico) == 1
    assert historico[0]["origem"] == "agendador"
    assert historico[0]["status"] == "CONCLUIDA"
    assert historico[0]["prontas"] == 2
    assert repo.contar_execucoes_agendador_hoje(datetime.now().date()) == 1


def test_agendador_janela_intervalo_pausa_e_limite_diario(tmp_path: Path) -> None:
    from autovagas.agendador import AgendadorPipeline
    from autovagas.config import Perfil, salvar_llm_config, salvar_perfil, LLMConfig
    from autovagas.vagas import Vaga

    perfil = Perfil(
        nome="Maria Exemplo",
        cidade="Cidade Exemplo/UF",
        objetivo_padrao="Analista de Operações",
        resumo_padrao="Profissional com experiência em operações administrativas e acompanhamento de indicadores.",
    )
    regras = Regras(
        cidades_aceitas=["Cidade Exemplo/UF"],
        areas={"operacoes": ["operacoes"]},
    )
    regras.agendador.ativo = True
    regras.agendador.intervalo_horas = 6.0
    regras.agendador.janela_inicio = "08:00"
    regras.agendador.janela_fim = "20:00"
    regras.agendador.max_execucoes_dia = 2

    salvar_perfil(perfil, tmp_path / "perfil.yaml")
    salvar_regras(regras, tmp_path / "regras.yaml")
    salvar_llm_config(LLMConfig(), tmp_path / "llm.yaml")

    repo = RepositorioVagas(tmp_path / "dados" / "autovagas.db")
    repo.adicionar(
        Vaga(
            empresa="Empresa Alfa",
            titulo="Analista de Operações",
            cidade="Cidade Exemplo/UF",
            modalidade="hibrido",
            descricao="Atuação em operações.",
        )
    )

    ag = AgendadorPipeline(pasta_base=tmp_path, llm_override="falso", gerar_pdf=False)

    # 1. Fora da janela (07:30) -> não roda
    assert ag.executar_se_devido(agora=datetime(2026, 12, 7, 7, 30)) is False

    # 2. Dentro da janela (09:00) -> roda 1a vez
    assert ag.executar_se_devido(agora=datetime(2026, 12, 7, 9, 0)) is True
    assert len(repo.listar_execucoes()) == 1
    assert repo.listar(status="PRONTA")[0].empresa == "Empresa Alfa"

    # 3. Antes do intervalo de 6h (11:00) -> não roda
    assert ag.executar_se_devido(agora=datetime(2026, 12, 7, 11, 0)) is False

    # 4. Pausado (16:00) -> não roda; após retomar -> roda 2a vez
    ag.pausar()
    assert ag.executar_se_devido(agora=datetime(2026, 12, 7, 16, 0)) is False
    ag.retomar()
    assert ag.executar_se_devido(agora=datetime(2026, 12, 7, 16, 0)) is True
    assert len(repo.listar_execucoes()) == 2

    # 5. Limite diário (2) atingido mesmo após 6h -> não roda
    assert ag.executar_se_devido(agora=datetime(2026, 12, 7, 19, 50)) is False


def test_cli_agendar_uma_vez(tmp_path: Path, monkeypatch) -> None:
    from typer.testing import CliRunner
    from autovagas.cli import app
    from autovagas.config import LLMConfig, Perfil, salvar_llm_config, salvar_perfil

    monkeypatch.chdir(tmp_path)
    salvar_perfil(
        Perfil(
            nome="Maria Exemplo",
            cidade="Cidade Exemplo/UF",
            resumo_padrao="Profissional com experiência em operações administrativas e acompanhamento de indicadores.",
        ),
        tmp_path / "perfil.yaml",
    )
    regras = Regras(cidades_aceitas=["Cidade Exemplo/UF"])
    regras.agendador.ativo = True
    regras.agendador.janela_inicio = "00:00"
    regras.agendador.janela_fim = "23:59"
    salvar_regras(regras, tmp_path / "regras.yaml")
    salvar_llm_config(LLMConfig(), tmp_path / "llm.yaml")

    runner = CliRunner()
    res = runner.invoke(app, ["agendar", "--uma-vez", "--llm", "falso", "--sem-pdf"])
    assert res.exit_code == 0
    assert "Agendador" in res.stdout
    assert len(RepositorioVagas(tmp_path / "dados" / "autovagas.db").listar_execucoes()) == 1
