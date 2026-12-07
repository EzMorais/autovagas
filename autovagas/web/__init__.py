"""Camada web local do AutoVagas (FastAPI + Jinja2 + HTMX)."""

from autovagas.web.app import AppContext, criar_app, servir_app

__all__ = ["AppContext", "criar_app", "servir_app"]
