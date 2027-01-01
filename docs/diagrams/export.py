"""Turn the SVG drawings into PNG. Needs playwright and a Chrome: python docs/diagrams/export.py"""

import re
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent
with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome")
    for name in ("architecture", "extraction", "schema"):
        svg = (HERE / f"{name}.svg").read_text(encoding="utf-8")
        svg = svg[svg.index("<svg") :]
        w, h = (float(v) for v in re.search(r'viewBox="[\d.]+ [\d.]+ ([\d.]+) ([\d.]+)"', svg).groups())
        width = 1040
        page = browser.new_page(viewport={"width": width, "height": round(width * h / w)}, device_scale_factor=2)
        svg = re.sub(r'(<svg[^>]*?) width="[^"]*"', r"\1", svg, count=1)
        svg = re.sub(r'(<svg[^>]*?) height="[^"]*"', r"\1", svg, count=1)
        page.set_content(f'<body style="margin:0">{svg}</body>')
        page.screenshot(path=HERE / f"{name}.png")
