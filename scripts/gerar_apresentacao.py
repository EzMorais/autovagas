"""Renderiza o mock do Telegram (390px) e exporta o carrossel do LinkedIn para PDF e PNGs."""

from __future__ import annotations

from pathlib import Path

from playwright.sync_api import sync_playwright

RAIZ = Path(__file__).resolve().parent.parent


def main() -> None:
    tg_html = RAIZ / "docs" / "demo" / "telegram-mock.html"
    tg_png = RAIZ / "docs" / "demo" / "telegram-celular.png"

    carrossel_html = RAIZ / "docs" / "linkedin" / "carrossel.html"
    carrossel_pdf = RAIZ / "docs" / "linkedin" / "carrossel.pdf"
    linkedin_dir = RAIZ / "docs" / "linkedin"

    with sync_playwright() as p:
        browser = p.chromium.launch()

        # 1. Print do mock do Telegram em 390px
        ctx_tg = browser.new_context(viewport={"width": 390, "height": 844})
        page_tg = ctx_tg.new_page()
        page_tg.goto(tg_html.resolve().as_uri(), wait_until="load")
        page_tg.screenshot(path=str(tg_png), full_page=True)
        ctx_tg.close()

        # 2. Carrossel LinkedIn (1080x1080 por slide -> PNGs + PDF)
        ctx_car = browser.new_context(viewport={"width": 1080, "height": 1080})
        page_car = ctx_car.new_page()
        page_car.goto(carrossel_html.resolve().as_uri(), wait_until="load")

        slides = page_car.locator(".slide")
        total = slides.count()
        for idx in range(total):
            destino_png = linkedin_dir / f"slide-{idx + 1:02d}.png"
            slides.nth(idx).screenshot(path=str(destino_png))

        page_car.pdf(
            path=str(carrossel_pdf),
            width="1080px",
            height="1080px",
            print_background=True,
            margin={"top": "0px", "right": "0px", "bottom": "0px", "left": "0px"},
        )
        ctx_car.close()
        browser.close()

    print(f"Telegram PNG: {tg_png}")
    print(f"Carrossel PDF ({total} slides): {carrossel_pdf}")


if __name__ == "__main__":
    main()
