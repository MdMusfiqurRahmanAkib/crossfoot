"""Records the walkthrough against a running, empty system.

    python docs/walkthrough.py http://localhost:8080 docs/walkthrough.mp4

Needs playwright, Chrome and ffmpeg. Nothing is staged: the files in samples/ are uploaded and the
page is driven like a person would, with a caption at the bottom saying what is going on.
"""

import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

URL, OUT = sys.argv[1].rstrip("/"), sys.argv[2]
SAMPLES = Path(__file__).parents[1] / "samples"

OVERLAY = """
(() => {
  const add = () => {
    if (document.getElementById('cap') || !document.body) return;
    const c = document.createElement('div'); c.id = 'cap';
    c.style.cssText = 'position:fixed;left:0;right:0;bottom:0;z-index:99999;background:#000;color:#fff;font:500 21px/1.4 "Libre Franklin Variable",Arial;padding:15px 32px;min-height:60px';
    const m = document.createElement('div'); m.id = 'dot';
    m.style.cssText = 'position:fixed;z-index:99998;width:22px;height:22px;border:2px solid #000;border-radius:50%;background:rgba(255,255,255,.55);pointer-events:none;transform:translate(-50%,-50%);left:-50px';
    document.body.append(c, m); c.textContent = sessionStorage.cap || '';
    addEventListener('mousemove', e => { m.style.left = e.clientX + 'px'; m.style.top = e.clientY + 'px' });
    addEventListener('mousedown', () => m.style.background = '#000'); addEventListener('mouseup', () => m.style.background = 'rgba(255,255,255,.55)');
  };
  document.addEventListener('DOMContentLoaded', add); setInterval(add, 200);
})()
"""


def main():
    tmp = Path(tempfile.mkdtemp())
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, record_video_dir=tmp, record_video_size={"width": 1440, "height": 900})
        ctx.add_init_script(OVERLAY)
        ctx.add_init_script("localStorage.getItem('reviewer') || localStorage.setItem('reviewer', 'Akib')")
        page = ctx.new_page()

        def say(text, seconds=4.0):
            page.evaluate("t => { sessionStorage.cap = t; const c = document.getElementById('cap'); if (c) c.textContent = t }", text)
            page.wait_for_timeout(int(seconds * 1000))

        def move(loc):
            loc.scroll_into_view_if_needed()
            b = loc.bounding_box()
            page.mouse.move(b["x"] + min(b["width"] / 2, 160), b["y"] + b["height"] / 2, steps=22)
            page.wait_for_timeout(250)

        def click(loc, wait=900):
            move(loc)
            loc.click()
            page.wait_for_timeout(wait)

        def nav(name):
            click(page.get_by_role("navigation").get_by_role("link", name=name))

        def settle():
            page.wait_for_function("fetch('/api/stats').then(r => r.json()).then(s => s.in_progress === 0 && s.documents > 0)", timeout=300_000, polling=700)

        page.goto(URL)
        page.wait_for_timeout(1200)
        say("Crossfoot reads invoices, receipts and registers, checks the figures, and makes them searchable.", 5)
        say("A mixed pile goes in: digital and scanned PDFs, a photo, a TIFF, Excel and CSV. Some files are broken on purpose.", 4)
        files = [f for f in sorted(SAMPLES.iterdir()) if f.is_file() and f.suffix != ".md"] + sorted((SAMPLES / "problem-files").iterdir())
        move(page.get_by_role("button", name="Choose files"))
        page.get_by_test_id("picker").set_input_files(files)
        page.wait_for_timeout(1500)
        say("The upload returns at once. Workers read pages in the background and the list follows along.", 6)
        say("Scanned pages go through OCR, which is the slow part.", 3)
        settle()
        page.wait_for_timeout(2500)
        say("Done. Each broken file failed for a reason a person can act on, and none of them held up the rest.", 6)

        click(page.get_by_role("link", name="march-invoices.pdf"), 2200)
        say("One PDF with twelve invoices became twelve records. The history below shows each stage and its time.", 6)

        nav("Review")
        page.wait_for_timeout(700)
        say("Only records with a finding need a person. The reason is stated in the list.", 5.5)
        click(page.get_by_role("link", name="SI11711"), 2200)
        say("This total does not equal subtotal plus tax. The figure is shown as printed, not quietly repaired.", 4)
        click(page.get_by_role("button", name="Subtotal and tax come to"), 1400)
        say("Choosing a field shows where on the page it was read.", 4.5)
        click(page.locator("[data-field=invoice_number]"), 1600)
        click(page.locator("[data-field=supplier_name]"), 1600)
        total = page.locator("[data-field=total]")
        click(total, 500)
        say("The reviewer corrects the total. The checks run again on save.", 1.5)
        total.fill("")
        total.press_sequentially("4644.38", delay=110)
        page.wait_for_timeout(500)
        click(page.get_by_role("button", name="Save corrections"), 1500)
        say("The finding is gone, and the change is kept with the old value, the name and the time.", 1)
        move(page.get_by_role("heading", name="Changes"))
        page.wait_for_timeout(4200)

        nav("Review")
        click(page.get_by_role("link", name="INV-36846"), 2200)
        say("The same invoice sent twice, in a file that is not identical. It is recognised by supplier and number.", 5)

        nav("Documents")
        click(page.get_by_role("link", name="padma-photo.jpg"), 1800)
        say("A noisy, unevenly lit photo. OCR text lands in the same form as a digital page.", 4)
        click(page.get_by_role("link", name="2024-4876"), 2200)
        click(page.locator("[data-field=invoice_date]"), 1300)
        click(page.locator("[data-field=total]"), 1000)
        say("Lines, subtotal, tax and total agree, so every check passed. Lakh grouping is understood.", 5)

        nav("Search")
        say("Search by number, by company or by meaning.", 1.5)
        box = page.get_by_role("searchbox", name="Search")
        click(box, 200)
        box.press_sequentially("steel for a building site", delay=65)
        page.wait_for_timeout(1400)
        say("No invoice contains these words. The matches are reinforcing bars, found by meaning.", 5)
        box.fill("")
        box.press_sequentially("KP-4128", delay=90)
        page.wait_for_timeout(1300)
        say("An exact number comes straight to the top.", 3.5)

        nav("Cross-check")
        page.wait_for_timeout(700)
        say("Last, the cross-check: the PDF with twelve invoices against the Excel register that should match it.", 3)
        click(page.get_by_role("group", name="Left side").get_by_label("march-invoices.pdf"), 500)
        click(page.get_by_role("group", name="Right side").get_by_label("march-register.xlsx"), 500)
        click(page.get_by_role("button", name="Compare"), 2600)
        say("A total off by 90, a date off by three days, a mistyped number, one invoice missing and one extra. All five were planted.", 7.5)
        click(page.get_by_role("link", name="3871399").first, 2000)
        say("Every row leads back to the record and to the spot on the page it came from.", 4.5)
        nav("Cross-check")
        page.wait_for_timeout(600)
        say("PDF against PDF works the same way, and so does a supplier statement against a ledger export.", 2)
        click(page.get_by_role("group", name="Left side").get_by_label("kingsway-statement.pdf"), 400)
        click(page.get_by_role("group", name="Right side").get_by_label("ledger-export.csv"), 400)
        click(page.get_by_role("button", name="Compare"), 2500)
        say("One amount differs by 10.00 and one invoice was never booked.", 5)
        say("Setup, design notes and the measured results are in the repository.", 4)
        ctx.close()
        video = next(tmp.glob("*.webm"))
        browser.close()
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", video, "-c:v", "libx264", "-crf", "27", "-preset", "slow", "-pix_fmt", "yuv420p", "-movflags", "+faststart", OUT], check=True)


if __name__ == "__main__":
    main()
