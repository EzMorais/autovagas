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
