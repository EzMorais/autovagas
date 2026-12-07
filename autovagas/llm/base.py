"""Interface base, retry com backoff, fallback e LLM falso para testes."""

from __future__ import annotations

import json
import re
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence


class LLMError(RuntimeError):
    """Erro genérico na chamada de um provedor de LLM."""

    def __init__(self, mensagem: str, *, retryable: bool = True) -> None:
        super().__init__(mensagem)
        self.retryable = retryable


class LLMRateLimitError(LLMError):
    """Erro específico de limite de requisições ou cota (HTTP 429)."""


def validar_resposta_http(resp, nome: str) -> None:
    """Lança LLMRateLimitError (429), LLMError não-repetível (4xx!=429) ou repetível (5xx)."""
    if resp.status_code == 429:
        raise LLMRateLimitError(f"Limite atingido (429) em {nome}: {resp.text[:200]}")
    if 400 <= resp.status_code < 500:
        raise LLMError(
            f"HTTP {resp.status_code} em {nome}: {resp.text[:300]}",
            retryable=False,
        )
    if resp.status_code >= 500:
        raise LLMError(
            f"HTTP {resp.status_code} em {nome}: {resp.text[:300]}",
            retryable=True,
        )


class LLM(ABC):
    """Interface mínima para qualquer provedor de LLM."""

    nome: str = "llm"

    @abstractmethod
    def complete(self, system: str, user: str) -> str:
        """Executa uma completude textual dados os prompts de sistema e usuário."""


class RetryFallbackLLM(LLM):
    """Encapsula uma lista de LLMs com retry com backoff exponencial e fallback."""

    def __init__(
        self,
        provedores: Sequence[LLM],
        max_tentativas: int = 3,
        backoff_inicial: float = 1.0,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if not provedores:
            raise ValueError("RetryFallbackLLM exige ao menos um provedor.")
        self.provedores = list(provedores)
        self.max_tentativas = max(1, max_tentativas)
        self.backoff_inicial = max(0.0, backoff_inicial)
        self.sleep_fn = sleep_fn
        self.nome = " -> ".join(getattr(p, "nome", type(p).__name__) for p in self.provedores)

    def complete(self, system: str, user: str) -> str:
        erros: list[str] = []
        for provedor in self.provedores:
            nome_prov = getattr(provedor, "nome", type(provedor).__name__)
            for tentativa in range(1, self.max_tentativas + 1):
                try:
                    resposta = provedor.complete(system, user)
                    if not resposta or not resposta.strip():
                        raise LLMError(f"Resposta vazia do provedor '{nome_prov}'.")
                    return resposta
                except Exception as exc:  # noqa: BLE001
                    erros.append(f"{nome_prov} (tentativa {tentativa}): {exc}")
                    if not getattr(exc, "retryable", True):
                        break
                    if tentativa < self.max_tentativas and self.backoff_inicial > 0:
                        atraso = self.backoff_inicial * (2 ** (tentativa - 1))
                        self.sleep_fn(atraso)
        raise LLMError("Todos os provedores de LLM falharam: " + " | ".join(erros))


class FakeLLM(LLM):
    """LLM determinístico local para testes automatizados e execução sem rede (--llm falso)."""

    nome = "falso"

    def complete(self, system: str, user: str) -> str:
        sys_lower = system.lower()
        user_lower = user.lower()

        # 1. Auditoria
        if "auditor" in sys_lower or "verifique se o texto" in sys_lower:
            return json.dumps(
                {
                    "aprovado": True,
                    "problemas": [],
                    "texto_corrigido": None,
                },
                ensure_ascii=False,
            )

        # 2. Extração de vaga a partir de anúncio bruto
        if "extraia" in sys_lower or "campos da vaga" in sys_lower or "anúncio" in sys_lower:
            return self._extrair_vaga_falso(user)

        # 3. Redator de currículo usando estritamente o perfil recebido no prompt
        return self._gerar_curriculo_falso(user, user_lower)

    def _extrair_vaga_falso(self, user: str) -> str:
        linhas = [ln.strip() for ln in user.splitlines() if ln.strip()]
        titulo = "Analista de Operações"
        empresa = "Empresa Alfa"
        cidade = "Cidade Exemplo/UF"
        modalidade = "hibrido"
        data_pub = ""

        for ln in linhas:
            low = ln.lower()
            if low.startswith("empresa:"):
                empresa = ln.split(":", 1)[1].strip() or empresa
            elif low.startswith("vaga:") or low.startswith("título:") or low.startswith("titulo:"):
                titulo = ln.split(":", 1)[1].strip() or titulo
            elif low.startswith("cidade:") or low.startswith("local:"):
                cidade = ln.split(":", 1)[1].strip() or cidade
            elif low.startswith("modalidade:"):
                mod = ln.split(":", 1)[1].strip().lower()
                if "remoto" in mod:
                    modalidade = "remoto"
                elif "presencial" in mod:
                    modalidade = "presencial"
                else:
                    modalidade = "hibrido"
            elif low.startswith("publicada em:") or low.startswith("data:"):
                data_pub = ln.split(":", 1)[1].strip()

        if not data_pub:
            m_data = re.search(r"(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})", user)
            if m_data:
                data_pub = m_data.group(1)

        if "remoto" in user.lower() and "modalidade:" not in user.lower():
            modalidade = "remoto"
        elif "presencial" in user.lower() and "modalidade:" not in user.lower():
            modalidade = "presencial"

        return json.dumps(
            {
                "empresa": empresa,
                "titulo": titulo,
                "cidade": cidade,
                "modalidade": modalidade,
                "descricao": user.strip()[:1200],
                "data_publicacao": data_pub,
            },
            ensure_ascii=False,
        )

    def _gerar_curriculo_falso(self, user: str, user_lower: str) -> str:
        # Extrai objetivo padrão, resumo padrão e competências diretamente do prompt do perfil
        objetivo = "Atuação na área de operações e processos"
        resumo = (
            "Profissional com experiência prática em operações, análise de dados e melhoria "
            "contínua de processos, com foco em organização e entrega consistente."
        )
        competencias: list[list[str]] = []

        m_obj = re.search(r"Objetivo padrão:\s*(.+)", user)
        if m_obj and m_obj.group(1).strip():
            objetivo = m_obj.group(1).strip()

        m_res = re.search(r"Resumo padrão:\s*(.+)", user)
        if m_res and len(m_res.group(1).strip()) >= 80:
            resumo = m_res.group(1).strip()

        # Captura linhas "- Título: item1, item2" dentro da seção Competências do perfil
        m_comp_sec = re.search(r"Competências do perfil:\s*([\s\S]*?)(?:\n[A-ZÁÉÍÓÚ].*:|\Z)", user)
        if m_comp_sec:
            for ln in m_comp_sec.group(1).splitlines():
                ln = ln.strip()
                if ln.startswith("- ") and ":" in ln:
                    titulo_c, resto = ln[2:].split(":", 1)
                    if titulo_c.strip() and resto.strip():
                        competencias.append([titulo_c.strip(), resto.strip()])

        if not competencias:
            competencias = [["Competências gerais", "Organização operacional e análise de indicadores"]]

        # Se houver título da vaga no prompt e ele for simples, mantém objetivo fiel ao perfil
        if "título da vaga:" in user_lower and m_obj and m_obj.group(1).strip():
            objetivo = m_obj.group(1).strip()

        return json.dumps(
            {
                "objetivo": objetivo,
                "resumo": resumo,
                "competencias": competencias,
            },
            ensure_ascii=False,
        )
