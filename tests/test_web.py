"""Testes da interface web FastAPI, segurança, onboarding e comando demo."""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from autovagas.cli import app as cli_app
from autovagas.config import carregar_llm_config, carregar_perfil, carregar_regras
from autovagas.demo import criar_demo
from autovagas.filtro import filtrar_vaga
from autovagas.vagas import Vaga
from autovagas.web import AppContext, criar_app


@pytest.fixture(scope="module")
def demo_modelo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    base = tmp_path_factory.mktemp("demo_base") / "demo"
    criar_demo(base)
    return base


def _client_demo(tmp_path: Path, demo_modelo: Path) -> tuple[TestClient, Path]:
    demo_dir = tmp_path / "demo"
    shutil.copytree(demo_modelo, demo_dir)
    app = criar_app(AppContext(pasta_base=demo_dir))
    return TestClient(app), demo_dir


def test_onboarding_primeiro_uso_em_3_passos(tmp_path: Path) -> None:
    app = criar_app(AppContext(pasta_base=tmp_path))
    client = TestClient(app)

    resp = client.get("/", follow_redirects=False)
    assert resp.status_code == 303
    assert "/onboarding" in resp.headers["location"]

    r1 = client.post(
        "/onboarding/passo1",
        data={
            "nome": "Maria Exemplo",
            "cidade": "Cidade Exemplo/UF",
            "email": "maria@exemplo.com",
            "telefone": "(00) 90000-0000",
            "objetivo_padrao": "Analista de Operações",
            "resumo_padrao": "Profissional com experiência em rotinas operacionais e indicadores.",
            "exp_cargo": "Assistente de Operações",
            "exp_empresa": "Empresa Alfa",
            "exp_periodo": "2022 – Atual",
            "form_curso": "Gestão Empresarial",
        },
        follow_redirects=False,
    )
    assert r1.status_code == 303
    assert "passo=2" in r1.headers["location"]

    r2 = client.post(
        "/onboarding/passo2",
        data={
            "cidades_aceitas": "Cidade Exemplo/UF",
            "areas_texto": "operacoes: operacoes, processos, analista",
            "modalidades_aceitas": ["presencial", "hibrido", "remoto"],
            "max_dias_publicacao": "30",
            "empresas_bloqueadas": "Empresa Bloqueada S.A.",
            "tipos_vaga_excluidos": "estagio",
        },
        follow_redirects=False,
    )
    assert r2.status_code == 303
    assert "passo=3" in r2.headers["location"]

    r3 = client.post(
        "/onboarding/passo3",
        data={
            "tipo": "falso",
            "modelo": "deterministico-local",
            "base_url": "",
            "api_key_env": "",
        },
        follow_redirects=True,
    )
    assert r3.status_code == 200
    assert "Painel de Candidaturas" in r3.text
    assert (tmp_path / "perfil.yaml").exists()
    assert (tmp_path / "regras.yaml").exists()
    assert (tmp_path / "llm.yaml").exists()


def test_painel_cards_graficos_e_proximas_acoes(tmp_path: Path, demo_modelo: Path) -> None:
    client, _ = _client_demo(tmp_path, demo_modelo)
    resp = client.get("/")
    assert resp.status_code == 200
    for titulo in (
        "Total",
        "Pronta",
        "Enviada",
        "Entrevista",
        "Pendente",
        "Pendente revisão",
        "Recusada",
        "Pulada",
    ):
        assert titulo in resp.text
    assert "Envios e preparos por dia" in resp.text
    assert "Vagas por área" in resp.text
    assert "Próximas ações" in resp.text
    assert "<svg" in resp.text


def test_crud_vaga_status_curriculo_e_auditoria(tmp_path: Path, demo_modelo: Path) -> None:
    client, demo_dir = _client_demo(tmp_path, demo_modelo)

    # Listagem e filtros
    r_list = client.get("/vagas?status=PRONTA&q=Empresa+Alfa")
    assert r_list.status_code == 200
    assert "Empresa Alfa" in r_list.text

    # Adicionar vaga via FakeLLM
    r_add = client.post(
        "/vagas/adicionar",
        data={
            "url": "https://portal.exemplo.com/vagas/999",
            "fonte": "manual",
            "llm_override": "falso",
            "texto": (
                "Empresa: Empresa Ômega\n"
                "Vaga: Analista de Operações Sênior\n"
                "Cidade: Cidade Exemplo/UF\n"
                "Modalidade: hibrido\n"
                "Atuação com processos e acompanhamento de indicadores."
            ),
        },
        follow_redirects=False,
    )
    assert r_add.status_code == 303
    detalhe_url = r_add.headers["location"].split("?")[0]
    vaga_id = int(detalhe_url.rsplit("/", 1)[-1])

    # Detalhe da vaga
    r_det = client.get(detalhe_url)
    assert r_det.status_code == 200
    assert "Empresa Ômega" in r_det.text

    # Gerar currículo e auditar de novo
    r_ger = client.post(f"/vagas/{vaga_id}/gerar", follow_redirects=True)
    assert r_ger.status_code == 200
    assert "PRONTA" in r_ger.text

    r_html = client.get(f"/vagas/{vaga_id}/curriculo/html")
    assert r_html.status_code == 200
    assert "Maria Exemplo" in r_html.text

    r_aud = client.post(f"/vagas/{vaga_id}/auditar", follow_redirects=True)
    assert r_aud.status_code == 200
    assert "Aprovado" in r_aud.text

    # Editar vaga
    r_ed = client.post(
        f"/vagas/{vaga_id}/editar",
        data={
            "empresa": "Empresa Ômega Editada",
            "titulo": "Analista de Operações",
            "cidade": "Cidade Exemplo/UF",
            "modalidade": "remoto",
            "link": "https://portal.exemplo.com/vagas/999",
            "data_publicacao": "2026-12-01",
            "descricao": "Descrição atualizada de processos.",
        },
        follow_redirects=True,
    )
    assert r_ed.status_code == 200
    assert "Empresa Ômega Editada" in r_ed.text

    # Mudar status com observação
    r_st = client.post(
        f"/vagas/{vaga_id}/status",
        data={"status": "ENVIADA", "observacao": "Enviada via portal teste"},
        follow_redirects=True,
    )
    assert r_st.status_code == 200
    assert "ENVIADA" in r_st.text
    assert "Enviada via portal teste" in r_st.text

    # Excluir vaga
    r_del = client.post(f"/vagas/{vaga_id}/excluir", follow_redirects=True)
    assert r_del.status_code == 200
    assert client.get(detalhe_url).status_code == 404
    assert demo_dir.exists()


def test_salvar_perfil_e_regras_com_tipos_excluidos(tmp_path: Path, demo_modelo: Path) -> None:
    client, demo_dir = _client_demo(tmp_path, demo_modelo)

    r_perf = client.post(
        "/perfil",
        data={
            "nome": "Maria Atualizada",
            "cidade": "Cidade Exemplo/UF",
            "telefone": "(00) 91111-2222",
            "email": "maria.atualizada@exemplo.com",
            "linkedin": "linkedin.com/in/maria-exemplo",
            "portfolio": "",
            "objetivo_padrao": "Analista de Processos",
            "resumo_padrao": "Resumo atualizado com mais de oitenta caracteres para validação completa do perfil.",
            "exp_cargo": ["Analista Júnior"],
            "exp_empresa": ["Empresa Alfa"],
            "exp_local": ["Cidade Exemplo/UF"],
            "exp_periodo": ["2023 – Atual"],
            "exp_atividades": ["Padronização de processos"],
            "form_curso": ["Gestão Empresarial"],
            "form_instituicao": ["Faculdade Exemplo"],
            "form_periodo": ["2020 – 2023"],
            "comp_titulo": ["Operações"],
            "comp_itens": ["Planilhas, Indicadores"],
            "idioma_nome": ["Português"],
            "idioma_nivel": ["Nativo"],
            "certificados": "Curso Exemplo (20h)",
            "projetos_texto": "Guia Interno: Documentação de rotinas",
            "resp_chave": ["disponibilidade"],
            "resp_valor": ["Imediata"],
        },
        follow_redirects=True,
    )
    assert r_perf.status_code == 200
    perfil = carregar_perfil(demo_dir / "perfil.yaml")
    assert perfil.nome == "Maria Atualizada"
    assert perfil.respostas_comuns["disponibilidade"] == "Imediata"

    r_reg = client.post(
        "/regras",
        data={
            "cidades_aceitas": "Cidade Exemplo/UF",
            "modalidades_aceitas": ["presencial", "hibrido", "remoto"],
            "max_dias_publicacao": "15",
            "limite_envios_dia": "5",
            "empresas_bloqueadas": "Empresa Bloqueada S.A.",
            "tipos_vaga_excluidos": "estagio\ntemporario",
            "area_nome": ["operacoes"],
            "area_palavras": ["operacoes, processos, analista"],
            "frases_proibidas": "fora da caixa",
            "frases_aprovadas": "foco em clareza",
            "tom": "formal e direto",
            "tamanho_resumo_min": "80",
            "tamanho_resumo_max": "900",
        },
        follow_redirects=True,
    )
    assert r_reg.status_code == 200
    regras = carregar_regras(demo_dir / "regras.yaml")
    assert "estagio" in regras.tipos_vaga_excluidos

    vaga_estagio = Vaga(
        empresa="Empresa Alfa",
        titulo="Estagio em Operacoes",
        cidade="Cidade Exemplo/UF",
        modalidade="hibrido",
        descricao="Apoio em processos.",
    )
    res_filtro = filtrar_vaga(vaga_estagio, regras)
    assert not res_filtro.aceita
    assert "excluído" in res_filtro.motivo.lower()


def test_llms_nunca_salva_chave_e_testa_falso(tmp_path: Path, demo_modelo: Path, monkeypatch) -> None:
    client, demo_dir = _client_demo(tmp_path, demo_modelo)
    monkeypatch.setenv("CHAVE_TESTE_AUTOVAGAS", "valor-super-secreto-nao-exibir")

    # Tentar salvar chave real em api_key_env deve ser recusado
    r_bad = client.post(
        "/llms/provedor",
        data={
            "nome": "prov_ruim",
            "tipo": "openai",
            "modelo": "gpt-4o-mini",
            "base_url": "https://api.openai.com/v1",
            "api_key_env": "sk-segredo123456",
        },
        follow_redirects=True,
    )
    assert r_bad.status_code == 200
    assert "nunca a chave secreta" in r_bad.text.lower()

    # Salvar nome de variável válida
    r_ok = client.post(
        "/llms/provedor",
        data={
            "nome": "openai_custom",
            "tipo": "openai",
            "modelo": "gpt-4o-mini",
            "base_url": "https://api.openai.com/v1",
            "api_key_env": "CHAVE_TESTE_AUTOVAGAS",
        },
        follow_redirects=True,
    )
    assert r_ok.status_code == 200
    assert "CHAVE_TESTE_AUTOVAGAS" in r_ok.text
    # Valor real da variável NUNCA aparece no HTML nem no YAML
    assert "valor-super-secreto-nao-exibir" not in r_ok.text
    llm_yaml_txt = (demo_dir / "llm.yaml").read_text(encoding="utf-8")
    assert "valor-super-secreto-nao-exibir" not in llm_yaml_txt
    assert carregar_llm_config(demo_dir / "llm.yaml").provedores["openai_custom"].api_key_env == "CHAVE_TESTE_AUTOVAGAS"

    # Testar provedor falso via HTMX
    r_test = client.post("/llms/testar/falso", headers={"HX-Request": "true"})
    assert r_test.status_code == 200
    assert "Conexão OK" in r_test.text


def test_bloqueio_post_origin_externa_e_escapamento_xss(tmp_path: Path, demo_modelo: Path) -> None:
    client, _ = _client_demo(tmp_path, demo_modelo)

    r_ext = client.post(
        "/vagas/1/status",
        data={"status": "ENVIADA", "observacao": "x"},
        headers={"Origin": "https://externo-malicioso.example"},
    )
    assert r_ext.status_code == 403

    r_cross = client.post(
        "/vagas/1/status",
        data={"status": "ENVIADA", "observacao": "x"},
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert r_cross.status_code == 403

    r_ref = client.post(
        "/vagas/1/status",
        data={"status": "ENVIADA", "observacao": "x"},
        headers={"Referer": "https://evil.example/form"},
    )
    assert r_ref.status_code == 403

    # XSS em anúncio e link javascript:
    r_xss = client.post(
        "/vagas/adicionar",
        data={
            "url": "javascript:alert(1)",
            "fonte": "manual",
            "llm_override": "falso",
            "texto": (
                "Empresa: <script>alert('xss')</script>\n"
                "Vaga: Analista <img src=x onerror=alert(1)>\n"
                "Cidade: Cidade Exemplo/UF\n"
                "Modalidade: remoto\n"
                "Descrição com <b>tag</b>."
            ),
        },
        follow_redirects=True,
    )
    assert r_xss.status_code == 200
    assert "<script>alert('xss')</script>" not in r_xss.text
    assert "&lt;script&gt;alert" in r_xss.text
    assert 'href="javascript:' not in r_xss.text

    # Escapamento em /vagas, / (painel via PENDENTE) e hub.html
    vaga_id = int(r_xss.url.path.rsplit("/", 1)[-1])
    client.post(
        f"/vagas/{vaga_id}/status",
        data={"status": "PENDENTE", "observacao": "<img src=x onerror=alert('obs')>"},
    )
    for rota in ("/", "/vagas", f"/vagas/{vaga_id}"):
        resp_tela = client.get(rota)
        assert resp_tela.status_code == 200
        assert "<script>alert('xss')</script>" not in resp_tela.text
        assert "<img src=x onerror=alert" not in resp_tela.text

    # Porta diferente no Origin contra Host explícito deve ser bloqueada (403)
    r_porta = client.post(
        "/vagas/1/status",
        data={"status": "ENVIADA", "observacao": "x"},
        headers={"Host": "127.0.0.1:8765", "Origin": "http://127.0.0.1:9999"},
    )
    assert r_porta.status_code == 403


def test_checagem_origin_em_todos_os_posts_e_hub_xss(tmp_path: Path, demo_modelo: Path) -> None:
    from autovagas.hub import gerar_hub

    client, demo_dir = _client_demo(tmp_path, demo_modelo)
    posts = [
        ("/onboarding/passo1", {"nome": "X", "cidade": "Y"}),
        ("/onboarding/passo2", {}),
        ("/onboarding/passo3", {"tipo": "falso"}),
        ("/vagas/adicionar", {"texto": "Empresa: A\nVaga: B"}),
        ("/vagas/1/status", {"status": "ENVIADA"}),
        ("/vagas/1/editar", {"empresa": "A", "titulo": "B"}),
        ("/vagas/1/gerar", {}),
        ("/vagas/1/auditar", {}),
        ("/vagas/1/excluir", {}),
        ("/pipeline/rodar", {"llm_override": "falso"}),
        ("/pipeline/agendador/pausar", {}),
        ("/pipeline/agendador/retomar", {}),
        ("/perfil", {"nome": "A", "cidade": "B"}),
        ("/regras", {}),
        ("/llms/provedor", {"nome": "p", "tipo": "falso"}),
        ("/llms/papeis", {"redator": "falso", "auditor": "falso"}),
        ("/llms/testar/falso", {}),
        ("/llms/excluir/falso", {}),
    ]
    for rota, dados in posts:
        r = client.post(rota, data=dados, headers={"Origin": "https://atacante.example"})
        assert r.status_code == 403, f"POST {rota} não bloqueou Origin externa"

    # Hub estático deve escapar '<' e '\'' no JSON/HTML
    repo = AppContext(pasta_base=demo_dir).repo()
    from autovagas.vagas import Vaga

    repo.adicionar(
        Vaga(
            empresa="</script><script>alert(1)</script>'",
            titulo="Vaga 'XSS' <img src=x>",
            cidade="Cidade/UF",
            observacao="Obs '</script>",
        )
    )
    hub_path = gerar_hub(repo, tmp_path / "hub_xss.html")
    hub_txt = hub_path.read_text(encoding="utf-8")
    assert "</script><script>alert(1)</script>" not in hub_txt
    assert "&#39;" in hub_txt or "\\u003c" in hub_txt


def test_pipeline_web_e_cli_demo(tmp_path: Path) -> None:
    demo_cli = tmp_path / "cli_demo"
    runner = CliRunner()
    res = runner.invoke(cli_app, ["demo", "--pasta", str(demo_cli)])
    assert res.exit_code == 0
    assert "25 vagas fictícias" in res.stdout

    app = criar_app(AppContext(pasta_base=demo_cli))
    client = TestClient(app)
    r_run = client.post(
        "/pipeline/rodar",
        data={"llm_override": "falso", "max_rodadas": "1"},
        headers={"HX-Request": "true"},
    )
    assert r_run.status_code == 200

    for _ in range(80):
        estado = client.get("/pipeline/estado")
        if "Concluída" in estado.text:
            break
        time.sleep(0.05)
    assert "Concluída" in estado.text

    # Histórico de execuções no SQLite e controle de pausa/retomada do agendador na tela Pipeline
    r_pip = client.get("/pipeline")
    assert r_pip.status_code == 200
    assert "Histórico de execuções" in r_pip.text
    assert "CONCLUIDA" in r_pip.text

    r_pausa = client.post("/pipeline/agendador/pausar", follow_redirects=True)
    assert r_pausa.status_code == 200
    assert "Pausado" in r_pausa.text

    r_retoma = client.post("/pipeline/agendador/retomar", follow_redirects=True)
    assert r_retoma.status_code == 200
    assert "Agendador retomado." in r_retoma.text


def test_modo_rede_exige_token_e_cookie_httponly_e_pwa_manifest(tmp_path: Path, demo_modelo: Path, monkeypatch) -> None:
    from autovagas.web.auth import (
        carregar_ou_criar_auth_rede,
        verificar_token_rede,
    )

    demo_dir = tmp_path / "demo_rede"
    shutil.copytree(demo_modelo, demo_dir)

    token_gerado, hash_salvo, criado_agora = carregar_ou_criar_auth_rede(demo_dir)
    assert criado_agora is True
    assert token_gerado is not None and len(token_gerado) >= 16
    assert token_gerado not in hash_salvo
    assert verificar_token_rede(token_gerado, hash_salvo) is True
    assert verificar_token_rede("token-errado", hash_salvo) is False

    # Segunda chamada não expõe novamente o token em claro
    token_2, hash_2, criado_2 = carregar_ou_criar_auth_rede(demo_dir)
    assert criado_2 is False
    assert token_2 is None
    assert hash_2 == hash_salvo

    app = criar_app(AppContext(pasta_base=demo_dir, modo_rede=True, rede_token_hash=hash_salvo))
    client = TestClient(app)

    # Sem token -> 401
    assert client.get("/", follow_redirects=False).status_code == 401
    assert client.get("/vagas", follow_redirects=False).status_code == 401
    assert client.post("/vagas/1/status", data={"status": "ENVIADA"}).status_code == 401

    # Manifest PWA acessível
    r_man = client.get("/manifest.webmanifest")
    assert r_man.status_code == 200
    assert "AutoVagas" in r_man.text

    # Token errado -> 401
    r_bad = client.post("/login", data={"token": "errado"}, follow_redirects=False)
    assert r_bad.status_code == 401

    # Login válido -> 303 + cookie HttpOnly + SameSite
    r_ok = client.post("/login", data={"token": token_gerado}, follow_redirects=False)
    assert r_ok.status_code == 303
    set_cookie = r_ok.headers.get("set-cookie", "").lower()
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie

    # Agora autenticado -> 200 e HTML contém link do manifest PWA
    r_painel = client.get("/")
    assert r_painel.status_code == 200
    assert 'rel="manifest"' in r_painel.text

    # POST em modo rede com Origin correspondente ao Host funciona
    r_post_ok = client.post(
        "/vagas/1/status",
        data={"status": "ENVIADA", "observacao": "via celular"},
        headers={"Host": "192.168.1.50:8765", "Origin": "http://192.168.1.50:8765"},
        follow_redirects=False,
    )
    assert r_post_ok.status_code == 303

    # Logout invalida sessão
    client.post("/logout")
    assert client.get("/").status_code == 401

    # CLI `autovagas app --rede` usa host 0.0.0.0; sem `--rede` usa 127.0.0.1
    chamadas_srv: list[dict] = []
    monkeypatch.setattr("autovagas.cli.servir_app", lambda **kw: chamadas_srv.append(kw))
    runner = CliRunner()
    assert runner.invoke(cli_app, ["app", "--pasta", str(demo_dir), "--no-open"]).exit_code == 0
    assert runner.invoke(cli_app, ["app", "--pasta", str(demo_dir), "--rede", "--no-open"]).exit_code == 0
    assert chamadas_srv[0]["rede"] is False
    assert chamadas_srv[1]["rede"] is True
