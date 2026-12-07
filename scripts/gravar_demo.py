"""Gera vídeos de demonstração (desktop e celular) e GIF via Playwright + ffmpeg."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

RAIZ = Path(__file__).resolve().parent.parent
SAIDA_DEMO = RAIZ / "docs" / "demo"


def _porta_livre() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _aguardar_servidor(url: str, timeout: float = 25.0) -> None:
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


def _gravar_desktop(base_url: str, pasta_tmp_videos: Path) -> Path:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(
            viewport={"width": 1280, "height": 720},
            record_video_dir=str(pasta_tmp_videos),
            record_video_size={"width": 1280, "height": 720},
        )
        page = ctx.new_page()

        # 1. Painel
        page.goto(f"{base_url}/?tema=claro", wait_until="networkidle")
        page.wait_for_timeout(1200)
        page.mouse.wheel(0, 320)
        page.wait_for_timeout(900)
        page.mouse.wheel(0, -320)
        page.wait_for_timeout(500)

        # 2. Vagas
        page.click('nav a[href="/vagas"]')
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(1100)

        # 3. Detalhe com currículo e auditoria
        page.goto(f"{base_url}/vagas/1?tema=claro", wait_until="networkidle")
        page.wait_for_timeout(900)
        page.mouse.wheel(0, 420)
        page.wait_for_timeout(1300)

        # 4. Rodar pipeline com log
        page.click('nav a[href="/pipeline"]')
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(600)
        page.select_option("#llm_override", "falso")
        page.click('button:has-text("Rodar pipeline")')
        page.wait_for_selector('text="Concluída"', timeout=15000)
        page.wait_for_timeout(1400)

        # 5. Perfil
        page.click('nav a[href="/perfil"]')
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(1000)

        # 6. LLMs
        page.click('nav a[href="/llms"]')
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(600)
        btn = page.locator('button[hx-post="/llms/testar/falso"]')
        if btn.count() > 0:
            btn.click()
            page.wait_for_selector('#teste-falso:has-text("Conexão OK")', timeout=10000)
        page.wait_for_timeout(1200)

        video_path = Path(page.video.path())  # type: ignore[union-attr]
        ctx.close()
        browser.close()
    return video_path


def _gravar_celular(base_url: str, pasta_tmp_videos: Path) -> Path:
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(
            viewport={"width": 390, "height": 844},
            record_video_dir=str(pasta_tmp_videos),
            record_video_size={"width": 390, "height": 844},
        )
        page = ctx.new_page()

        page.goto(f"{base_url}/?tema=claro", wait_until="networkidle")
        page.wait_for_timeout(1200)
        page.click("#menuBtn")
        page.wait_for_timeout(900)
        page.click("#menuBtn")
        page.mouse.wheel(0, 450)
        page.wait_for_timeout(1100)
        page.goto(f"{base_url}/vagas/1?tema=claro", wait_until="networkidle")
        page.wait_for_timeout(1300)

        video_path = Path(page.video.path())  # type: ignore[union-attr]
        ctx.close()
        browser.close()
    return video_path


def _converter_ffmpeg(desktop_webm: Path, celular_webm: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        print("ffmpeg não encontrado no PATH; mantendo apenas .webm.")
        return

    for origem, destino in (
        (desktop_webm, SAIDA_DEMO / "demo-desktop.mp4"),
        (celular_webm, SAIDA_DEMO / "demo-celular.mp4"),
    ):
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-i",
                str(origem),
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(destino),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    gif_path = SAIDA_DEMO / "demo.gif"
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-i",
            str(desktop_webm),
            "-vf",
            "setpts=0.75*PTS,fps=10,scale=900:-1:flags=lanczos,split[s0][s1];[s0]palettegen=max_colors=128[p];[s1][p]paletteuse",
            "-loop",
            "0",
            str(gif_path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    tamanho_mb = gif_path.stat().st_size / (1024 * 1024)
    print(f"GIF gerado: {gif_path} ({tamanho_mb:.2f} MB)")


def main() -> None:
    SAIDA_DEMO.mkdir(parents=True, exist_ok=True)
    porta = _porta_livre()
    base_url = f"http://127.0.0.1:{porta}"

    with tempfile.TemporaryDirectory(prefix="autovagas_video_") as tmp:
        tmp_path = Path(tmp)
        pasta_demo = tmp_path / "demo"
        vid_desktop_dir = tmp_path / "vid_desktop"
        vid_celular_dir = tmp_path / "vid_celular"
        vid_desktop_dir.mkdir()
        vid_celular_dir.mkdir()

        subprocess.run(
            [sys.executable, "-m", "autovagas.cli", "demo", "--pasta", str(pasta_demo)],
            cwd=str(RAIZ),
            check=True,
        )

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
            desk_tmp = _gravar_desktop(base_url, vid_desktop_dir)
            mob_tmp = _gravar_celular(base_url, vid_celular_dir)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

        desktop_webm = SAIDA_DEMO / "demo-desktop.webm"
        celular_webm = SAIDA_DEMO / "demo-celular.webm"
        shutil.copy2(desk_tmp, desktop_webm)
        shutil.copy2(mob_tmp, celular_webm)
        _converter_ffmpeg(desktop_webm, celular_webm)

    print(f"Vídeos salvos em: {SAIDA_DEMO}")


if __name__ == "__main__":
    main()
