import os
from playwright.sync_api import sync_playwright

USER = os.environ["PORTAL_USER"]
PASS = os.environ["PORTAL_PASS"]
COMPANY = os.environ.get("COMPANY_NAME", "").strip()
BASE_URL = "https://hsse.pln.co.id"
PERMITS_URL = f"{BASE_URL}/working_permits"


def main() -> None:
    os.makedirs("artifacts", exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1366, "height": 768})
        page = context.new_page()

        # 1. Login
        page.goto(BASE_URL, wait_until="networkidle", timeout=60000)
        page.locator('input[name="username"]').fill(USER)
        page.locator('input[name="password"]').fill(PASS)
        page.locator('button[type="submit"]').first.click()
        page.wait_for_load_state("networkidle", timeout=60000)

        swal_btn = page.locator("button.swal2-confirm").first
        if swal_btn.is_visible():
            swal_btn.click()
            page.wait_for_timeout(500)

        # 2. Search by COMPANY_NAME on /working_permits
        page.goto(PERMITS_URL, wait_until="networkidle", timeout=60000)
        if COMPANY:
            page.locator('input[name="q"]').fill(COMPANY)
            page.locator('input[type="submit"]').first.click()
            page.wait_for_load_state("networkidle", timeout=60000)
            page.wait_for_timeout(2000)

        page.screenshot(path="artifacts/04_filtered_permits.png")
        print(f"=== SEARCH URL: {page.url} ===")

        rows = page.eval_on_selector_all(
            "table >> nth=0 >> tbody tr",
            """trs => trs.slice(0, 5).map(tr => ({
                cells: Array.from(tr.querySelectorAll('td')).map(td => td.innerText.trim().replace(/\\s+/g, ' ')),
                href: tr.querySelector('a[href*="/working_permits/"]')?.href || ''
            }))""",
        )
        print(f"=== FILTERED ROWS FOUND: {len(rows)} ===")
        for idx, r in enumerate(rows):
            print(f"  Row {idx}:", r["cells"], "->", r["href"])

        pagination = page.eval_on_selector_all(
            ".pagination a, .pagination button",
            "els => els.map(e => e.innerText.trim()).filter(Boolean)",
        )
        print("=== FILTERED PAGINATION ===", pagination)

        # 3. Inspect the first permit's Detail page for Stage 1 / 2 / 3 structure
        detail_url = next((r["href"] for r in rows if r["href"]), "")
        if detail_url:
            page.goto(detail_url, wait_until="networkidle", timeout=60000)
            page.wait_for_timeout(2000)
            page.screenshot(path="artifacts/05_permit_detail.png", full_page=True)
            print(f"\n=== DETAIL PAGE URL: {page.url} ===")

            detail_tables = page.eval_on_selector_all(
                "table",
                """tbls => tbls.map((t, idx) => ({
                    index: idx,
                    headers: Array.from(t.querySelectorAll('thead th, tr th')).map(th => th.innerText.trim()),
                    rows: Array.from(t.querySelectorAll('tbody tr')).map(tr =>
                        Array.from(tr.querySelectorAll('td')).map(td => td.innerText.trim().replace(/\\s+/g, ' '))
                    )
                }))""",
            )
            for t in detail_tables:
                print(f"Detail Table #{t['index']} Headers:", t["headers"])
                for r in t["rows"]:
                    print("  ", r)

            badges = page.eval_on_selector_all(
                ".badge, .label, [class*='status'], [class*='approv'], .card-header",
                "els => els.map(e => e.innerText.trim().replace(/\\s+/g, ' ')).filter(Boolean)",
            )
            print("\n=== DETAIL HEADERS & BADGES ===", badges)

        browser.close()


if __name__ == "__main__":
    main()
