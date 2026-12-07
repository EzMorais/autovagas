"""Testes de integração da pipeline, hub estático, CSV e CLI com LLM falso."""

from pathlib import Path

from typer.testing import CliRunner

from autovagas.cli import app
from autovagas.config import carregar_perfil, carregar_regras
from autovagas.db import RepositorioVagas
from autovagas.hub import gerar_hub
from autovagas.llm.base import FakeLLM
from autovagas.pipeline import EnviadorManual, rodar_pipeline
from autovagas.vagas import Vaga

EXEMPLOS = Path(__file__).resolve().parent.parent / "exemplos"


def test_pipeline_completa_com_llm_falso_e_hub(tmp_path: Path) -> None:
    perfil = carregar_perfil(EXEMPLOS / "perfil.example.yaml")
    regras = carregar_regras(EXEMPLOS / "regras.example.yaml")
    repo = RepositorioVagas(tmp_path / "dados" / "autovagas.db")

    repo.adicionar(
        Vaga(
            empresa="Empresa Alfa",
            titulo="Analista de Operações",
            cidade="Cidade Exemplo/UF",
            modalidade="hibrido",
            link="https://exemplo.com/vagas/1",
            descricao="Atuação com processos e acompanhamento de indicadores.",
        )
    )
    repo.adicionar(
        Vaga(
            empresa="Empresa Bloqueada S.A.",
            titulo="Analista de Operações",
            cidade="Cidade Exemplo/UF",
            modalidade="presencial",
        )
    )
    repo.adicionar(
        Vaga(
            empresa="Empresa Beta",
            titulo="Analista de Processos",
            cidade="Cidade Exemplo/UF",
            modalidade="remoto",
            descricao="Necessário resolver CAPTCHA e realizar teste de personalidade.",
        )
    )

    llm = FakeLLM()
    resumo = rodar_pipeline(
        perfil=perfil,
        regras=regras,
        repo=repo,
        redator=llm,
        auditor=llm,
        pasta_saida=tmp_path / "saida",
        gerar_pdf=False,
    )
    assert resumo.prontas == 1
    assert resumo.puladas == 1
    assert resumo.pendentes == 1

    hub_path = gerar_hub(repo, tmp_path / "saida" / "hub.html")
    html_hub = hub_path.read_text(encoding="utf-8")
    assert "Empresa Alfa" in html_hub
    assert "Pronta" in html_hub
    assert "Pulada" in html_hub
    assert "Pendente" in html_hub

    # Export/Import CSV
    csv_path = tmp_path / "export.csv"
    repo.exportar_csv(csv_path)
    repo2 = RepositorioVagas(tmp_path / "dados" / "autovagas2.db")
    assert repo2.importar_csv(csv_path) == 3

    # EnviadorManual sem abrir navegador
    vaga_pronta = repo.listar(status="PRONTA")[0]
    enviador = EnviadorManual(abrir_navegador=False, copiar_caminho=False)
    res_env = enviador.enviar(vaga_pronta, caminho_html=Path(vaga_pronta.curriculo_html))
    assert res_env.sucesso is True


def test_cli_fluxo_completo_em_pasta_temporaria(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()

    r_init = runner.invoke(app, ["init"])
    assert r_init.exit_code == 0
    assert (tmp_path / "perfil.yaml").exists()
    assert (tmp_path / "regras.yaml").exists()
    assert (tmp_path / "llm.yaml").exists()

    vaga_txt = tmp_path / "vaga.txt"
    vaga_txt.write_text((EXEMPLOS / "vaga-exemplo.txt").read_text(encoding="utf-8"), encoding="utf-8")

    r_add = runner.invoke(
        app,
        ["vaga", "add", "--url", "https://exemplo.com/vaga/10", "--texto", str(vaga_txt), "--llm", "falso"],
    )
    assert r_add.exit_code == 0
    assert "Vaga #1 salva" in r_add.stdout

    r_rodar = runner.invoke(app, ["rodar", "--llm", "falso", "--sem-pdf"])
    assert r_rodar.exit_code == 0
    assert "prontas=1" in r_rodar.stdout

    r_status = runner.invoke(app, ["status", "1", "ENVIADA", "--obs", "Enviada pelo portal"])
    assert r_status.exit_code == 0
    assert "ENVIADA" in r_status.stdout

    r_hub = runner.invoke(app, ["hub", "--no-open"])
    assert r_hub.exit_code == 0
    assert (tmp_path / "saida" / "hub.html").exists()

    # vaga list, export-csv, import-csv, enviar, demo --force
    r_list = runner.invoke(app, ["vaga", "list"])
    assert r_list.exit_code == 0
    assert "Empresa" in r_list.stdout

    csv_out = tmp_path / "out.csv"
    r_exp = runner.invoke(app, ["vaga", "export-csv", str(csv_out)])
    assert r_exp.exit_code == 0
    assert csv_out.exists()

    r_imp = runner.invoke(app, ["vaga", "import-csv", str(csv_out)])
    assert r_imp.exit_code == 0
    assert "0 vaga(s) importada(s)" in r_imp.stdout

    r_env = runner.invoke(app, ["enviar", "1", "--no-open"])
    assert r_env.exit_code == 0

    r_env_err = runner.invoke(app, ["enviar", "999", "--no-open"])
    assert r_env_err.exit_code == 1

    r_add_err = runner.invoke(app, ["vaga", "add", "--texto", str(tmp_path / "nao_existe.txt"), "--llm", "falso"])
    assert r_add_err.exit_code == 1

    demo_dir = tmp_path / "demo_cli"
    assert runner.invoke(app, ["demo", "--pasta", str(demo_dir)]).exit_code == 0
    assert runner.invoke(app, ["demo", "--pasta", str(demo_dir)]).exit_code == 1
    assert runner.invoke(app, ["demo", "--pasta", str(demo_dir), "--force"]).exit_code == 0


def test_pipeline_com_fonte_limite_diario_reprovacao_e_pdf_mock(tmp_path: Path, monkeypatch) -> None:
    import subprocess
    from autovagas import curriculo as cur_mod
    from autovagas.fontes.base import Fonte
    from autovagas.pipeline import copiar_para_clipboard

    perfil = carregar_perfil(EXEMPLOS / "perfil.example.yaml")
    regras = carregar_regras(EXEMPLOS / "regras.example.yaml")
    regras.limite_envios_dia = 1
    repo = RepositorioVagas(tmp_path / "dados" / "p.db")

    class _FonteMock(Fonte):
        nome = "mock"

        def buscar(self, regras_arg):
            return [
                Vaga(
                    empresa="Empresa Alfa",
                    titulo="Analista de Operações",
                    cidade="Cidade Exemplo/UF",
                    modalidade="hibrido",
                    link="https://exemplo.com/m1",
                    descricao="Atuação com processos e indicadores.",
                ),
                Vaga(
                    empresa="Empresa Alfa 2",
                    titulo="Analista de Processos",
                    cidade="Cidade Exemplo/UF",
                    modalidade="hibrido",
                    link="https://exemplo.com/m2",
                    descricao="Atuação com processos e indicadores.",
                ),
            ]

    monkeypatch.setattr(
        cur_mod,
        "gerar_pdf_playwright",
        lambda html_p, pdf_p: (None, "Playwright indisponível para teste"),
    )
    logs: list[str] = []
    resumo = rodar_pipeline(
        perfil=perfil,
        regras=regras,
        repo=repo,
        redator=FakeLLM(),
        auditor=FakeLLM(),
        fontes=[_FonteMock()],
        pasta_saida=tmp_path / "saida",
        gerar_pdf=True,
        log_fn=logs.append,
    )
    assert resumo.buscadas == 2
    assert resumo.novas_salvas == 2
    assert resumo.prontas == 1
    assert any("Limite diário" in a for a in resumo.avisos)
    assert any("Playwright indisponível" in a for a in resumo.avisos)
    assert len(logs) > 0

    # Bloqueio no EnviadorManual
    vaga_bloqueada = Vaga(empresa="X", titulo="Analista", descricao="Solicita captcha no envio.")
    res_bloq = EnviadorManual(abrir_navegador=False, copiar_caminho=False).enviar(vaga_bloqueada)
    assert res_bloq.sucesso is False
    assert res_bloq.status_sugerido == "PENDENTE"

    # Clipboard mockado
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a[0], 0))
    assert copiar_para_clipboard("abc") is True
    assert copiar_para_clipboard("") is False


def test_pipeline_emite_notificacoes_de_eventos(tmp_path: Path) -> None:
    from autovagas.llm.base import LLM, LLMError
    from autovagas.notificacoes import EventoNotificacao, Notificador

    perfil = carregar_perfil(EXEMPLOS / "perfil.example.yaml")
    regras = carregar_regras(EXEMPLOS / "regras.example.yaml")
    repo = RepositorioVagas(tmp_path / "dados" / "notif.db")

    repo.adicionar(
        Vaga(
            empresa="Empresa Alfa",
            titulo="Analista de Operações",
            cidade="Cidade Exemplo/UF",
            modalidade="hibrido",
            descricao="Processos e indicadores.",
        )
    )
    repo.adicionar(
        Vaga(
            empresa="Empresa Beta",
            titulo="Analista de Processos",
            cidade="Cidade Exemplo/UF",
            modalidade="remoto",
            descricao="Exige resolver captcha e criar senha no portal.",
        )
    )
    repo.adicionar(
        Vaga(
            empresa="Empresa Gama",
            titulo="Analista de Suporte",
            cidade="Cidade Exemplo/UF",
            modalidade="remoto",
            descricao="Atendimento e suporte a clientes.",
        )
    )

    class _Coletor(Notificador):
        def __init__(self) -> None:
            self.eventos: list[EventoNotificacao] = []

        def notificar(self, evento: EventoNotificacao) -> None:
            self.eventos.append(evento)

    class _LLMFalhaNaSegunda(LLM):
        def __init__(self) -> None:
            self.chamadas = 0

        def complete(self, system: str, user: str) -> str:
            if "auditor" in system.lower():
                return '{"aprovado": true, "problemas": [], "texto_corrigido": null}'
            self.chamadas += 1
            if self.chamadas >= 2:
                raise LLMError("Falha simulada de LLM", retryable=False)
            return FakeLLM().complete(system, user)

    coletor = _Coletor()
    resumo = rodar_pipeline(
        perfil=perfil,
        regras=regras,
        repo=repo,
        redator=_LLMFalhaNaSegunda(),
        auditor=FakeLLM(),
        pasta_saida=tmp_path / "saida",
        gerar_pdf=False,
        notificador=coletor,
    )
    tipos = [e.tipo for e in coletor.eventos]
    assert "vaga_pronta" in tipos
    assert "pendencia" in tipos
    assert "erro_llm" in tipos
    assert resumo.prontas == 1
    assert resumo.pendentes == 1
    assert any("Falha simulada de LLM" in a for a in resumo.avisos)
