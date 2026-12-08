import os
from playwright.sync_api import sync_playwright

USER = os.environ["PORTAL_USER"]
PASS = os.environ["PORTAL_PASS"]
BASE_URL = "https://hsse.pln.co.id"
PERMITS_URL = f"{BASE_URL}/working_permits"


def dump_controls(page, label: str) -> None:
    print(f"\n=== {label} | URL: {page.url} | Title: {page.title()} ===")
    controls = page.eval_on_selector_all(
        "input, select, button",
        """els => els.filter(e => e.offsetParent !== null).map(e => ({
            tag: e.tagName.toLowerCase(),
            type: e.type || '',
            name: e.name || '',
            id: e.id || '',
            placeholder: e.placeholder || '',
            wire_model: e.getAttribute('wire:model') || e.getAttribute('wire:model.defer') || e.getAttribute('wire:model.live') || '',
            text: (e.innerText || e.value || '').trim().slice(0, 60)
        }))""",
    )
    for c in controls:
        print(" ", c)


def dump_tables(page) -> None:
    tables = page.eval_on_selector_all(
        "table",
        """tbls => tbls.map((t, idx) => ({
            index: idx,
            headers: Array.from(t.querySelectorAll('thead th')).map(th => th.innerText.trim()),
            sample_rows: Array.from(t.querySelectorAll('tbody tr')).slice(0, 3).map(tr => ({
                cells: Array.from(tr.querySelectorAll('td')).map(td => td.innerText.trim().replace(/\\s+/g, ' ')),
                links: Array.from(tr.querySelectorAll('a[href]')).map(a => ({
                    text: a.innerText.trim(),
                    href: a.href
                }))
            }))
        }))""",
    )
    print(f"\n=== TABLES FOUND: {len(tables)} ===")
    for t in tables:
        print(f"Table #{t['index']} Headers:", t["headers"])
        for r_idx, row in enumerate(t["sample_rows"]):
            print(f"  Row {r_idx} cells:", row["cells"])
            print(f"  Row {r_idx} links:", row["links"])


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

        # Dismiss SweetAlert2 popup if present
        swal_btn = page.locator("button.swal2-confirm").first
        if swal_btn.is_visible():
            swal_btn.click()
            page.wait_for_timeout(500)

        # 2. Navigate directly to Working Permits list
        page.goto(PERMITS_URL, wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(3000)
        page.screenshot(path="artifacts/03_working_permit.png")

        dump_controls(page, "WORKING PERMIT PAGE")
        dump_tables(page)

        pagination = page.eval_on_selector_all(
            ".pagination a, .pagination button, [wire\\:click*='Page'], [wire\\:click*='page']",
            "els => els.map(e => e.innerText.trim()).filter(Boolean)",
        )
        print("\n=== PAGINATION CONTROLS ===", pagination)

        browser.close()


if __name__ == "__main__":
    main()
