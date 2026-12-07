"""Orquestração da pipeline e interface de envio manual/plugável."""

from __future__ import annotations

import json
import platform
import re
import subprocess
import webbrowser
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from autovagas.auditoria import gerar_e_auditar_curriculo
from autovagas.config import Perfil, Regras
from autovagas.curriculo import exportar_curriculo
from autovagas.db import RepositorioVagas
from autovagas.filtro import filtrar_vaga
from autovagas.fontes.base import Fonte
from autovagas.llm.base import LLM, LLMError
from autovagas.notificacoes import EventoNotificacao, Notificador
from autovagas.utils import normalizar_texto
from autovagas.vagas import Vaga

_BLOQUEIOS_ENVIO: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bcaptcha\b|recaptcha|turnstile|hcaptcha"), "Exige resolução manual de CAPTCHA."),
    (re.compile(r"teste de personalidade|perfil comportamental|fit cultural obrigatorio"), "Exige teste de personalidade/comportamental manual."),
    (re.compile(r"criar senha|cadastro com senha|cadastre uma senha"), "Exige criação de conta/senha pelo usuário."),
    (re.compile(r"taxa de inscricao|plano pago|recurso pago|assinatura paga"), "Envolve recurso pago ou taxa de inscrição."),
]


def detectar_bloqueio_envio(vaga: Vaga) -> str | None:
    """Identifica situações que nunca devem ser automatizadas (captcha, senha, testes, pagos)."""
    texto = normalizar_texto(f"{vaga.titulo} {vaga.descricao} {vaga.observacao}")
    for padrao, motivo in _BLOQUEIOS_ENVIO:
        if padrao.search(texto):
            return motivo
    return None


@dataclass
class ResultadoEnvio:
    """Resultado retornado por um Enviador."""

    sucesso: bool
    status_sugerido: str
    mensagem: str
    caminho_copiado: str = ""


class Enviador(ABC):
    """Interface plugável para envio (manual ou integradores futuros permitidos)."""

    @abstractmethod
    def enviar(
        self,
        vaga: Vaga,
        caminho_pdf: Path | None = None,
        caminho_html: Path | None = None,
    ) -> ResultadoEnvio:
        """Executa ou auxilia o envio da candidatura para a vaga."""


def copiar_para_clipboard(texto: str) -> bool:
    """Copia uma string para a área de transferência do sistema operacional, se disponível."""
    if not texto:
        return False
    sistema = platform.system()
    comandos: list[list[str]] = []
    if sistema == "Windows":
        comandos = [["clip"]]
    elif sistema == "Darwin":
        comandos = [["pbcopy"]]
    else:
        comandos = [["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]]

    for cmd in comandos:
        try:
            subprocess.run(cmd, input=texto, text=True, check=True, capture_output=True)
            return True
        except Exception:  # noqa: BLE001
            continue
    return False


class EnviadorManual(Enviador):
    """Enviador seguro: abre o link da vaga e copia o caminho do currículo para envio manual."""

    def __init__(self, abrir_navegador: bool = True, copiar_caminho: bool = True) -> None:
        self.abrir_navegador = abrir_navegador
        self.copiar_caminho = copiar_caminho

    def enviar(
        self,
        vaga: Vaga,
        caminho_pdf: Path | None = None,
        caminho_html: Path | None = None,
    ) -> ResultadoEnvio:
        bloqueio = detectar_bloqueio_envio(vaga)
        if bloqueio:
            return ResultadoEnvio(
                sucesso=False,
                status_sugerido="PENDENTE",
                mensagem=f"Envio manual pendente: {bloqueio}",
            )

        alvo = caminho_pdf or caminho_html
        caminho_str = str(alvo.resolve()) if alvo and alvo.exists() else (str(alvo) if alvo else "")

        if self.abrir_navegador and vaga.link:
            webbrowser.open(vaga.link)

        copiado = False
        if self.copiar_caminho and caminho_str:
            copiado = copiar_para_clipboard(caminho_str)

        detalhe_clip = " (caminho copiado para a área de transferência)" if copiado else ""
        return ResultadoEnvio(
            sucesso=True,
            status_sugerido="PRONTA",
            mensagem=f"Pronto para envio manual{detalhe_clip}: {caminho_str or 'sem arquivo anexado'}",
            caminho_copiado=caminho_str,
        )


@dataclass
class ResumoPipeline:
    """Contadores e avisos produzidos por uma execução de `autovagas rodar`."""

    buscadas: int = 0
    novas_salvas: int = 0
    puladas: int = 0
    prontas: int = 0
    pendentes_revisao: int = 0
    pendentes: int = 0
    avisos: list[str] = field(default_factory=list)


def rodar_pipeline(
    perfil: Perfil,
    regras: Regras,
    repo: RepositorioVagas,
    redator: LLM,
    auditor: LLM,
    fontes: list[Fonte] | None = None,
    pasta_saida: Path = Path("saida"),
    max_rodadas: int = 2,
    gerar_pdf: bool = True,
    log_fn: Callable[[str], None] | None = None,
    notificador: Notificador | None = None,
) -> ResumoPipeline:
    """Executa buscar -> filtrar -> gerar -> auditar -> marcar PRONTA/PENDENTE_REVISAO/PULADA."""
    resumo = ResumoPipeline()

    def _log(msg: str) -> None:
        if log_fn is not None:
            log_fn(msg)

    def _notificar(tipo: str, titulo: str, mensagem: str, vaga_id: int | None = None) -> None:
        if notificador is None:
            return
        if tipo == "vaga_pronta" and not regras.notificacoes.notificar_vaga_pronta:
            return
        if tipo == "pendencia" and not regras.notificacoes.notificar_pendencia:
            return
        if tipo == "erro_llm" and not regras.notificacoes.notificar_erro_llm:
            return
        try:
            notificador.notificar(
                EventoNotificacao(
                    tipo=tipo,  # type: ignore[arg-type]
                    titulo=titulo,
                    mensagem=mensagem,
                    vaga_id=vaga_id,
                )
            )
        except Exception as exc:  # noqa: BLE001
            _log(f"  Aviso notificação: {exc}")

    # 1. Buscar vagas em fontes configuradas
    for fonte in fontes or []:
        _log(f"Buscando vagas na fonte '{fonte.nome}'...")
        encontradas = fonte.buscar(regras)
        resumo.buscadas += len(encontradas)
        novas_fonte = 0
        for vaga in encontradas:
            if repo.existe_duplicata(vaga):
                continue
            repo.adicionar(vaga)
            resumo.novas_salvas += 1
            novas_fonte += 1
        _log(f"Fonte '{fonte.nome}': {len(encontradas)} encontrada(s), {novas_fonte} nova(s).")

    # 2. Processar todas as vagas com status NOVA
    pendentes_processar = list(reversed(repo.listar(status="NOVA")))
    _log(f"Vagas com status NOVA para processar: {len(pendentes_processar)}.")
    envios_hoje = repo.contar_envios_hoje()

    for vaga in pendentes_processar:
        assert vaga.id is not None

        if regras.limite_envios_dia is not None and envios_hoje >= regras.limite_envios_dia:
            msg_lim = f"Limite diário de {regras.limite_envios_dia} envios/preparos atingido."
            resumo.avisos.append(msg_lim)
            _log(msg_lim)
            break

        _log(f"Processando vaga #{vaga.id}: {vaga.empresa} – {vaga.titulo}...")

        # Filtragem pelas regras (sem marcar duplicata contra si mesmo porque vaga.id está preenchido)
        resultado_filtro = filtrar_vaga(vaga, regras, repo=repo)
        if not resultado_filtro.aceita:
            repo.atualizar_status(vaga.id, "PULADA", observacao=resultado_filtro.motivo)
            resumo.puladas += 1
            _log(f"  -> PULADA: {resultado_filtro.motivo}")
            continue

        # Bloqueios éticos/técnicos (captcha, testes de personalidade, criação de senha, pagos)
        bloqueio = detectar_bloqueio_envio(vaga)
        if bloqueio:
            repo.atualizar_status(vaga.id, "PENDENTE", observacao=bloqueio)
            resumo.pendentes += 1
            _log(f"  -> PENDENTE: {bloqueio}")
            _notificar(
                "pendencia",
                f"Pendência na vaga #{vaga.id}: {vaga.empresa}",
                f"{vaga.titulo} – {bloqueio}",
                vaga_id=vaga.id,
            )
            continue

        # Geração + Auditoria
        _log(f"  Gerando e auditando currículo para vaga #{vaga.id}...")
        try:
            aud = gerar_e_auditar_curriculo(
                perfil=perfil,
                vaga=vaga,
                regras=regras,
                redator=redator,
                auditor=auditor,
                max_rodadas=max_rodadas,
            )
        except LLMError as exc:
            msg_erro = f"Erro de LLM na vaga #{vaga.id} ({vaga.empresa}): {exc}"
            resumo.avisos.append(msg_erro)
            _log(f"  -> ERRO LLM: {exc}")
            _notificar(
                "erro_llm",
                f"Erro de LLM na vaga #{vaga.id}",
                msg_erro,
                vaga_id=vaga.id,
            )
            continue

        html_path, pdf_path, aviso_pdf = exportar_curriculo(
            perfil=perfil,
            vaga=vaga,
            conteudo=aud.conteudo,
            pasta_saida=pasta_saida,
            gerar_pdf=gerar_pdf,
        )
        if aviso_pdf and aviso_pdf not in resumo.avisos:
            resumo.avisos.append(aviso_pdf)
            _log(f"  Aviso PDF: {aviso_pdf}")

        auditoria_payload = json.dumps(
            {
                "aprovado": aud.aprovado,
                "rodadas": aud.rodadas,
                "problemas_regras": aud.problemas_regras,
                "problemas_llm": aud.problemas_llm,
                "problemas": aud.problemas,
            },
            ensure_ascii=False,
        )
        curriculo_payload = aud.conteudo.model_dump_json()

        if aud.aprovado:
            obs = f"Aprovado na auditoria em {aud.rodadas} rodada(s)."
            repo.atualizar_status(
                vaga.id,
                "PRONTA",
                observacao=obs,
                curriculo_html=str(html_path),
                curriculo_pdf=str(pdf_path) if pdf_path else "",
                curriculo_json=curriculo_payload,
                auditoria_json=auditoria_payload,
            )
            resumo.prontas += 1
            envios_hoje += 1
            _log(f"  -> PRONTA: {obs}")
            _notificar(
                "vaga_pronta",
                f"Vaga #{vaga.id} pronta: {vaga.empresa}",
                f"{vaga.titulo} ({vaga.cidade}) – {obs}",
                vaga_id=vaga.id,
            )
        else:
            obs = "Revisão necessária: " + "; ".join(aud.problemas)
            repo.atualizar_status(
                vaga.id,
                "PENDENTE_REVISAO",
                observacao=obs,
                curriculo_html=str(html_path),
                curriculo_pdf=str(pdf_path) if pdf_path else "",
                curriculo_json=curriculo_payload,
                auditoria_json=auditoria_payload,
            )
            resumo.pendentes_revisao += 1
            _log(f"  -> PENDENTE_REVISAO: {obs}")
            _notificar(
                "pendencia",
                f"Revisão necessária na vaga #{vaga.id}: {vaga.empresa}",
                f"{vaga.titulo} – {obs}",
                vaga_id=vaga.id,
            )

    _log(
        f"Concluído: prontas={resumo.prontas}, puladas={resumo.puladas}, "
        f"pendentes={resumo.pendentes}, pendente_revisao={resumo.pendentes_revisao}."
    )
    return resumo
