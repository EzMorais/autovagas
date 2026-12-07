"""Geração de conteúdo personalizado do currículo e renderização HTML/PDF."""

from __future__ import annotations

from functools import lru_cache
import importlib.resources
import warnings
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from pydantic import BaseModel, Field, field_validator

from autovagas.config import Perfil, Regras
from autovagas.llm.base import LLM
from autovagas.utils import extrair_json, slugificar
from autovagas.vagas import Vaga


class CurriculoGerado(BaseModel):
    """Conteúdo estruturado gerado pelo redator para uma vaga específica."""

    objetivo: str
    resumo: str
    competencias: list[tuple[str, str]] = Field(default_factory=list)

    @field_validator("competencias", mode="before")
    @classmethod
    def _normalizar_competencias(cls, valor: list) -> list[tuple[str, str]]:
        resultado: list[tuple[str, str]] = []
        for item in valor or []:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                resultado.append((str(item[0]).strip(), str(item[1]).strip()))
            elif isinstance(item, dict):
                titulo = str(item.get("titulo") or "Competências").strip()
                texto = str(item.get("texto") or "").strip()
                if texto:
                    resultado.append((titulo, texto))
        return resultado

    def texto_completo(self) -> str:
        """Retorna todo o texto gerado concatenado para inspeção."""
        linhas = [self.objetivo, self.resumo]
        for titulo, texto in self.competencias:
            linhas.append(f"{titulo}: {texto}")
        return "\n".join(linhas)


SYSTEM_REDATOR = """Você é um redator profissional de currículos.
Sua tarefa é adaptar Objetivo, Resumo e Competências para a vaga informada usando EXCLUSIVAMENTE fatos presentes no perfil do candidato.
Regras obrigatórias:
1. NUNCA invente experiências, empresas, cargos, cursos, ferramentas, números ou métricas que não existam no perfil.
2. Mantenha tom formal, claro e natural.
3. Use as frases aprovadas quando fizer sentido e NUNCA utilize frases proibidas.
4. Responda SOMENTE com um objeto JSON válido no formato:
{
  "objetivo": "string",
  "resumo": "string",
  "competencias": [["Grupo", "itens presentes no perfil"], ...]
}"""


def _montar_prompt_redator(
    perfil: Perfil,
    vaga: Vaga,
    regras: Regras,
    problemas_anteriores: list[str] | None = None,
) -> str:
    competencias_txt = "\n".join(
        f"- {c.titulo}: {', '.join(c.itens)}" for c in perfil.competencias
    )
    experiencias_txt = "\n".join(
        f"- {e.cargo} em {e.empresa} ({e.periodo}): {'; '.join(e.atividades)}"
        for e in perfil.experiencias
    )
    partes = [
        f"Tom desejado: {regras.tom}",
        f"Tamanho do resumo: entre {regras.tamanho_resumo_min} e {regras.tamanho_resumo_max} caracteres.",
        f"Frases aprovadas: {', '.join(regras.frases_aprovadas) or 'nenhuma'}",
        f"Frases proibidas (nunca usar): {', '.join(regras.frases_proibidas) or 'nenhuma'}",
        "",
        "=== PERFIL DO CANDIDATO (ÚNICA FONTE DE FATOS) ===",
        f"Nome: {perfil.nome}",
        f"Cidade: {perfil.cidade}",
        f"Objetivo padrão: {perfil.objetivo_padrao}",
        f"Resumo padrão: {perfil.resumo_padrao}",
        f"Competências do perfil:\n{competencias_txt}",
        f"Experiências do perfil:\n{experiencias_txt}",
        "",
        "=== VAGA ALVO ===",
        f"Empresa: {vaga.empresa}",
        f"Título da vaga: {vaga.titulo}",
        f"Cidade/Modalidade: {vaga.cidade} ({vaga.modalidade})",
        f"Descrição da vaga:\n{vaga.descricao[:2000]}",
    ]
    if problemas_anteriores:
        partes.extend(
            [
                "",
                "=== CORREÇÕES OBRIGATÓRIAS DA RODADA ANTERIOR ===",
                *[f"- {p}" for p in problemas_anteriores],
            ]
        )
    return "\n".join(partes)


def gerar_conteudo_curriculo(
    perfil: Perfil,
    vaga: Vaga,
    regras: Regras,
    llm: LLM,
    problemas_anteriores: list[str] | None = None,
) -> CurriculoGerado:
    """Solicita ao LLM redator o JSON adaptado para a vaga."""
    prompt = _montar_prompt_redator(perfil, vaga, regras, problemas_anteriores)
    resposta = llm.complete(SYSTEM_REDATOR, prompt)
    dados = extrair_json(resposta)
    if not isinstance(dados, dict):
        raise ValueError("Resposta do redator não é um objeto JSON.")
    return CurriculoGerado.model_validate(dados)


def _diretorio_templates() -> Path:
    return Path(str(importlib.resources.files("autovagas").joinpath("templates")))


@lru_cache(maxsize=1)
def _jinja_env_curriculo() -> Environment:
    return Environment(
        loader=FileSystemLoader(str(_diretorio_templates())),
        autoescape=select_autoescape(["html"]),
    )


def renderizar_html(
    perfil: Perfil,
    conteudo: CurriculoGerado,
    destino_html: Path,
) -> Path:
    """Renderiza o currículo HTML limpo de 1 página a partir do template Jinja2."""
    destino_html.parent.mkdir(parents=True, exist_ok=True)
    html_txt = _jinja_env_curriculo().get_template("curriculo.html").render(
        perfil=perfil,
        conteudo=conteudo,
    )
    destino_html.write_text(html_txt, encoding="utf-8")
    return destino_html


def gerar_pdf_playwright(caminho_html: Path, caminho_pdf: Path) -> tuple[Path | None, str | None]:
    """Tenta gerar PDF via Playwright Chromium; se indisponível, mantém HTML e retorna aviso."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        aviso = (
            "Playwright não instalado (instale com `pip install autovagas[pdf]` e "
            "`playwright install chromium`). Currículo salvo apenas em HTML."
        )
        warnings.warn(aviso, stacklevel=2)
        return None, aviso

    caminho_pdf.parent.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(caminho_html.resolve().as_uri(), wait_until="load")
            page.pdf(path=str(caminho_pdf), format="A4", print_background=True)
            browser.close()
        return caminho_pdf, None
    except Exception as exc:  # noqa: BLE001
        aviso = f"Não foi possível gerar PDF via Playwright ({exc}). Currículo mantido em HTML."
        warnings.warn(aviso, stacklevel=2)
        return None, aviso


def exportar_curriculo(
    perfil: Perfil,
    vaga: Vaga,
    conteudo: CurriculoGerado,
    pasta_saida: Path = Path("saida"),
    gerar_pdf: bool = True,
) -> tuple[Path, Path | None, str | None]:
    """Salva HTML e tenta gerar PDF na pasta de saída."""
    id_part = f"{vaga.id}-" if vaga.id is not None else ""
    base_nome = f"curriculo-{id_part}{slugificar(vaga.empresa)}-{slugificar(vaga.titulo)}"
    caminho_html = pasta_saida / f"{base_nome}.html"
    caminho_pdf = pasta_saida / f"{base_nome}.pdf"

    renderizar_html(perfil, conteudo, caminho_html)
    if not gerar_pdf:
        return caminho_html, None, None
    pdf_gerado, aviso = gerar_pdf_playwright(caminho_html, caminho_pdf)
    return caminho_html, pdf_gerado, aviso
