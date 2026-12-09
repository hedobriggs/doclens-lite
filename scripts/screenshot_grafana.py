"""Takes docs/grafana.png of the DocLens Lite dashboard.

Needs Grafana on http://localhost:3000 and GRAFANA_PASSWORD set.
Run: python scripts/screenshot_grafana.py
"""

import os
from pathlib import Path

from playwright.sync_api import sync_playwright

GRAFANA = os.getenv("GRAFANA_URL", "http://localhost:3000")
OUT = Path(__file__).resolve().parent.parent / "docs" / "grafana.png"
CHROMIUM = os.getenv("CHROMIUM_PATH")
RANGE = os.getenv("RANGE", "now-30m")

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=CHROMIUM) if CHROMIUM else p.chromium.launch()
    page = browser.new_page(viewport={"width": 1600, "height": 1180}, device_scale_factor=1)
    page.goto(f"{GRAFANA}/login")
    page.fill("input[name=user]", "admin")
    page.fill("input[name=password]", os.environ["GRAFANA_PASSWORD"])
    page.keyboard.press("Enter")
    page.wait_for_url(lambda url: "/login" not in url)
    page.goto(f"{GRAFANA}/d/doclens-lite?from={RANGE}&to=now&kiosk")
    page.wait_for_timeout(10_000)  # let every panel query and draw
    OUT.parent.mkdir(exist_ok=True)
    page.screenshot(path=str(OUT))
    browser.close()
print(f"Saved {OUT}")
