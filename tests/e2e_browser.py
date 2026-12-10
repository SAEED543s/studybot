"""Browser smoke test (Playwright). Start the app first, e.g. against fake providers (see tests/fake_providers.py):
    streamlit run app.py --server.port 8597   then   python tests/e2e_browser.py http://localhost:8597 sample.pdf
Checks: landing renders, upload -> options dialog -> results, every tab opens without an exception, no JS errors."""
import sys
from playwright.sync_api import sync_playwright

url, pdf = sys.argv[1], sys.argv[2]
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1300, "height": 900})
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto(url)
    pg.wait_for_selector("text=Ask a question", timeout=30000)
    pg.set_input_files("input[type=file] >> nth=0", [pdf])
    pg.click("button:has-text('Generate study pack')")
    pg.wait_for_selector("text=How do you want")
    pg.click("[role=dialog] >> button:has-text('Start')")
    pg.wait_for_selector("text=Your study pack is ready", timeout=240000)
    for t in ["Concept map", "Likely topics", "Expected questions", "Practice", "All MCQs", "Export", "Ask a question"]:
        pg.click(f"[role=tab]:has-text('{t}')")
        pg.wait_for_timeout(600)
        assert pg.locator("[data-testid=stException]").count() == 0, t
    assert not errs, errs
    print("E2E OK")
    b.close()
