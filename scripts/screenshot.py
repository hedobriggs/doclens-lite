"""Takes docs/screenshot.png and docs/demo.gif of the running app answering a real question.

Needs the app on http://localhost:8000 (with Ollama) and:
  pip install playwright pillow && playwright install chromium
Run: python scripts/screenshot.py
"""

import io
import os
import sys
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

URL = os.getenv("APP_URL", "http://localhost:8000")
QUESTION = os.getenv("QUESTION", "How much notice do I need to give to end the tenancy early?")
DOCS = Path(__file__).resolve().parent.parent / "docs"
CHROMIUM = os.getenv("CHROMIUM_PATH")  # optional: use an existing Chromium


def main() -> None:
    DOCS.mkdir(exist_ok=True)
    frames: list[tuple[Image.Image, int]] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROMIUM) if CHROMIUM else p.chromium.launch()
        page = browser.new_page(viewport={"width": 860, "height": 900}, device_scale_factor=2)

        def frame(ms: int) -> None:
            png = page.screenshot()
            image = Image.open(io.BytesIO(png)).convert("RGB").resize((860, 900))
            frames.append((image, ms))

        page.goto(URL)
        page.click("#switch-mode")
        page.fill("#email", os.getenv("DEMO_EMAIL", "demo@doclens.dev"))
        page.fill("#password", "demo-password")
        frame(1200)
        page.click("#auth-btn")
        page.wait_for_selector("#workspace:not(.hidden)")
        if page.is_visible("#auth-card"):
            sys.exit("Sign-up failed")
        frame(1200)
        page.click("#sample")
        page.wait_for_selector("#q:not([disabled])", timeout=600_000)
        frame(1200)
        page.click("#q")
        for i in range(0, len(QUESTION), 3):
            page.fill("#q", QUESTION[: i + 3])
            frame(70)
        frame(600)
        page.click("#ask-btn")
        frame(1000)
        page.wait_for_function(
            "() => !['', 'Thinking…'].includes(document.querySelector('#history .result:last-child .answer').textContent)",
            timeout=600_000,
        )
        page.wait_for_timeout(300)
        frame(6000)
        answer = page.inner_text("#history .result:last-child .answer")
        print("Answer:", answer)
        if "could not find" in answer.lower() or "p." not in answer:
            sys.exit("The answer has no page citation, so no screenshot was saved.")
        page.screenshot(path=str(DOCS / "screenshot.png"), full_page=True)
        browser.close()

    images = [f[0].quantize(colors=128, method=Image.Quantize.MEDIANCUT) for f in frames]
    images[0].save(
        DOCS / "demo.gif", save_all=True, append_images=images[1:],
        duration=[f[1] for f in frames], loop=0, optimize=True,
    )
    print("Saved docs/screenshot.png and docs/demo.gif")


if __name__ == "__main__":
    main()
