"""Teste opcional lento (@pytest.mark.slow) verificando todas as telas em 390px via Playwright."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from autovagas.demo import criar_demo


def _porta_livre() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _aguardar_servidor(url: str, timeout: float = 20.0) -> None:
    inicio = time.monotonic()
    while time.monotonic() - inicio < timeout:
        try:
            r = httpx.get(url, timeout=1.5)
            if r.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.25)
    raise TimeoutError(f"Servidor não respondeu em {url}")


@pytest.mark.slow
def test_todas_as_telas_responsivas_em_390px(tmp_path: Path) -> None:
    playwright = pytest.importorskip("playwright.sync_api")

    pasta_demo = tmp_path / "demo_mob"
    criar_demo(pasta_demo)
    porta = _porta_livre()
    base_url = f"http://127.0.0.1:{porta}"

    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "autovagas.cli",
            "app",
            "--pasta",
            str(pasta_demo),
            "--port",
            str(porta),
            "--no-open",
        ],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        _aguardar_servidor(f"{base_url}/")
        with playwright.sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            page = ctx.new_page()

            rotas = [
                "/",
                "/vagas",
                "/vagas/1",
                "/pipeline",
                "/perfil",
                "/regras",
                "/llms",
                "/onboarding?passo=1",
                "/onboarding?passo=2",
                "/onboarding?passo=3",
            ]
            for rota in rotas:
                resp = page.goto(f"{base_url}{rota}", wait_until="networkidle")
                assert resp is not None and resp.status == 200, f"Falha em {rota}"
                medidas = page.evaluate(
                    "() => ({ sw: document.documentElement.scrollWidth, iw: window.innerWidth })"
                )
                assert medidas["sw"] <= medidas["iw"], (
                    f"Overflow horizontal em {rota} a 390px: scrollWidth={medidas['sw']} > innerWidth={medidas['iw']}"
                )

            # Verifica também que nenhum card estoura a largura da viewport
            page.goto(f"{base_url}/vagas", wait_until="networkidle")
            card_max = page.evaluate(
                "() => Math.max(0, ...Array.from(document.querySelectorAll('.card, .page-header')).map(e => e.getBoundingClientRect().right))"
            )
            assert card_max <= 390.5

            # Menu hamburguer visível e funcional em 390px
            page.goto(f"{base_url}/", wait_until="networkidle")
            assert page.locator("#menuBtn").is_visible()
            page.click("#menuBtn")
            assert page.locator("#navLinks.aberta").is_visible()

            ctx.close()
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
