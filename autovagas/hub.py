"""Geração do hub HTML estático e servidor local opcional (`autovagas hub --serve`)."""

from __future__ import annotations

import functools
import http.server
import importlib.resources
import json
import socketserver
import webbrowser
from datetime import datetime
from pathlib import Path

from autovagas.db import RepositorioVagas
from autovagas.vagas import Vaga

_MAPA_CATEGORIA = {
    "PRONTA": "Pronta",
    "ENVIADA": "Enviada",
    "ENTREVISTA": "Entrevista",
    "PENDENTE": "Pendente",
    "PENDENTE_REVISAO": "Pendente",
    "NOVA": "Pendente",
    "RECUSADA": "Recusada",
    "PULADA": "Pulada",
}


def categorizar_status(status: str) -> str:
    """Mapeia o status interno da vaga para a categoria do card no hub."""
    return _MAPA_CATEGORIA.get((status or "").strip().upper(), "Pendente")


def _serializar_vaga(vaga: Vaga) -> dict:
    data_str = vaga.data_publicacao.isoformat() if vaga.data_publicacao else vaga.criado_em[:10]
    curriculo = vaga.curriculo_pdf or vaga.curriculo_html
    return {
        "id": vaga.id or 0,
        "empresa": vaga.empresa,
        "titulo": vaga.titulo,
        "cidade": vaga.cidade,
        "modalidade": vaga.modalidade,
        "link": vaga.link if vaga.link.startswith(("http://", "https://")) else "",
        "fonte": vaga.fonte,
        "data": data_str,
        "status": vaga.status,
        "cat": categorizar_status(vaga.status),
        "curriculo": curriculo,
        "obs": vaga.observacao,
    }


def gerar_hub(
    repo: RepositorioVagas,
    destino_html: Path = Path("saida/hub.html"),
) -> Path:
    """Gera o arquivo HTML estático do hub a partir do SQLite."""
    template_path = Path(str(importlib.resources.files("autovagas").joinpath("templates/hub.html")))
    template = template_path.read_text(encoding="utf-8")

    dados = [_serializar_vaga(v) for v in repo.listar()]
    dados_json = (
        json.dumps(dados, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    atualizado = datetime.now().strftime("%Y-%m-%d %H:%M")

    html_final = template.replace("__DADOS__", dados_json).replace("__ATUALIZADO__", atualizado)
    destino_html.parent.mkdir(parents=True, exist_ok=True)
    destino_html.write_text(html_final, encoding="utf-8")
    return destino_html


class _HubHandler(http.server.SimpleHTTPRequestHandler):
    """Serve o hub regenerando-o ao acessar / ou /hub.html."""

    def __init__(
        self,
        *args,
        repo: RepositorioVagas,
        destino_html: Path,
        **kwargs,
    ) -> None:
        self._repo = repo
        self._destino_html = destino_html
        super().__init__(*args, directory=str(destino_html.parent.resolve()), **kwargs)

    def do_GET(self) -> None:  # noqa: N802
        if self.path in ("/", "/index.html", f"/{self._destino_html.name}"):
            gerar_hub(self._repo, self._destino_html)
            self.path = f"/{self._destino_html.name}"
        super().do_GET()

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return


def servir_hub(
    repo: RepositorioVagas,
    destino_html: Path = Path("saida/hub.html"),
    host: str = "127.0.0.1",
    port: int = 8765,
    abrir: bool = True,
) -> None:
    """Inicia servidor HTTP local simples para visualizar o hub."""
    gerar_hub(repo, destino_html)
    handler = functools.partial(_HubHandler, repo=repo, destino_html=destino_html)
    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer((host, port), handler) as httpd:
        url = f"http://{host}:{port}/"
        if abrir:
            webbrowser.open(url)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
