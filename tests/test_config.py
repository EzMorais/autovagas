"""Testes de carregamento e validação de configurações."""

from pathlib import Path

import pytest

from autovagas.config import carregar_llm_config, carregar_perfil, carregar_regras

EXEMPLOS = Path(__file__).resolve().parent.parent / "exemplos"


def test_carregar_exemplos() -> None:
    perfil = carregar_perfil(EXEMPLOS / "perfil.example.yaml")
    regras = carregar_regras(EXEMPLOS / "regras.example.yaml")
    llm_cfg = carregar_llm_config(EXEMPLOS / "llm.example.yaml")

    assert perfil.nome == "Maria Exemplo"
    assert len(perfil.experiencias) == 2
    assert "Maria Exemplo" in perfil.texto_completo()

    assert "Cidade Exemplo/UF" in regras.cidades_aceitas
    assert "hibrido" in regras.modalidades_aceitas
    assert "operacoes" in regras.areas

    assert "openai_padrao" in llm_cfg.provedores
    assert llm_cfg.papeis.redator == ["openai_padrao", "ollama_local"]
    assert llm_cfg.papeis.auditor == ["anthropic_auditor", "openai_padrao"]


def test_llm_config_lista_provedores_e_papel_string(tmp_path: Path) -> None:
    cfg_file = tmp_path / "llm.yaml"
    cfg_file.write_text(
        """
papeis:
  redator: local_cli
  auditor: falso
provedores:
  - nome: local_cli
    tipo: cli
    comando: "llm -m teste"
""",
        encoding="utf-8",
    )
    cfg = carregar_llm_config(cfg_file)
    assert cfg.papeis.redator == ["local_cli"]
    assert cfg.papeis.auditor == ["falso"]
    assert cfg.provedores["local_cli"].tipo == "cli"


def test_arquivo_ausente_gera_erro(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        carregar_perfil(tmp_path / "inexistente.yaml")
