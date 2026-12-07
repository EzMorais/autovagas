"""Auditoria determinística e por LLM para impedir alucinações no currículo."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from autovagas.config import Perfil, Regras
from autovagas.curriculo import CurriculoGerado, gerar_conteudo_curriculo
from autovagas.llm.base import LLM
from autovagas.utils import extrair_json, normalizar_texto
from autovagas.vagas import Vaga

SYSTEM_AUDITOR = """Você é um auditor rigoroso de currículos.
Verifique se o texto gerado (objetivo, resumo e competências) contém qualquer informação,
experiência, empresa, ferramenta, formação ou número que NÃO conste no perfil do candidato,
ou se viola as regras informadas.
Responda SOMENTE com JSON válido no formato:
{
  "aprovado": true | false,
  "problemas": ["descrição objetiva do problema", ...],
  "texto_corrigido": null | {"objetivo": "...", "resumo": "...", "competencias": [["Grupo", "texto"]]}
}"""

_NUMEROS_RE = re.compile(r"\b\d+(?:[.,]\d+)?%?\b")
_SIGLA_RE = re.compile(r"\b[A-ZÁÉÍÓÚ]{2,}[A-Z0-9+.#/-]*\b")
_TERMO_TEC_RE = re.compile(r"\b(?:[A-Z][a-z]+[A-Z][A-Za-z0-9]*\b|[A-Za-z]+\.[A-Za-z0-9]+\b|[A-Za-z]+[+#]{1,2}(?!\w))")
_INICIO_FRASE_RE = re.compile(r"(?:^|[.!?:]\s+|\n)")

_STOPWORDS_PT = {
    "a", "o", "as", "os", "um", "uma", "uns", "umas", "de", "do", "da", "dos", "das",
    "em", "no", "na", "nos", "nas", "por", "para", "com", "sem", "sob", "sobre", "entre",
    "e", "ou", "mas", "que", "se", "como", "mais", "menos", "muito", "pouco", "todo",
    "toda", "todos", "todas", "seu", "sua", "seus", "suas", "meu", "minha", "este", "esta",
    "esse", "essa", "ao", "aos", "a", "as", "pelo", "pela", "pelos", "pelas", "nao", "sim",
    "atendimento", "atuacao", "area", "vaga", "empresa", "equipe", "processos", "rotinas",
    "gestao", "experiencia", "conhecimento", "conhecimentos", "habilidades", "profissional",
    "foco", "organizacao", "analise", "dados", "resultados", "melhoria", "continua",
    "suporte", "operacoes", "administrativo", "administrativa", "controle", "desenvolvimento",
    "trabalho", "cliente", "clientes", "qualidade", "planejamento", "execucao", "projetos",
    "relatorios", "indicadores", "sistemas", "ferramentas", "comunicacao", "colaboracao",
    "objetivo", "resumo", "competencias", "competencias", "geral", "gerais", "nivel",
}


@dataclass
class ResultadoAuditoria:
    """Resultado consolidado da auditoria determinística e via LLM."""

    aprovado: bool
    conteudo: CurriculoGerado
    problemas: list[str] = field(default_factory=list)
    rodadas: int = 1
    problemas_regras: list[str] = field(default_factory=list)
    problemas_llm: list[str] = field(default_factory=list)


def _texto_autorizado(perfil: Perfil, regras: Regras) -> str:
    aprovadas = " ".join(regras.frases_aprovadas)
    return f"{perfil.texto_completo()}\n{aprovadas}"


def _tokens_normalizados(texto: str) -> set[str]:
    return set(re.findall(r"[a-z0-9+#.]{2,}", normalizar_texto(texto)))


def _extrair_palavras_meio_frase(texto: str) -> set[str]:
    """Captura palavras capitalizadas que não iniciam frase nem seguem pontuação."""
    encontradas: set[str] = set()
    for linha in texto.splitlines():
        partes = re.split(r"(?<=[.!?:])\s+", linha.strip())
        for parte in partes:
            palavras = re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9+#.-]+", parte)
            for idx, palavra in enumerate(palavras):
                if idx == 0:
                    continue
                limpa = palavra.strip(".,;:()[]{}\"'")
                if len(limpa) >= 2 and limpa[0].isupper():
                    encontradas.add(limpa)
    return encontradas


def auditar_deterministico(
    conteudo: CurriculoGerado,
    perfil: Perfil,
    regras: Regras,
    vaga: Vaga | None = None,
) -> list[str]:
    """Executa checagens determinísticas sobre o texto gerado pelo redator."""
    problemas: list[str] = []
    texto_gerado = conteudo.texto_completo()
    texto_gerado_norm = normalizar_texto(texto_gerado)
    autorizado = _texto_autorizado(perfil, regras)
    autorizado_norm = normalizar_texto(autorizado)
    tokens_perfil = _tokens_normalizados(autorizado)

    # 1. Tamanho do resumo
    tam_resumo = len(conteudo.resumo.strip())
    if tam_resumo < regras.tamanho_resumo_min:
        problemas.append(
            f"Resumo muito curto ({tam_resumo} caracteres; mínimo {regras.tamanho_resumo_min})."
        )
    if tam_resumo > regras.tamanho_resumo_max:
        problemas.append(
            f"Resumo excede o limite ({tam_resumo} caracteres; máximo {regras.tamanho_resumo_max})."
        )

    # 2. Frases proibidas
    for frase in regras.frases_proibidas:
        frase_norm = normalizar_texto(frase)
        if frase_norm and frase_norm in texto_gerado_norm:
            problemas.append(f"Uso de frase proibida: '{frase}'.")

    # 3. Números não presentes no perfil
    numeros_perfil = set(_NUMEROS_RE.findall(autorizado))
    for num in _NUMEROS_RE.findall(texto_gerado):
        num_base = num.rstrip("%")
        if num not in numeros_perfil and num_base not in numeros_perfil:
            problemas.append(f"Número '{num}' não encontrado no perfil do candidato.")

    # 4. Siglas e termos técnicos (CamelCase, Node.js, C#, etc.) ausentes do perfil
    suspeitos: set[str] = set()
    suspeitos.update(_SIGLA_RE.findall(texto_gerado))
    suspeitos.update(_TERMO_TEC_RE.findall(texto_gerado))
    suspeitos.update(_extrair_palavras_meio_frase(texto_gerado))

    # Se conhecermos a vaga, também verificamos termos específicos da vaga que tenham vazado
    if vaga is not None:
        vaga_tokens = re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9+#.]{2,}", f"{vaga.empresa} {vaga.titulo} {vaga.descricao}")
        for tok in vaga_tokens:
            tok_norm = normalizar_texto(tok)
            if tok_norm in _STOPWORDS_PT:
                continue
            if tok_norm not in tokens_perfil and re.search(
                rf"(?<![a-z0-9]){re.escape(tok_norm)}(?![a-z0-9+#])",
                texto_gerado_norm,
            ):
                # Só marca se também parecer nome próprio, sigla ou termo técnico/não-comum
                if tok[0].isupper() or any(c.isdigit() or c in "+#." for c in tok):
                    suspeitos.add(tok)

    vistos: set[str] = set()
    for termo in sorted(suspeitos):
        termo_norm = normalizar_texto(termo)
        if not termo_norm or termo_norm in _STOPWORDS_PT or termo_norm in vistos:
            continue
        vistos.add(termo_norm)
        if termo_norm not in tokens_perfil and termo_norm not in autorizado_norm:
            problemas.append(f"Termo/ferramenta/empresa '{termo}' não encontrado no perfil.")

    return problemas


def auditar_com_llm(
    conteudo: CurriculoGerado,
    perfil: Perfil,
    regras: Regras,
    llm: LLM,
) -> tuple[bool, list[str], CurriculoGerado | None]:
    """Chama o LLM auditor para comparar o currículo gerado contra o perfil."""
    prompt = "\n".join(
        [
            "=== PERFIL VERIFICÁVEL ===",
            perfil.texto_completo(),
            "",
            f"Frases proibidas: {', '.join(regras.frases_proibidas) or 'nenhuma'}",
            "",
            "=== TEXTO GERADO PARA AUDITORIA ===",
            conteudo.model_dump_json(indent=2),
        ]
    )
    resposta = llm.complete(SYSTEM_AUDITOR, prompt)
    dados = extrair_json(resposta)
    if not isinstance(dados, dict):
        return False, ["Resposta do auditor LLM não é um objeto JSON válido."], None

    aprovado = bool(dados.get("aprovado", False))
    problemas = [str(p) for p in (dados.get("problemas") or []) if str(p).strip()]
    corrigido_raw = dados.get("texto_corrigido")
    corrigido: CurriculoGerado | None = None
    if isinstance(corrigido_raw, dict):
        try:
            corrigido = CurriculoGerado.model_validate(corrigido_raw)
        except Exception:  # noqa: BLE001
            corrigido = None

    if not aprovado and not problemas:
        problemas = ["Auditor LLM reprovou o conteúdo sem detalhar os problemas."]
    return aprovado, problemas, corrigido


def gerar_e_auditar_curriculo(
    perfil: Perfil,
    vaga: Vaga,
    regras: Regras,
    redator: LLM,
    auditor: LLM,
    max_rodadas: int = 2,
) -> ResultadoAuditoria:
    """Executa geração + auditoria determinística + auditoria por LLM até aprovação ou limite."""
    max_rodadas = max(1, max_rodadas)
    problemas_pendentes: list[str] = []
    problemas_det_ult: list[str] = []
    problemas_llm_ult: list[str] = []
    conteudo_atual: CurriculoGerado | None = None

    for rodada in range(1, max_rodadas + 1):
        conteudo_atual = gerar_conteudo_curriculo(
            perfil=perfil,
            vaga=vaga,
            regras=regras,
            llm=redator,
            problemas_anteriores=problemas_pendentes or None,
        )

        problemas_det = auditar_deterministico(conteudo_atual, perfil, regras, vaga=vaga)
        aprovado_llm, problemas_llm, corrigido = auditar_com_llm(conteudo_atual, perfil, regras, auditor)

        # Se o auditor propôs uma versão corrigida, validamos ela deterministicamente
        if corrigido is not None and (problemas_det or not aprovado_llm):
            det_corrigido = auditar_deterministico(corrigido, perfil, regras, vaga=vaga)
            if not det_corrigido:
                return ResultadoAuditoria(
                    aprovado=True,
                    conteudo=corrigido,
                    problemas=[],
                    rodadas=rodada,
                    problemas_regras=[],
                    problemas_llm=[],
                )
            conteudo_atual = corrigido
            problemas_det = det_corrigido

        problemas_det_ult = list(problemas_det)
        problemas_llm_ult = list(problemas_llm)
        todos_problemas = list(dict.fromkeys([*problemas_det, *problemas_llm]))
        if not todos_problemas and aprovado_llm:
            return ResultadoAuditoria(
                aprovado=True,
                conteudo=conteudo_atual,
                problemas=[],
                rodadas=rodada,
                problemas_regras=[],
                problemas_llm=[],
            )
        problemas_pendentes = todos_problemas

    assert conteudo_atual is not None
    return ResultadoAuditoria(
        aprovado=False,
        conteudo=conteudo_atual,
        problemas=problemas_pendentes,
        rodadas=max_rodadas,
        problemas_regras=problemas_det_ult,
        problemas_llm=problemas_llm_ult,
    )
