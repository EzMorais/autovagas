"""Modelo de vaga e extração estruturada via LLM."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from autovagas.llm.base import LLM
from autovagas.utils import extrair_json, normalizar_texto, parsear_data

StatusVaga = Literal[
    "NOVA",
    "PRONTA",
    "ENVIADA",
    "ENTREVISTA",
    "PENDENTE",
    "PENDENTE_REVISAO",
    "RECUSADA",
    "PULADA",
]

STATUS_VALIDOS: tuple[str, ...] = (
    "NOVA",
    "PRONTA",
    "ENVIADA",
    "ENTREVISTA",
    "PENDENTE",
    "PENDENTE_REVISAO",
    "RECUSADA",
    "PULADA",
)


class Vaga(BaseModel):
    """Representação normalizada de uma vaga de emprego."""

    id: int | None = None
    empresa: str
    titulo: str
    cidade: str = ""
    modalidade: str = ""
    link: str = ""
    fonte: str = "manual"
    descricao: str = ""
    data_publicacao: date | None = None
    status: str = "NOVA"
    observacao: str = ""
    curriculo_html: str = ""
    curriculo_pdf: str = ""
    curriculo_json: str = ""
    auditoria_json: str = ""
    criado_em: str = ""
    atualizado_em: str = ""

    @field_validator("modalidade", mode="before")
    @classmethod
    def _normalizar_modalidade(cls, valor: str | None) -> str:
        if not valor:
            return ""
        norm = normalizar_texto(str(valor))
        if "remot" in norm or "home office" in norm:
            return "remoto"
        if "hibrid" in norm:
            return "hibrido"
        if "presenc" in norm:
            return "presencial"
        return norm

    @field_validator("data_publicacao", mode="before")
    @classmethod
    def _converter_data(cls, valor: str | date | None) -> date | None:
        return parsear_data(valor)

    @field_validator("status", mode="before")
    @classmethod
    def _normalizar_status(cls, valor: str | None) -> str:
        if not valor:
            return "NOVA"
        up = str(valor).strip().upper()
        return up if up in STATUS_VALIDOS else "NOVA"


SYSTEM_EXTRATOR = """Você é um extrator estruturado de anúncios de vagas.
Extraia os campos da vaga a partir do texto informado e responda SOMENTE com um objeto JSON válido com as chaves:
- "empresa": string
- "titulo": string
- "cidade": string (ex.: "Cidade Exemplo/UF" ou "Remoto")
- "modalidade": "presencial" | "hibrido" | "remoto" | ""
- "descricao": resumo fiel das responsabilidades e requisitos do anúncio
- "data_publicacao": string no formato "YYYY-MM-DD" ou "" se não houver data no texto.
Não invente informações que não estejam no texto."""


def extrair_vaga_texto(
    texto: str,
    llm: LLM,
    url: str = "",
    fonte: str = "manual",
) -> Vaga:
    """Usa o LLM configurado para estruturar um anúncio de vaga em texto livre."""
    if not texto.strip():
        raise ValueError("Texto do anúncio está vazio.")

    prompt_user = f"URL do anúncio: {url or 'não informada'}\n\nTexto do anúncio:\n{texto.strip()}"
    resposta = llm.complete(SYSTEM_EXTRATOR, prompt_user)
    dados = extrair_json(resposta)
    if not isinstance(dados, dict):
        raise ValueError("Resposta do extrator não é um objeto JSON.")

    return Vaga(
        empresa=str(dados.get("empresa") or "Não informada").strip(),
        titulo=str(dados.get("titulo") or "Vaga sem título").strip(),
        cidade=str(dados.get("cidade") or "").strip(),
        modalidade=str(dados.get("modalidade") or "").strip(),
        link=url.strip(),
        fonte=fonte,
        descricao=str(dados.get("descricao") or texto.strip()).strip(),
        data_publicacao=dados.get("data_publicacao") or None,
        status="NOVA",
    )
