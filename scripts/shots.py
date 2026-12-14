"""Take the README screenshots from a fresh `sat demo`.

    uv run sat demo --port 8061                        # in one terminal: an invented household
    uv run --with playwright python scripts/shots.py http://127.0.0.1:8061

Phone shots are 390x844 at scale 2, the desktop shot 1440x900 at scale 2. The script walks the
demo week forward (approve, confirm hours, discussed), so start from a fresh demo each time.
"""

import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

base = sys.argv[1].rstrip("/")
out = Path(__file__).resolve().parents[1] / "docs" / "screenshots"
PHONE = {"width": 390, "height": 844}
DESKTOP = {"width": 1440, "height": 900}

with sync_playwright() as pw:
    browser = pw.chromium.launch()

    def context(size, phone):
        return browser.new_context(viewport=size, device_scale_factor=2, is_mobile=phone, has_touch=phone,
                                   color_scheme="light")

    def shot(page, name, js=None):
        if js:
            page.evaluate(js)
        page.wait_for_timeout(500)
        page.screenshot(path=str(out / name))
        print("saved", name)

    phone = context(PHONE, True).new_page()
    desktop = context(DESKTOP, False).new_page()

    for path in ("today", "today/routines", "notebook", "time", "reflect", "review"):
        phone.goto(f"{base}/{path}", wait_until="networkidle")
        shot(phone, "phone-" + path.split("/")[-1] + ".png")
    desktop.goto(f"{base}/today", wait_until="networkidle")
    shot(desktop, "desktop-today.png")

    phone.goto(f"{base}/plan", wait_until="networkidle")
    shot(phone, "phone-plan.png")
    shot(phone, "phone-option.png",
         "document.querySelectorAll('.option')[0].scrollIntoView(); window.scrollBy(0, 420)")
    desktop.goto(f"{base}/plan", wait_until="networkidle")
    shot(desktop, "desktop-plan.png", "window.scrollTo(0, 150)")
    phone.goto(f"{base}/learned", wait_until="networkidle")
    shot(phone, "phone-learned.png")
    phone.goto(f"{base}/surprise", wait_until="networkidle")
    phone.click(".launch form:last-child button")
    phone.wait_for_load_state("networkidle")
    shot(phone, "phone-surprise.png")

    # Walk the week forward: approve the first option, confirm hours, mark it discussed.
    phone.goto(f"{base}/plan", wait_until="networkidle")
    phone.click(".option .plan-actions form:first-child button")
    phone.wait_for_load_state("networkidle")
    while phone.locator("button.check:not(.on)").count():
        phone.locator("button.check:not(.on)").first.click()
        phone.wait_for_load_state("networkidle")
    phone.get_by_role("button", name=re.compile("^Discussed$")).click()
    phone.wait_for_load_state("networkidle")
    phone.goto(f"{base}/", wait_until="networkidle")
    shot(phone, "phone-household.png")
    browser.close()
