"""Aplicação web local do AutoVagas com FastAPI, Jinja2 e HTMX."""

from __future__ import annotations

import importlib.resources
import json
import os
import shlex
import threading
import time
import webbrowser
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import uvicorn
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from autovagas.agendador import AgendadorPipeline
from autovagas.auditoria import (
    auditar_com_llm,
    auditar_deterministico,
    gerar_e_auditar_curriculo,
)
from autovagas.config import (
    CompetenciaGrupo,
    Experiencia,
    Formacao,
    Idioma,
    LLMConfig,
    PapeisLLM,
    Perfil,
    Projeto,
    ProvedorLLMConfig,
    Regras,
    carregar_llm_config,
    carregar_perfil,
    carregar_regras,
    salvar_llm_config,
    salvar_perfil,
    salvar_regras,
)
from autovagas.curriculo import CurriculoGerado, exportar_curriculo, gerar_pdf_playwright
from autovagas.db import RepositorioVagas
from autovagas.filtro import identificar_area
from autovagas.fontes import construir_fontes
from autovagas.llm.base import FakeLLM
from autovagas.llm.factory import criar_llm_para_papel, criar_provedor
from autovagas.notificacoes import Notificador
from autovagas.pipeline import ResumoPipeline, rodar_pipeline
from autovagas.telegram_bot import criar_telegram_se_configurado
from autovagas.utils import normalizar_texto
from autovagas.vagas import STATUS_VALIDOS, Vaga, extrair_vaga_texto
from autovagas.web.auth import (
    GerenciadorSessoes,
    carregar_ou_criar_auth_rede,
    verificar_token_rede,
)

_HOSTS_LOCAIS = {"127.0.0.1", "localhost", "testserver"}
_METODOS_MUTACAO = {"POST", "PUT", "PATCH", "DELETE"}

_LABELS_STATUS = {
    "PRONTA": "Pronta",
    "ENVIADA": "Enviada",
    "ENTREVISTA": "Entrevista",
    "PENDENTE": "Pendente",
    "PENDENTE_REVISAO": "Pendente revisão",
    "RECUSADA": "Recusada",
    "PULADA": "Pulada",
    "NOVA": "Nova",
}


@dataclass
class PipelineState:
    """Estado compartilhado da execução em segundo plano da pipeline."""

    lock: threading.Lock = field(default_factory=threading.Lock)
    rodando: bool = False
    concluida: bool = False
    erro: str = ""
    ultima_execucao: str = ""
    logs: list[str] = field(default_factory=list)
    resumo: ResumoPipeline | None = None


@dataclass
class AppContext:
    """Caminhos de trabalho e estado em memória da instância web."""

    pasta_base: Path = field(default_factory=lambda: Path.cwd())
    perfil_path: Path | None = None
    regras_path: Path | None = None
    llm_path: Path | None = None
    db_path: Path | None = None
    saida_path: Path | None = None
    pipeline_state: PipelineState = field(default_factory=PipelineState)
    notificador: Notificador | None = None
    modo_rede: bool = False
    rede_token_hash: str = ""
    sessoes: GerenciadorSessoes = field(default_factory=GerenciadorSessoes)

    def __post_init__(self) -> None:
        self.pasta_base = self.pasta_base.resolve()
        if self.perfil_path is None:
            self.perfil_path = self.pasta_base / "perfil.yaml"
        if self.regras_path is None:
            self.regras_path = self.pasta_base / "regras.yaml"
        if self.llm_path is None:
            self.llm_path = self.pasta_base / "llm.yaml"
        if self.db_path is None:
            self.db_path = self.pasta_base / "dados" / "autovagas.db"
        if self.saida_path is None:
            self.saida_path = self.pasta_base / "saida"

    def repo(self) -> RepositorioVagas:
        assert self.db_path is not None
        return RepositorioVagas(self.db_path)


def _diretorio_templates() -> Path:
    return Path(str(importlib.resources.files("autovagas").joinpath("templates")))


def _diretorio_static() -> Path:
    return Path(str(importlib.resources.files("autovagas").joinpath("static")))


def _link_seguro(url: str) -> str:
    limpo = (url or "").strip()
    return limpo if limpo.lower().startswith(("http://", "https://")) else ""


def _validar_api_key_env(valor: str) -> str | None:
    limpo = (valor or "").strip()
    if not limpo:
        return None
    if (
        limpo.startswith(("sk-", "AIza", "ghp_", "xox", "Bearer "))
        or any(ch.isspace() for ch in limpo)
        or "=" in limpo
        or len(limpo) > 64
    ):
        raise ValueError(
            "Informe apenas o nome da variável de ambiente (ex.: OPENAI_API_KEY), nunca a chave secreta."
        )
    return limpo


def _eh_origem_permitida(valor_url: str, host_header: str = "") -> bool:
    if not valor_url or valor_url.strip().lower() == "null":
        return False
    parsed = urlparse(valor_url)
    if parsed.scheme not in {"http", "https"}:
        return False
    host_limpo = (host_header or "").strip().lower()
    if host_limpo and host_limpo != "testserver":
        return parsed.netloc.lower() == host_limpo
    return (parsed.hostname or "").lower() in _HOSTS_LOCAIS


def _linhas_limpas(texto: str) -> list[str]:
    return [ln.strip() for ln in (texto or "").splitlines() if ln.strip()]


def _carregar_estado_configs(ctx: AppContext) -> tuple[Perfil | None, Regras, LLMConfig]:
    assert ctx.perfil_path and ctx.regras_path and ctx.llm_path
    perfil = carregar_perfil(ctx.perfil_path) if ctx.perfil_path.exists() else None
    regras = carregar_regras(ctx.regras_path) if ctx.regras_path.exists() else Regras()
    llm_cfg = carregar_llm_config(ctx.llm_path) if ctx.llm_path.exists() else LLMConfig()
    return perfil, regras, llm_cfg


def _resolver_llm(cfg: LLMConfig, papel: str, override: str | None = None):
    if override == "falso":
        return FakeLLM()
    if cfg.provedores or override:
        return criar_llm_para_papel(cfg, papel, override=override or None)
    return FakeLLM()


def _redirect(url: str, msg: str = "", msg_tipo: str = "ok") -> RedirectResponse:
    destino = url
    if msg:
        sep = "&" if "?" in url else "?"
        destino = f"{url}{sep}msg={quote(msg)}&msg_tipo={quote(msg_tipo)}"
    return RedirectResponse(destino, status_code=303)


def _calcular_graficos(vagas: list[Vaga], regras: Regras) -> tuple[list[dict], list[dict]]:
    hoje = date.today()
    contagem_dias: dict[str, int] = {}
    dias_lista: list[date] = [hoje - timedelta(days=offset) for offset in range(6, -1, -1)]
    for d in dias_lista:
        contagem_dias[d.isoformat()] = 0

    for v in vagas:
        if v.status in {"ENVIADA", "ENTREVISTA", "PRONTA"}:
            dia_ref = (v.atualizado_em or v.criado_em or "")[:10]
            if dia_ref in contagem_dias:
                contagem_dias[dia_ref] += 1

    max_dia = max(contagem_dias.values(), default=1) or 1
    grafico_dias: list[dict] = []
    largura_slot = 66
    largura_barra = 36
    altura_max = 128
    base_y = 166
    for idx, d in enumerate(dias_lista):
        chave = d.isoformat()
        val = contagem_dias[chave]
        h = max(4, int((val / max_dia) * altura_max)) if val > 0 else 2
        x = 46 + idx * largura_slot
        grafico_dias.append(
            {
                "x": x,
                "y": base_y - h,
                "w": largura_barra,
                "h": h,
                "cx": x + largura_barra // 2,
                "valor": val,
                "label": d.strftime("%d/%m"),
            }
        )

    contagem_areas: dict[str, int] = {}
    for v in vagas:
        area = identificar_area(v, regras) or "Outras"
        contagem_areas[area] = contagem_areas.get(area, 0) + 1

    max_area = max(contagem_areas.values(), default=1) or 1
    grafico_areas = [
        {
            "nome": nome[:18],
            "valor": total,
            "w": max(8, int((total / max_area) * 330)),
        }
        for nome, total in sorted(contagem_areas.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    return grafico_dias, grafico_areas


def _montar_proximas_acoes(vagas: list[Vaga]) -> list[dict]:
    prioridade = {"PENDENTE_REVISAO": 0, "PENDENTE": 1, "PRONTA": 2, "ENTREVISTA": 3}
    candidatas = [v for v in vagas if v.status in prioridade]
    candidatas.sort(key=lambda v: (prioridade[v.status], -(v.id or 0)))
    acoes: list[dict] = []
    for v in candidatas[:10]:
        if v.status == "PRONTA":
            motivo = v.observacao or "Currículo aprovado e pronto para envio manual."
        elif v.status == "ENTREVISTA":
            motivo = v.observacao or "Acompanhar próxima etapa da entrevista."
        else:
            motivo = v.observacao or "Ação manual necessária."
        acoes.append(
            {
                "id": v.id,
                "empresa": v.empresa,
                "titulo": v.titulo,
                "status": v.status,
                "status_label": _LABELS_STATUS.get(v.status, v.status),
                "motivo": motivo,
                "link_valido": _link_seguro(v.link),
            }
        )
    return acoes


def _parse_auditoria(vaga: Vaga, perfil: Perfil | None, regras: Regras) -> dict[str, Any] | None:
    if vaga.auditoria_json:
        try:
            dados = json.loads(vaga.auditoria_json)
            if isinstance(dados, dict):
                return dados
        except json.JSONDecodeError:
            pass
    if vaga.curriculo_json and perfil is not None:
        try:
            conteudo = CurriculoGerado.model_validate_json(vaga.curriculo_json)
            problemas_det = auditar_deterministico(conteudo, perfil, regras, vaga=vaga)
            return {
                "aprovado": len(problemas_det) == 0 and vaga.status != "PENDENTE_REVISAO",
                "rodadas": 1,
                "problemas_regras": problemas_det,
                "problemas_llm": [] if vaga.status != "PENDENTE_REVISAO" else [vaga.observacao],
            }
        except Exception:  # noqa: BLE001
            return None
    if vaga.status in {"PRONTA", "ENVIADA", "ENTREVISTA"} and vaga.curriculo_html:
        return {
            "aprovado": True,
            "rodadas": 1,
            "problemas_regras": [],
            "problemas_llm": [],
        }
    if vaga.status == "PENDENTE_REVISAO":
        return {
            "aprovado": False,
            "rodadas": 1,
            "problemas_regras": [],
            "problemas_llm": [vaga.observacao or "Marcada para revisão."],
        }
    return None


def _resolver_caminho_arquivo(caminho_str: str, pasta_base: Path) -> Path | None:
    if not caminho_str:
        return None
    p = Path(caminho_str)
    if p.is_absolute() and p.exists():
        return p
    rel = pasta_base / p
    return rel if rel.exists() else None


def criar_app(ctx: AppContext | None = None) -> FastAPI:
    """Cria a instância FastAPI configurada para o diretório informado."""
    contexto = ctx or AppContext()
    if contexto.modo_rede and not contexto.rede_token_hash:
        raise ValueError("Modo --rede exige rede_token_hash configurado.")
    templates = Jinja2Templates(directory=str(_diretorio_templates()))
    app = FastAPI(title="AutoVagas", docs_url=None, redoc_url=None)
    app.state.ctx = contexto

    static_dir = _diretorio_static()
    if static_dir.exists():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.middleware("http")
    async def seguranca_middleware(request: Request, call_next):
        if request.method in _METODOS_MUTACAO:
            sec_fetch = request.headers.get("sec-fetch-site", "").strip().lower()
            if sec_fetch == "cross-site":
                return JSONResponse(
                    {"detail": "Requisição cross-site bloqueada por segurança."},
                    status_code=403,
                )
            host_header = request.headers.get("host", "")
            origin = request.headers.get("origin")
            if origin is not None:
                if not _eh_origem_permitida(origin, host_header):
                    return JSONResponse(
                        {"detail": "Origin externa bloqueada por segurança."},
                        status_code=403,
                    )
            else:
                referer = request.headers.get("referer")
                if referer is not None and not _eh_origem_permitida(referer, host_header):
                    return JSONResponse(
                        {"detail": "Referer externo bloqueado por segurança."},
                        status_code=403,
                    )

        if contexto.modo_rede:
            caminho = request.url.path
            rotas_abertas = {"/login", "/manifest.webmanifest"}
            if caminho not in rotas_abertas and not caminho.startswith("/static/"):
                sid = request.cookies.get("autovagas_sessao")
                auth_header = request.headers.get("authorization", "")
                bearer = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
                autenticado = contexto.sessoes.valida(sid) or (
                    bool(bearer) and verificar_token_rede(bearer, contexto.rede_token_hash)
                )
                if not autenticado:
                    aceita = request.headers.get("accept", "")
                    if request.method == "GET" and "text/html" in aceita:
                        return templates.TemplateResponse(
                            request,
                            "web/login.html",
                            {
                                "request": request,
                                "pagina": "login",
                                "msg": "",
                                "msg_tipo": "ok",
                                "modo_rede": True,
                                "erro": "",
                            },
                            status_code=401,
                        )
                    return JSONResponse({"detail": "Token de acesso obrigatório."}, status_code=401)

        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "same-origin"
        return response

    def render(request: Request, nome_template: str, **extras: Any) -> HTMLResponse:
        msg = request.query_params.get("msg", "")
        msg_tipo = request.query_params.get("msg_tipo", "ok")
        dados = {
            "request": request,
            "msg": msg,
            "msg_tipo": msg_tipo,
            "modo_rede": contexto.modo_rede,
            **extras,
        }
        return templates.TemplateResponse(request, nome_template, dados)

    @app.get("/manifest.webmanifest")
    def pwa_manifest():
        manifest_path = _diretorio_static() / "manifest.webmanifest"
        return FileResponse(manifest_path, media_type="application/manifest+json")

    @app.get("/login", response_class=HTMLResponse)
    def login_get(request: Request):
        if not contexto.modo_rede:
            return RedirectResponse("/", status_code=303)
        return render(request, "web/login.html", pagina="login", erro="")

    @app.post("/login", response_class=HTMLResponse)
    def login_post(request: Request, token: str = Form(...)):
        if not contexto.modo_rede:
            return RedirectResponse("/", status_code=303)
        if not verificar_token_rede(token.strip(), contexto.rede_token_hash):
            return templates.TemplateResponse(
                request,
                "web/login.html",
                {
                    "request": request,
                    "pagina": "login",
                    "msg": "",
                    "msg_tipo": "err",
                    "modo_rede": True,
                    "erro": "Token inválido.",
                },
                status_code=401,
            )
        sid = contexto.sessoes.criar()
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie(
            key="autovagas_sessao",
            value=sid,
            httponly=True,
            samesite="lax",
            path="/",
        )
        return resp

    @app.post("/logout")
    def logout_post(request: Request):
        contexto.sessoes.revogar(request.cookies.get("autovagas_sessao"))
        resp = RedirectResponse("/login", status_code=303)
        resp.delete_cookie("autovagas_sessao", path="/")
        return resp

    # ---------- Painel ----------
    @app.get("/", response_class=HTMLResponse)
    def painel(request: Request):
        assert contexto.perfil_path is not None
        if not contexto.perfil_path.exists():
            return RedirectResponse("/onboarding?passo=1", status_code=303)

        perfil, regras, _ = _carregar_estado_configs(contexto)
        vagas = contexto.repo().listar()
        contagens = {st: 0 for st in STATUS_VALIDOS}
        for v in vagas:
            contagens[v.status] = contagens.get(v.status, 0) + 1

        cards = [
            {"chave": "TOTAL", "titulo": "Total", "total": len(vagas), "href": "/vagas"},
            {"chave": "PRONTA", "titulo": "Pronta", "total": contagens["PRONTA"], "href": "/vagas?status=PRONTA"},
            {"chave": "ENVIADA", "titulo": "Enviada", "total": contagens["ENVIADA"], "href": "/vagas?status=ENVIADA"},
            {"chave": "ENTREVISTA", "titulo": "Entrevista", "total": contagens["ENTREVISTA"], "href": "/vagas?status=ENTREVISTA"},
            {"chave": "PENDENTE", "titulo": "Pendente", "total": contagens["PENDENTE"], "href": "/vagas?status=PENDENTE"},
            {"chave": "PENDENTE_REVISAO", "titulo": "Pendente revisão", "total": contagens["PENDENTE_REVISAO"], "href": "/vagas?status=PENDENTE_REVISAO"},
            {"chave": "RECUSADA", "titulo": "Recusada", "total": contagens["RECUSADA"], "href": "/vagas?status=RECUSADA"},
            {"chave": "PULADA", "titulo": "Pulada", "total": contagens["PULADA"], "href": "/vagas?status=PULADA"},
        ]
        grafico_dias, grafico_areas = _calcular_graficos(vagas, regras)
        proximas_acoes = _montar_proximas_acoes(vagas)
        return render(
            request,
            "web/painel.html",
            pagina="painel",
            perfil=perfil,
            total_vagas=len(vagas),
            cards=cards,
            grafico_dias=grafico_dias,
            grafico_areas=grafico_areas,
            proximas_acoes=proximas_acoes,
        )

    # ---------- Onboarding (Primeiro uso) ----------
    @app.get("/onboarding", response_class=HTMLResponse)
    def onboarding_get(request: Request, passo: int = 1):
        passo_valido = min(3, max(1, passo))
        perfil, _, _ = _carregar_estado_configs(contexto)
        dados_passo1 = perfil.model_dump() if perfil else {}
        cidade_sugerida = perfil.cidade if perfil else "Cidade Exemplo/UF"
        return render(
            request,
            "web/onboarding.html",
            pagina="painel",
            passo=passo_valido,
            dados=dados_passo1,
            cidade_sugerida=cidade_sugerida,
        )

    @app.post("/onboarding/passo1")
    def onboarding_passo1(
        nome: str = Form(...),
        cidade: str = Form(...),
        email: str = Form(""),
        telefone: str = Form(""),
        objetivo_padrao: str = Form(""),
        resumo_padrao: str = Form(""),
        exp_cargo: str = Form(""),
        exp_empresa: str = Form(""),
        exp_periodo: str = Form(""),
        form_curso: str = Form(""),
    ):
        assert contexto.perfil_path is not None
        experiencias = []
        if exp_cargo.strip() and exp_empresa.strip():
            experiencias.append(
                Experiencia(
                    cargo=exp_cargo.strip(),
                    empresa=exp_empresa.strip(),
                    local=cidade.strip(),
                    periodo=exp_periodo.strip() or "Atual",
                )
            )
        formacoes = []
        if form_curso.strip():
            formacoes.append(Formacao(curso=form_curso.strip(), instituicao="Instituição", periodo=""))
        perfil = Perfil(
            nome=nome.strip(),
            cidade=cidade.strip(),
            email=email.strip(),
            telefone=telefone.strip(),
            objetivo_padrao=objetivo_padrao.strip(),
            resumo_padrao=resumo_padrao.strip(),
            experiencias=experiencias,
            formacao=formacoes,
        )
        salvar_perfil(perfil, contexto.perfil_path)
        return _redirect("/onboarding?passo=2")

    @app.post("/onboarding/passo2")
    def onboarding_passo2(
        cidades_aceitas: str = Form(""),
        areas_texto: str = Form(""),
        modalidades_aceitas: list[str] = Form(default=[]),
        max_dias_publicacao: int = Form(30),
        empresas_bloqueadas: str = Form(""),
        tipos_vaga_excluidos: str = Form(""),
    ):
        assert contexto.regras_path is not None
        areas: dict[str, list[str]] = {}
        for ln in _linhas_limpas(areas_texto):
            if ":" in ln:
                nome_area, resto = ln.split(":", 1)
                kws = [k.strip() for k in resto.split(",") if k.strip()]
                if nome_area.strip() and kws:
                    areas[nome_area.strip()] = kws
        regras = Regras(
            cidades_aceitas=_linhas_limpas(cidades_aceitas),
            modalidades_aceitas=modalidades_aceitas or ["presencial", "hibrido", "remoto"],
            areas=areas,
            empresas_bloqueadas=_linhas_limpas(empresas_bloqueadas),
            tipos_vaga_excluidos=_linhas_limpas(tipos_vaga_excluidos),
            max_dias_publicacao=max_dias_publicacao,
        )
        salvar_regras(regras, contexto.regras_path)
        return _redirect("/onboarding?passo=3")

    @app.post("/onboarding/passo3")
    def onboarding_passo3(
        tipo: str = Form("falso"),
        modelo: str = Form(""),
        base_url: str = Form(""),
        api_key_env: str = Form(""),
    ):
        assert contexto.llm_path is not None
        try:
            env_limpo = _validar_api_key_env(api_key_env)
        except ValueError as exc:
            return _redirect("/onboarding?passo=3", msg=str(exc), msg_tipo="err")

        nome_prov = "falso" if tipo == "falso" else f"{tipo}_principal"
        prov = ProvedorLLMConfig(
            nome=nome_prov,
            tipo=tipo,  # type: ignore[arg-type]
            modelo=modelo.strip() or ("deterministico-local" if tipo == "falso" else ""),
            base_url=base_url.strip() or None,
            api_key_env=env_limpo,
        )
        cfg = LLMConfig(
            provedores={nome_prov: prov},
            papeis=PapeisLLM(
                redator=[nome_prov],
                auditor=[nome_prov],
                extrator=[nome_prov],
            ),
        )
        salvar_llm_config(cfg, contexto.llm_path)
        (contexto.pasta_base / "dados").mkdir(parents=True, exist_ok=True)
        (contexto.pasta_base / "saida").mkdir(parents=True, exist_ok=True)
        return _redirect("/", msg="Configuração inicial concluída!", msg_tipo="ok")

    # ---------- Vagas ----------
    @app.get("/vagas", response_class=HTMLResponse)
    def listar_vagas(
        request: Request,
        q: str = "",
        status: str = "",
        area: str = "",
        cidade: str = "",
        nova: int = 0,
    ):
        _, regras, _ = _carregar_estado_configs(contexto)
        todas = contexto.repo().listar()
        q_norm = normalizar_texto(q)
        status_up = status.strip().upper()

        cidades_opcoes = sorted({v.cidade for v in todas if v.cidade})
        areas_opcoes = sorted(set(regras.areas.keys()) | {"Outras"})

        itens_filtrados = []
        for v in todas:
            area_v = identificar_area(v, regras) or "Outras"
            if status_up and v.status != status_up:
                continue
            if area and area_v != area:
                continue
            if cidade and v.cidade != cidade:
                continue
            if q_norm:
                blob = normalizar_texto(
                    f"{v.empresa} {v.titulo} {v.cidade} {v.fonte} {v.observacao} {v.descricao}"
                )
                if q_norm not in blob:
                    continue
            data_fmt = v.data_publicacao.isoformat() if v.data_publicacao else (v.criado_em or "")[:10]
            itens_filtrados.append(
                {
                    "vaga": v,
                    "area": area_v,
                    "data_fmt": data_fmt,
                    "link_valido": _link_seguro(v.link),
                }
            )

        return render(
            request,
            "web/vagas.html",
            pagina="vagas",
            vagas=itens_filtrados,
            total_vagas=len(todas),
            q=q,
            status_filtro=status_up,
            area_filtro=area,
            cidade_filtro=cidade,
            abrir_nova=bool(nova),
            status_opcoes=STATUS_VALIDOS,
            areas_opcoes=areas_opcoes,
            cidades_opcoes=cidades_opcoes,
        )

    @app.post("/vagas/adicionar")
    def adicionar_vaga(
        texto: str = Form(...),
        url: str = Form(""),
        fonte: str = Form("manual"),
        llm_override: str = Form(""),
    ):
        _, _, llm_cfg = _carregar_estado_configs(contexto)
        try:
            extrator = _resolver_llm(llm_cfg, "extrator", override=llm_override or None)
            vaga = extrair_vaga_texto(
                texto=texto,
                llm=extrator,
                url=url,
                fonte=fonte.strip() or "manual",
            )
            salva = contexto.repo().adicionar(vaga)
        except Exception as exc:  # noqa: BLE001
            return _redirect("/vagas?nova=1", msg=f"Erro ao extrair vaga: {exc}", msg_tipo="err")
        return _redirect(f"/vagas/{salva.id}", msg=f"Vaga #{salva.id} adicionada.", msg_tipo="ok")

    @app.get("/vagas/exportar-csv")
    def exportar_csv():
        destino = contexto.pasta_base / "dados" / "vagas.csv"
        contexto.repo().exportar_csv(destino)
        conteudo = destino.read_bytes()
        return Response(
            content=conteudo,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="vagas.csv"'},
        )

    @app.get("/vagas/{vaga_id}", response_class=HTMLResponse)
    def detalhe_vaga(request: Request, vaga_id: int):
        vaga = contexto.repo().obter(vaga_id)
        if vaga is None:
            raise HTTPException(status_code=404, detail="Vaga não encontrada.")

        perfil, regras, _ = _carregar_estado_configs(contexto)
        area = identificar_area(vaga, regras)
        auditoria = _parse_auditoria(vaga, perfil, regras)
        html_path = _resolver_caminho_arquivo(vaga.curriculo_html, contexto.pasta_base)
        pdf_path = _resolver_caminho_arquivo(vaga.curriculo_pdf, contexto.pasta_base)
        return render(
            request,
            "web/vaga_detalhe.html",
            pagina="vagas",
            vaga=vaga,
            area=area,
            auditoria=auditoria,
            link_valido=_link_seguro(vaga.link),
            status_opcoes=STATUS_VALIDOS,
            tem_html=html_path is not None,
            tem_pdf=pdf_path is not None,
        )

    @app.post("/vagas/{vaga_id}/status")
    def atualizar_status_vaga(
        request: Request,
        vaga_id: int,
        status: str = Form(...),
        observacao: str = Form(""),
    ):
        repo = contexto.repo()
        try:
            atual = repo.atualizar_status(vaga_id, status, observacao=observacao.strip())
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            return _redirect(f"/vagas/{vaga_id}", msg=str(exc), msg_tipo="err")

        referer = request.headers.get("referer", "")
        if "/vagas?" in referer or referer.rstrip("/").endswith("/vagas"):
            return _redirect("/vagas", msg=f"Vaga #{atual.id} marcada como {atual.status}.", msg_tipo="ok")
        return _redirect(f"/vagas/{atual.id}", msg=f"Status atualizado para {atual.status}.", msg_tipo="ok")

    @app.post("/vagas/{vaga_id}/editar")
    def editar_vaga(
        vaga_id: int,
        empresa: str = Form(...),
        titulo: str = Form(...),
        cidade: str = Form(""),
        modalidade: str = Form(""),
        link: str = Form(""),
        data_publicacao: str = Form(""),
        descricao: str = Form(""),
    ):
        try:
            contexto.repo().atualizar_vaga(
                vaga_id,
                empresa=empresa,
                titulo=titulo,
                cidade=cidade,
                modalidade=modalidade,
                link=link,
                data_publicacao=data_publicacao or None,
                descricao=descricao,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return _redirect(f"/vagas/{vaga_id}", msg="Dados da vaga atualizados.", msg_tipo="ok")

    @app.post("/vagas/{vaga_id}/excluir")
    def excluir_vaga(vaga_id: int):
        contexto.repo().excluir(vaga_id)
        return _redirect("/vagas", msg=f"Vaga #{vaga_id} excluída.", msg_tipo="ok")

    @app.post("/vagas/{vaga_id}/gerar")
    def gerar_curriculo_vaga(vaga_id: int):
        repo = contexto.repo()
        vaga = repo.obter(vaga_id)
        if vaga is None:
            raise HTTPException(status_code=404, detail="Vaga não encontrada.")

        perfil, regras, llm_cfg = _carregar_estado_configs(contexto)
        if perfil is None:
            return _redirect("/onboarding?passo=1", msg="Configure o perfil primeiro.", msg_tipo="warn")

        assert contexto.saida_path is not None
        redator = _resolver_llm(llm_cfg, "redator")
        auditor = _resolver_llm(llm_cfg, "auditor")
        try:
            aud = gerar_e_auditar_curriculo(perfil=perfil, vaga=vaga, regras=regras, redator=redator, auditor=auditor)
            html_path, pdf_path, _ = exportar_curriculo(
                perfil=perfil,
                vaga=vaga,
                conteudo=aud.conteudo,
                pasta_saida=contexto.saida_path,
                gerar_pdf=False,
            )
        except Exception as exc:  # noqa: BLE001
            return _redirect(f"/vagas/{vaga_id}", msg=f"Erro ao gerar currículo: {exc}", msg_tipo="err")

        auditoria_json = json.dumps(
            {
                "aprovado": aud.aprovado,
                "rodadas": aud.rodadas,
                "problemas_regras": aud.problemas_regras,
                "problemas_llm": aud.problemas_llm,
                "problemas": aud.problemas,
            },
            ensure_ascii=False,
        )
        novo_status = "PRONTA" if aud.aprovado else "PENDENTE_REVISAO"
        obs = (
            f"Aprovado na auditoria em {aud.rodadas} rodada(s)."
            if aud.aprovado
            else "Revisão necessária: " + "; ".join(aud.problemas)
        )
        repo.atualizar_status(
            vaga_id,
            novo_status,
            observacao=obs,
            curriculo_html=str(html_path),
            curriculo_pdf=str(pdf_path) if pdf_path else "",
            curriculo_json=aud.conteudo.model_dump_json(),
            auditoria_json=auditoria_json,
        )
        return _redirect(f"/vagas/{vaga_id}", msg=f"Currículo gerado ({novo_status}).", msg_tipo="ok")

    @app.post("/vagas/{vaga_id}/auditar")
    def auditar_vaga_novamente(vaga_id: int):
        repo = contexto.repo()
        vaga = repo.obter(vaga_id)
        if vaga is None:
            raise HTTPException(status_code=404, detail="Vaga não encontrada.")

        perfil, regras, llm_cfg = _carregar_estado_configs(contexto)
        if perfil is None:
            return _redirect("/onboarding?passo=1", msg="Configure o perfil primeiro.", msg_tipo="warn")

        if not vaga.curriculo_json:
            return gerar_curriculo_vaga(vaga_id)

        conteudo = CurriculoGerado.model_validate_json(vaga.curriculo_json)
        problemas_det = auditar_deterministico(conteudo, perfil, regras, vaga=vaga)
        auditor = _resolver_llm(llm_cfg, "auditor")
        try:
            aprovado_llm, problemas_llm, _ = auditar_com_llm(conteudo, perfil, regras, auditor)
        except Exception as exc:  # noqa: BLE001
            return _redirect(f"/vagas/{vaga_id}", msg=f"Erro na auditoria LLM: {exc}", msg_tipo="err")

        aprovado = (not problemas_det) and aprovado_llm and (not problemas_llm)
        todos = list(dict.fromkeys([*problemas_det, *problemas_llm]))
        auditoria_json = json.dumps(
            {
                "aprovado": aprovado,
                "rodadas": 1,
                "problemas_regras": problemas_det,
                "problemas_llm": problemas_llm,
                "problemas": todos,
            },
            ensure_ascii=False,
        )
        novo_status = "PRONTA" if aprovado else "PENDENTE_REVISAO"
        obs = (
            "Reauditoria aprovada."
            if aprovado
            else "Revisão necessária: " + "; ".join(todos)
        )
        repo.atualizar_status(vaga_id, novo_status, observacao=obs, auditoria_json=auditoria_json)
        return _redirect(f"/vagas/{vaga_id}", msg=f"Auditoria concluída ({novo_status}).", msg_tipo="ok")

    @app.get("/vagas/{vaga_id}/curriculo/html")
    def baixar_curriculo_html(vaga_id: int, download: int = 0):
        vaga = contexto.repo().obter(vaga_id)
        if vaga is None:
            raise HTTPException(status_code=404, detail="Vaga não encontrada.")
        caminho = _resolver_caminho_arquivo(vaga.curriculo_html, contexto.pasta_base)
        if caminho is None:
            raise HTTPException(status_code=404, detail="Currículo HTML ainda não gerado.")
        headers = {}
        if download:
            headers["Content-Disposition"] = f'attachment; filename="{caminho.name}"'
        return Response(
            content=caminho.read_bytes(),
            media_type="text/html; charset=utf-8",
            headers=headers,
        )

    @app.get("/vagas/{vaga_id}/curriculo/pdf")
    def baixar_curriculo_pdf(vaga_id: int):
        vaga = contexto.repo().obter(vaga_id)
        if vaga is None:
            raise HTTPException(status_code=404, detail="Vaga não encontrada.")
        pdf_path = _resolver_caminho_arquivo(vaga.curriculo_pdf, contexto.pasta_base)
        if pdf_path is None:
            html_path = _resolver_caminho_arquivo(vaga.curriculo_html, contexto.pasta_base)
            if html_path is None:
                return _redirect(f"/vagas/{vaga_id}", msg="Gere o currículo HTML primeiro.", msg_tipo="warn")
            destino_pdf = html_path.with_suffix(".pdf")
            gerado, aviso = gerar_pdf_playwright(html_path, destino_pdf)
            if gerado is None:
                return _redirect(
                    f"/vagas/{vaga_id}",
                    msg=aviso or "Playwright indisponível para gerar PDF.",
                    msg_tipo="warn",
                )
            contexto.repo().atualizar_status(vaga_id, vaga.status, curriculo_pdf=str(gerado))
            pdf_path = gerado
        return Response(
            content=pdf_path.read_bytes(),
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{pdf_path.name}"'},
        )

    # ---------- Pipeline ----------
    @app.get("/pipeline", response_class=HTMLResponse)
    def pipeline_pagina(request: Request):
        _, regras, _ = _carregar_estado_configs(contexto)
        repo = contexto.repo()
        vagas_novas = len(repo.listar(status="NOVA"))
        ag_estado = repo.obter_estado_agendador()
        execucoes = repo.listar_execucoes(limite=15)
        return render(
            request,
            "web/pipeline.html",
            pagina="pipeline",
            vagas_novas=vagas_novas,
            estado=contexto.pipeline_state,
            agendador_cfg=regras.agendador,
            agendador_estado=ag_estado,
            execucoes=execucoes,
        )

    @app.post("/pipeline/agendador/pausar")
    def pipeline_agendador_pausar():
        contexto.repo().atualizar_estado_agendador(pausado=True, ultimo_status="PAUSADO")
        return _redirect("/pipeline", msg="Agendador pausado.", msg_tipo="warn")

    @app.post("/pipeline/agendador/retomar")
    def pipeline_agendador_retomar():
        contexto.repo().atualizar_estado_agendador(pausado=False, ultimo_status="ATIVO")
        return _redirect("/pipeline", msg="Agendador retomado.", msg_tipo="ok")

    @app.get("/pipeline/estado", response_class=HTMLResponse)
    def pipeline_estado(request: Request):
        return templates.TemplateResponse(
            request,
            "web/_pipeline_estado.html",
            {"request": request, "estado": contexto.pipeline_state},
        )

    @app.post("/pipeline/rodar", response_class=HTMLResponse)
    def pipeline_rodar(
        request: Request,
        llm_override: str = Form(""),
        max_rodadas: int = Form(2),
        gupy_urls: str = Form(""),
        gerar_pdf: str = Form(""),
    ):
        perfil, regras, llm_cfg = _carregar_estado_configs(contexto)
        if perfil is None:
            return _redirect("/onboarding?passo=1", msg="Configure o perfil antes de rodar a pipeline.", msg_tipo="warn")

        st = contexto.pipeline_state
        with st.lock:
            if st.rodando:
                if request.headers.get("hx-request"):
                    return templates.TemplateResponse(
                        request,
                        "web/_pipeline_estado.html",
                        {"request": request, "estado": st},
                    )
                return _redirect("/pipeline", msg="Pipeline já está em execução.", msg_tipo="warn")

            st.rodando = True
            st.concluida = False
            st.erro = ""
            st.resumo = None
            st.logs = [f"[{datetime.now().strftime('%H:%M:%S')}] Iniciando pipeline..."]

        urls = _linhas_limpas(gupy_urls)
        fontes = construir_fontes(regras, gupy_extras=urls)
        usar_pdf = bool(gerar_pdf)

        def _append_log(msg: str) -> None:
            with st.lock:
                st.logs.append(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")

        def _executar() -> None:
            assert contexto.saida_path is not None
            repo = contexto.repo()
            exec_id = repo.registrar_execucao_inicio(origem="web")
            try:
                redator = _resolver_llm(llm_cfg, "redator", override=llm_override or None)
                auditor = _resolver_llm(llm_cfg, "auditor", override=llm_override or None)
                resumo = rodar_pipeline(
                    perfil=perfil,
                    regras=regras,
                    repo=repo,
                    redator=redator,
                    auditor=auditor,
                    fontes=fontes,
                    pasta_saida=contexto.saida_path,
                    max_rodadas=max(1, max_rodadas),
                    gerar_pdf=usar_pdf,
                    log_fn=_append_log,
                    notificador=contexto.notificador,
                )
                repo.registrar_execucao_fim(exec_id, resumo=resumo)
                with st.lock:
                    st.resumo = resumo
                    st.concluida = True
                    st.ultima_execucao = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            except Exception as exc:  # noqa: BLE001
                repo.registrar_execucao_fim(exec_id, erro=str(exc))
                with st.lock:
                    st.erro = str(exc)
                    st.logs.append(f"[{datetime.now().strftime('%H:%M:%S')}] ERRO: {exc}")
            finally:
                with st.lock:
                    st.rodando = False

        threading.Thread(target=_executar, daemon=True).start()

        if request.headers.get("hx-request"):
            return templates.TemplateResponse(
                request,
                "web/_pipeline_estado.html",
                {"request": request, "estado": st},
            )
        return _redirect("/pipeline")

    # ---------- Perfil ----------
    @app.get("/perfil", response_class=HTMLResponse)
    def perfil_pagina(request: Request):
        perfil, _, _ = _carregar_estado_configs(contexto)
        if perfil is None:
            perfil = Perfil(nome="", cidade="")
        return render(request, "web/perfil.html", pagina="perfil", perfil=perfil)

    @app.post("/perfil")
    def perfil_salvar(
        nome: str = Form(...),
        cidade: str = Form(...),
        telefone: str = Form(""),
        email: str = Form(""),
        linkedin: str = Form(""),
        portfolio: str = Form(""),
        objetivo_padrao: str = Form(""),
        resumo_padrao: str = Form(""),
        exp_cargo: list[str] = Form(default=[]),
        exp_empresa: list[str] = Form(default=[]),
        exp_local: list[str] = Form(default=[]),
        exp_periodo: list[str] = Form(default=[]),
        exp_atividades: list[str] = Form(default=[]),
        form_curso: list[str] = Form(default=[]),
        form_instituicao: list[str] = Form(default=[]),
        form_periodo: list[str] = Form(default=[]),
        comp_titulo: list[str] = Form(default=[]),
        comp_itens: list[str] = Form(default=[]),
        idioma_nome: list[str] = Form(default=[]),
        idioma_nivel: list[str] = Form(default=[]),
        certificados: str = Form(""),
        projetos_texto: str = Form(""),
        resp_chave: list[str] = Form(default=[]),
        resp_valor: list[str] = Form(default=[]),
    ):
        assert contexto.perfil_path is not None
        experiencias: list[Experiencia] = []
        for idx, cargo in enumerate(exp_cargo):
            empresa = exp_empresa[idx] if idx < len(exp_empresa) else ""
            periodo = exp_periodo[idx] if idx < len(exp_periodo) else ""
            if cargo.strip() and empresa.strip():
                ativs = _linhas_limpas(exp_atividades[idx] if idx < len(exp_atividades) else "")
                experiencias.append(
                    Experiencia(
                        cargo=cargo.strip(),
                        empresa=empresa.strip(),
                        local=(exp_local[idx] if idx < len(exp_local) else "").strip(),
                        periodo=periodo.strip() or "Atual",
                        atividades=ativs,
                    )
                )

        formacoes: list[Formacao] = []
        for idx, curso in enumerate(form_curso):
            inst = form_instituicao[idx] if idx < len(form_instituicao) else ""
            if curso.strip() and inst.strip():
                formacoes.append(
                    Formacao(
                        curso=curso.strip(),
                        instituicao=inst.strip(),
                        periodo=(form_periodo[idx] if idx < len(form_periodo) else "").strip(),
                    )
                )

        competencias: list[CompetenciaGrupo] = []
        for idx, titulo in enumerate(comp_titulo):
            bruto = comp_itens[idx] if idx < len(comp_itens) else ""
            itens = [p.strip() for p in bruto.replace("\n", ",").split(",") if p.strip()]
            if titulo.strip():
                competencias.append(CompetenciaGrupo(titulo=titulo.strip(), itens=itens))

        idiomas: list[Idioma] = []
        for idx, idm in enumerate(idioma_nome):
            niv = idioma_nivel[idx] if idx < len(idioma_nivel) else ""
            if idm.strip() and niv.strip():
                idiomas.append(Idioma(idioma=idm.strip(), nivel=niv.strip()))

        projetos: list[Projeto] = []
        for ln in _linhas_limpas(projetos_texto):
            if ":" in ln:
                p_nome, p_desc = ln.split(":", 1)
                projetos.append(Projeto(nome=p_nome.strip(), descricao=p_desc.strip()))
            else:
                projetos.append(Projeto(nome=ln, descricao=""))

        respostas: dict[str, str] = {}
        for idx, k in enumerate(resp_chave):
            v = resp_valor[idx] if idx < len(resp_valor) else ""
            if k.strip() and v.strip():
                respostas[k.strip()] = v.strip()

        perfil = Perfil(
            nome=nome.strip(),
            cidade=cidade.strip(),
            telefone=telefone.strip(),
            email=email.strip(),
            linkedin=linkedin.strip(),
            portfolio=portfolio.strip(),
            objetivo_padrao=objetivo_padrao.strip(),
            resumo_padrao=resumo_padrao.strip(),
            experiencias=experiencias,
            formacao=formacoes,
            competencias=competencias,
            projetos=projetos,
            certificados=_linhas_limpas(certificados),
            idiomas=idiomas,
            respostas_comuns=respostas,
        )
        salvar_perfil(perfil, contexto.perfil_path)
        return _redirect("/perfil", msg="Perfil salvo em perfil.yaml.", msg_tipo="ok")

    # ---------- Regras ----------
    @app.get("/regras", response_class=HTMLResponse)
    def regras_pagina(request: Request):
        _, regras, _ = _carregar_estado_configs(contexto)
        return render(request, "web/regras.html", pagina="regras", regras=regras)

    @app.post("/regras")
    def regras_salvar(
        cidades_aceitas: str = Form(""),
        modalidades_aceitas: list[str] = Form(default=[]),
        max_dias_publicacao: str = Form(""),
        limite_envios_dia: str = Form(""),
        empresas_bloqueadas: str = Form(""),
        tipos_vaga_excluidos: str = Form(""),
        area_nome: list[str] = Form(default=[]),
        area_palavras: list[str] = Form(default=[]),
        frases_proibidas: str = Form(""),
        frases_aprovadas: str = Form(""),
        tom: str = Form("formal, direto e natural"),
        tamanho_resumo_min: int = Form(80),
        tamanho_resumo_max: int = Form(900),
    ):
        assert contexto.regras_path is not None
        _, regras_atuais, _ = _carregar_estado_configs(contexto)
        areas: dict[str, list[str]] = {}
        for idx, nome in enumerate(area_nome):
            bruto = area_palavras[idx] if idx < len(area_palavras) else ""
            kws = [k.strip() for k in bruto.split(",") if k.strip()]
            if nome.strip() and kws:
                areas[nome.strip()] = kws

        regras = Regras(
            cidades_aceitas=_linhas_limpas(cidades_aceitas),
            modalidades_aceitas=modalidades_aceitas,
            areas=areas,
            empresas_bloqueadas=_linhas_limpas(empresas_bloqueadas),
            tipos_vaga_excluidos=_linhas_limpas(tipos_vaga_excluidos),
            frases_proibidas=_linhas_limpas(frases_proibidas),
            frases_aprovadas=_linhas_limpas(frases_aprovadas),
            tom=tom.strip() or "formal, direto e natural",
            max_dias_publicacao=int(max_dias_publicacao) if max_dias_publicacao.strip() else None,
            limite_envios_dia=int(limite_envios_dia) if limite_envios_dia.strip() else None,
            tamanho_resumo_min=tamanho_resumo_min,
            tamanho_resumo_max=tamanho_resumo_max,
            agendador=regras_atuais.agendador,
            fontes=regras_atuais.fontes,
            notificacoes=regras_atuais.notificacoes,
        )
        salvar_regras(regras, contexto.regras_path)
        return _redirect("/regras", msg="Regras salvas em regras.yaml.", msg_tipo="ok")

    # ---------- LLMs ----------
    @app.get("/llms", response_class=HTMLResponse)
    def llms_pagina(request: Request, editar: str = ""):
        _, _, llm_cfg = _carregar_estado_configs(contexto)
        provedores = []
        for nome, cfg in llm_cfg.provedores.items():
            precisa_chave = cfg.tipo in {"openai", "anthropic", "gemini"} and bool(cfg.api_key_env)
            env_ok = bool(cfg.api_key_env and os.environ.get(cfg.api_key_env, "").strip())
            provedores.append(
                {
                    "nome": nome,
                    "cfg": cfg,
                    "precisa_chave": precisa_chave,
                    "env_definida": env_ok,
                }
            )
        editando = llm_cfg.provedores.get(editar) if editar else None
        return render(
            request,
            "web/llms.html",
            pagina="llms",
            llm_cfg=llm_cfg,
            provedores=provedores,
            editando=editando,
        )

    @app.post("/llms/provedor")
    def llms_salvar_provedor(
        nome: str = Form(...),
        tipo: str = Form(...),
        modelo: str = Form(""),
        base_url: str = Form(""),
        api_key_env: str = Form(""),
        comando: str = Form(""),
        temperatura: float = Form(0.2),
        timeout: float = Form(60.0),
    ):
        assert contexto.llm_path is not None
        _, _, llm_cfg = _carregar_estado_configs(contexto)
        nome_limpo = nome.strip()
        if not nome_limpo:
            return _redirect("/llms", msg="Nome do provedor é obrigatório.", msg_tipo="err")
        try:
            env_limpo = _validar_api_key_env(api_key_env)
        except ValueError as exc:
            return _redirect("/llms", msg=str(exc), msg_tipo="err")

        cmd_lista = shlex.split(comando.strip()) if comando.strip() else None
        llm_cfg.provedores[nome_limpo] = ProvedorLLMConfig(
            nome=nome_limpo,
            tipo=tipo,  # type: ignore[arg-type]
            modelo=modelo.strip(),
            base_url=base_url.strip() or None,
            api_key_env=env_limpo,
            comando=cmd_lista,
            temperatura=temperatura,
            timeout=timeout,
        )
        salvar_llm_config(llm_cfg, contexto.llm_path)
        return _redirect("/llms", msg=f"Provedor '{nome_limpo}' salvo em llm.yaml.", msg_tipo="ok")

    @app.post("/llms/excluir/{nome}")
    def llms_excluir_provedor(nome: str):
        assert contexto.llm_path is not None
        _, _, llm_cfg = _carregar_estado_configs(contexto)
        llm_cfg.provedores.pop(nome, None)
        salvar_llm_config(llm_cfg, contexto.llm_path)
        return _redirect("/llms", msg=f"Provedor '{nome}' removido.", msg_tipo="ok")

    @app.post("/llms/papeis")
    def llms_salvar_papeis(
        redator: str = Form(...),
        auditor: str = Form(...),
        extrator: str = Form(""),
        max_tentativas: int = Form(3),
        backoff_inicial: float = Form(1.0),
    ):
        assert contexto.llm_path is not None
        _, _, llm_cfg = _carregar_estado_configs(contexto)
        parse_lista = lambda s: [p.strip() for p in s.split(",") if p.strip()]
        llm_cfg.papeis = PapeisLLM(
            redator=parse_lista(redator) or ["falso"],
            auditor=parse_lista(auditor) or ["falso"],
            extrator=parse_lista(extrator) or None,
        )
        llm_cfg.max_tentativas = max(1, max_tentativas)
        llm_cfg.backoff_inicial = max(0.0, backoff_inicial)
        salvar_llm_config(llm_cfg, contexto.llm_path)
        return _redirect("/llms", msg="Ordem de papéis atualizada em llm.yaml.", msg_tipo="ok")

    @app.post("/llms/testar/{nome}", response_class=HTMLResponse)
    def llms_testar_provedor(request: Request, nome: str):
        _, _, llm_cfg = _carregar_estado_configs(contexto)
        if nome == "falso":
            prov_cfg = ProvedorLLMConfig(nome="falso", tipo="falso", modelo="deterministico-local")
        elif nome in llm_cfg.provedores:
            prov_cfg = llm_cfg.provedores[nome]
        else:
            raise HTTPException(status_code=404, detail=f"Provedor '{nome}' não encontrado.")

        inicio = time.perf_counter()
        try:
            inst = criar_provedor(prov_cfg)
            resposta = inst.complete("Responda de forma curta.", "Teste de conexão AutoVagas.")
            duracao_ms = int((time.perf_counter() - inicio) * 1000)
            sucesso = bool(resposta and resposta.strip())
            detalhe = f"Conexão OK ({duracao_ms} ms)" if sucesso else "Resposta vazia"
        except Exception as exc:  # noqa: BLE001
            sucesso = False
            detalhe = f"Falha: {exc}"

        if request.headers.get("hx-request"):
            cls = "badge-ok" if sucesso else "badge-err"
            # Escapamento via Jinja2 para segurança
            return templates.TemplateResponse(
                request,
                "web/_teste_llm.html",
                {"request": request, "cls": cls, "detalhe": detalhe},
            )
        return _redirect("/llms", msg=f"{nome}: {detalhe}", msg_tipo="ok" if sucesso else "err")

    return app


def servir_app(
    pasta_base: Path = Path("."),
    port: int = 8765,
    abrir: bool = True,
    rede: bool = False,
    novo_token: bool = False,
) -> None:
    """Sobe o servidor web local em 127.0.0.1 (ou 0.0.0.0 com --rede e token obrigatório)."""
    host = "0.0.0.0" if rede else "127.0.0.1"
    token_hash = ""
    if rede:
        token_gerado, token_hash, criado = carregar_ou_criar_auth_rede(
            pasta_base,
            novo_token=novo_token,
        )
        print("AVISO: --rede ativo (0.0.0.0). Use somente em rede confiável ou via túnel (Tailscale/Cloudflare Tunnel).")
        if criado and token_gerado:
            print(f"Token de acesso em rede (mostrado apenas uma vez): {token_gerado}")
        else:
            print("Usando hash de token já salvo em dados/.rede_auth.json (use --novo-token para gerar outro).")

    ctx = AppContext(pasta_base=pasta_base, modo_rede=rede, rede_token_hash=token_hash)
    _, regras, _ = _carregar_estado_configs(ctx)
    bot_tg, notif_tg = criar_telegram_se_configurado(ctx.pasta_base)
    if notif_tg is not None:
        ctx.notificador = notif_tg
    agendador = AgendadorPipeline(pasta_base=ctx.pasta_base, notificador=ctx.notificador)
    if regras.agendador.ativo:
        agendador.iniciar_em_background()
    if bot_tg is not None:
        bot_tg.iniciar_em_background()
    fastapi_app = criar_app(ctx)
    url = f"http://127.0.0.1:{port}/"
    if abrir and not rede:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        uvicorn.run(fastapi_app, host=host, port=port, log_level="warning")
    finally:
        agendador.parar()
        if bot_tg is not None:
            bot_tg.parar()
