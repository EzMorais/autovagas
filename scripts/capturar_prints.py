"""Gera screenshots da interface web do AutoVagas usando `autovagas demo` + `autovagas app` + Playwright."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

RAIZ = Path(__file__).resolve().parent.parent
SAIDA_PRINTS = RAIZ / "docs" / "prints"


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
    raise TimeoutError(f"Servidor não respondeu em {url} após {timeout}s.")


def main() -> None:
    SAIDA_PRINTS.mkdir(parents=True, exist_ok=True)
    porta = _porta_livre()
    base_url = f"http://127.0.0.1:{porta}"

    with tempfile.TemporaryDirectory(prefix="autovagas_prints_") as tmp:
        pasta_demo = Path(tmp) / "demo"

        # 1. Executa `autovagas demo` via CLI
        subprocess.run(
            [sys.executable, "-m", "autovagas.cli", "demo", "--pasta", str(pasta_demo)],
            cwd=str(RAIZ),
            check=True,
        )

        # 2. Inicia `autovagas app` em 127.0.0.1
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
            cwd=str(RAIZ),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            _aguardar_servidor(f"{base_url}/")

            with sync_playwright() as p:
                browser = p.chromium.launch()

                # Contexto Desktop
                ctx = browser.new_context(viewport={"width": 1360, "height": 900})
                page = ctx.new_page()

                # Painel claro
                page.goto(f"{base_url}/?tema=claro", wait_until="networkidle")
                page.screenshot(path=str(SAIDA_PRINTS / "painel-claro.png"), full_page=True)

                # Painel escuro
                page.goto(f"{base_url}/?tema=escuro", wait_until="networkidle")
                page.screenshot(path=str(SAIDA_PRINTS / "painel-escuro.png"), full_page=True)

                # Versão celular do painel (390px) antes da pipeline alterar contadores
                ctx_mob = browser.new_context(viewport={"width": 390, "height": 844})
                page_mob = ctx_mob.new_page()
                page_mob.goto(f"{base_url}/?tema=claro", wait_until="networkidle")
                page_mob.screenshot(path=str(SAIDA_PRINTS / "painel-celular.png"), full_page=True)
                ctx_mob.close()

                # Vagas
                page.goto(f"{base_url}/vagas?tema=claro", wait_until="networkidle")
                page.screenshot(path=str(SAIDA_PRINTS / "vagas.png"), full_page=False)

                # Detalhe da vaga #1 (PRONTA com currículo HTML)
                page.goto(f"{base_url}/vagas/1?tema=claro", wait_until="networkidle")
                page.wait_for_timeout(400)
                page.screenshot(path=str(SAIDA_PRINTS / "vaga-detalhe.png"), full_page=True)

                # Pipeline (roda com LLM falso para capturar log + resumo final)
                page.goto(f"{base_url}/pipeline?tema=claro", wait_until="networkidle")
                page.select_option("#llm_override", "falso")
                page.click('button:has-text("Rodar pipeline")')
                page.wait_for_selector('text="Concluída"', timeout=15000)
                page.wait_for_timeout(200)
                page.screenshot(path=str(SAIDA_PRINTS / "pipeline.png"), full_page=True)

                # Perfil
                page.goto(f"{base_url}/perfil?tema=claro", wait_until="networkidle")
                page.screenshot(path=str(SAIDA_PRINTS / "perfil.png"), full_page=False)

                # LLMs (testa provedor falso para exibir badge Conexão OK)
                page.goto(f"{base_url}/llms?tema=claro", wait_until="networkidle")
                btn_testar = page.locator('button[hx-post="/llms/testar/falso"]')
                if btn_testar.count() > 0:
                    btn_testar.click()
                    page.wait_for_selector('#teste-falso:has-text("Conexão OK")', timeout=10000)
                page.screenshot(path=str(SAIDA_PRINTS / "llms.png"), full_page=True)

                ctx.close()
                browser.close()
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

    print(f"Screenshots salvos em: {SAIDA_PRINTS}")


if __name__ == "__main__":
    main()
