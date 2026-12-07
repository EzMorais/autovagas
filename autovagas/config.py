"""Carregamento e validação de perfil.yaml, regras.yaml e llm.yaml."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from autovagas.utils import normalizar_texto


class Experiencia(BaseModel):
    """Experiência profissional declarada pelo candidato."""

    cargo: str
    empresa: str
    local: str = ""
    periodo: str
    atividades: list[str] = Field(default_factory=list)


class Formacao(BaseModel):
    """Formação acadêmica ou técnica."""

    curso: str
    instituicao: str
    periodo: str = ""


class CompetenciaGrupo(BaseModel):
    """Agrupamento de competências do candidato."""

    titulo: str
    itens: list[str] = Field(default_factory=list)


class Idioma(BaseModel):
    """Idioma e nível de proficiência."""

    idioma: str
    nivel: str


class Projeto(BaseModel):
    """Projeto relevante declarado no perfil."""

    nome: str
    descricao: str | list[str] = ""


class Perfil(BaseModel):
    """Fatos verificáveis do candidato usados para gerar e auditar currículos."""

    nome: str
    cidade: str
    telefone: str = ""
    email: str = ""
    linkedin: str = ""
    portfolio: str = ""
    objetivo_padrao: str = ""
    resumo_padrao: str = ""
    experiencias: list[Experiencia] = Field(default_factory=list)
    formacao: list[Formacao] = Field(default_factory=list)
    competencias: list[CompetenciaGrupo] = Field(default_factory=list)
    projetos: list[Projeto] = Field(default_factory=list)
    certificados: list[str] = Field(default_factory=list)
    idiomas: list[Idioma] = Field(default_factory=list)
    respostas_comuns: dict[str, str] = Field(default_factory=dict)

    def texto_completo(self) -> str:
        """Concatena todos os fatos do perfil para auditoria e contexto de prompt."""
        partes: list[str] = [
            self.nome,
            self.cidade,
            self.objetivo_padrao,
            self.resumo_padrao,
        ]
        for exp in self.experiencias:
            partes.extend([exp.cargo, exp.empresa, exp.local, exp.periodo, *exp.atividades])
        for form in self.formacao:
            partes.extend([form.curso, form.instituicao, form.periodo])
        for comp in self.competencias:
            partes.extend([comp.titulo, *comp.itens])
        for proj in self.projetos:
            desc = proj.descricao if isinstance(proj.descricao, str) else " ".join(proj.descricao)
            partes.extend([proj.nome, desc])
        partes.extend(self.certificados)
        for idm in self.idiomas:
            partes.extend([idm.idioma, idm.nivel])
        for k, v in self.respostas_comuns.items():
            partes.extend([k, v])
        return "\n".join(p for p in partes if p)


class AgendadorConfig(BaseModel):
    """Configuração do agendador automático da pipeline."""

    ativo: bool = False
    intervalo_horas: float = 6.0
    janela_inicio: str = "08:00"
    janela_fim: str = "22:00"
    max_execucoes_dia: int = 4


class FontesConfig(BaseModel):
    """Configuração das fontes públicas de busca de vagas."""

    gupy: list[str] = Field(default_factory=list)
    greenhouse: list[str] = Field(default_factory=list)
    lever: list[str] = Field(default_factory=list)
    intervalo_requisicoes_s: float = 1.5
    respeitar_robots: bool = True


class NotificacoesConfig(BaseModel):
    """Configuração de notificações e bot do Telegram."""

    telegram_chat_ids: list[int] = Field(default_factory=list)
    telegram_env: str = "AUTOVAGAS_TELEGRAM_TOKEN"
    notificar_vaga_pronta: bool = True
    notificar_pendencia: bool = True
    notificar_erro_llm: bool = True


class Regras(BaseModel):
    """Regras de filtragem de vagas e estilo textual."""

    cidades_aceitas: list[str] = Field(default_factory=list)
    modalidades_aceitas: list[str] = Field(default_factory=lambda: ["presencial", "hibrido", "remoto"])
    areas: dict[str, list[str]] = Field(default_factory=dict)
    empresas_bloqueadas: list[str] = Field(default_factory=list)
    frases_proibidas: list[str] = Field(default_factory=list)
    frases_aprovadas: list[str] = Field(default_factory=list)
    tom: str = "formal, direto e natural"
    max_dias_publicacao: int | None = 30
    limite_envios_dia: int | None = None
    tamanho_resumo_min: int = 80
    tamanho_resumo_max: int = 900
    tipos_vaga_excluidos: list[str] = Field(default_factory=list)
    agendador: AgendadorConfig = Field(default_factory=AgendadorConfig)
    fontes: FontesConfig = Field(default_factory=FontesConfig)
    notificacoes: NotificacoesConfig = Field(default_factory=NotificacoesConfig)

    @field_validator("modalidades_aceitas", mode="before")
    @classmethod
    def _normalizar_modalidades(cls, valor: list[str] | None) -> list[str]:
        if not valor:
            return []
        return [normalizar_texto(item) for item in valor if str(item).strip()]


class ProvedorLLMConfig(BaseModel):
    """Configuração de um provedor de LLM (sem segredos em texto claro)."""

    nome: str = ""
    tipo: Literal["openai", "anthropic", "gemini", "ollama", "cli", "falso"]
    modelo: str = ""
    base_url: str | None = None
    api_key_env: str | None = None
    comando: list[str] | str | None = None
    timeout: float = 60.0
    temperatura: float = 0.2
    headers: dict[str, str] = Field(default_factory=dict)


class PapeisLLM(BaseModel):
    """Mapeamento de papéis da pipeline para listas ordenadas de provedores (fallback)."""

    redator: list[str] = Field(default_factory=lambda: ["falso"])
    auditor: list[str] = Field(default_factory=lambda: ["falso"])
    extrator: list[str] | None = None

    @field_validator("redator", "auditor", "extrator", mode="before")
    @classmethod
    def _garantir_lista(cls, valor: str | list[str] | None) -> list[str] | None:
        if valor is None:
            return None
        if isinstance(valor, str):
            return [valor]
        return list(valor)


class LLMConfig(BaseModel):
    """Configuração completa dos provedores e papéis de LLM."""

    provedores: dict[str, ProvedorLLMConfig] = Field(default_factory=dict)
    papeis: PapeisLLM = Field(default_factory=PapeisLLM)
    max_tentativas: int = 3
    backoff_inicial: float = 1.0

    @model_validator(mode="before")
    @classmethod
    def _normalizar_provedores(cls, dados: dict) -> dict:
        if not isinstance(dados, dict):
            return dados
        bruto = dados.get("provedores")
        if isinstance(bruto, list):
            mapa: dict[str, dict] = {}
            for item in bruto:
                if isinstance(item, dict) and item.get("nome"):
                    mapa[item["nome"]] = item
            dados = {**dados, "provedores": mapa}
        elif isinstance(bruto, dict):
            mapa = {}
            for nome, cfg in bruto.items():
                if isinstance(cfg, dict):
                    mapa[nome] = {"nome": nome, **cfg}
                else:
                    mapa[nome] = cfg
            dados = {**dados, "provedores": mapa}
        return dados


def _ler_yaml(caminho: Path) -> dict:
    if not caminho.exists():
        raise FileNotFoundError(f"Arquivo de configuração não encontrado: {caminho}")
    conteudo = yaml.safe_load(caminho.read_text(encoding="utf-8"))
    if conteudo is None:
        return {}
    if not isinstance(conteudo, dict):
        raise ValueError(f"Arquivo YAML inválido (esperado objeto raiz): {caminho}")
    return conteudo


def carregar_perfil(caminho: Path = Path("perfil.yaml")) -> Perfil:
    """Carrega e valida perfil.yaml."""
    return Perfil.model_validate(_ler_yaml(caminho))


def carregar_regras(caminho: Path = Path("regras.yaml")) -> Regras:
    """Carrega e valida regras.yaml."""
    return Regras.model_validate(_ler_yaml(caminho))


def carregar_llm_config(caminho: Path = Path("llm.yaml")) -> LLMConfig:
    """Carrega e valida llm.yaml."""
    return LLMConfig.model_validate(_ler_yaml(caminho))


def _escrever_yaml(dados: dict, caminho: Path, cabecalho: str = "") -> Path:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    corpo = yaml.safe_dump(
        dados,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    )
    conteudo = f"{cabecalho.rstrip()}\n{corpo}" if cabecalho else corpo
    caminho.write_text(conteudo, encoding="utf-8")
    return caminho


def salvar_perfil(perfil: Perfil, caminho: Path = Path("perfil.yaml")) -> Path:
    """Valida e grava perfil.yaml."""
    validado = Perfil.model_validate(perfil.model_dump())
    return _escrever_yaml(validado.model_dump(), caminho)


def salvar_regras(regras: Regras, caminho: Path = Path("regras.yaml")) -> Path:
    """Valida e grava regras.yaml."""
    validado = Regras.model_validate(regras.model_dump())
    return _escrever_yaml(validado.model_dump(), caminho)


def salvar_llm_config(cfg: LLMConfig, caminho: Path = Path("llm.yaml")) -> Path:
    """Valida e grava llm.yaml sem jamais persistir segredos em texto claro."""
    validado = LLMConfig.model_validate(cfg.model_dump())
    dados = validado.model_dump(exclude_none=True)
    provedores_limpos: dict[str, dict] = {}
    for nome, prov in dados.get("provedores", {}).items():
        limpo = {k: v for k, v in prov.items() if k != "nome" and v not in ("", None, {}, [])}
        provedores_limpos[nome] = limpo
    dados["provedores"] = provedores_limpos
    return _escrever_yaml(
        dados,
        caminho,
        cabecalho="# Nunca coloque chaves reais neste arquivo; use apenas nomes de variáveis de ambiente.",
    )
