import os
from playwright.sync_api import sync_playwright

USER = os.environ["PORTAL_USER"]
PASS = os.environ["PORTAL_PASS"]
BASE_URL = "https://hsse.pln.co.id"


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
            wire_model: e.getAttribute('wire:model') || e.getAttribute('wire:model.defer') || '',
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
            sample_rows: Array.from(t.querySelectorAll('tbody tr')).slice(0, 2).map(tr =>
                Array.from(tr.querySelectorAll('td')).map(td => td.innerText.trim().replace(/\\s+/g, ' '))
            )
        }))""",
    )
    print(f"\n=== TABLES FOUND: {len(tables)} ===")
    for t in tables:
        print(f"Table #{t['index']} Headers:", t["headers"])
        for r_idx, row in enumerate(t["sample_rows"]):
            print(f"  Row {r_idx}:", row)


def main() -> None:
    os.makedirs("artifacts", exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1366, "height": 768})
        page = context.new_page()

        resp = page.goto(BASE_URL, wait_until="networkidle", timeout=60000)
        print("Initial HTTP status:", resp.status if resp else "No response")
        page.screenshot(path="artifacts/01_login_page.png")
        dump_controls(page, "LOGIN PAGE")

        # Fill username/email and password
        user_input = page.locator(
            'input[type="email"], input[name*="user" i], input[name*="email" i], input[type="text"]'
        ).first
        pass_input = page.locator('input[type="password"]').first
        user_input.fill(USER)
        pass_input.fill(PASS)

        submit_btn = page.locator('button[type="submit"], input[type="submit"]').first
        submit_btn.click()
        page.wait_for_load_state("networkidle", timeout=60000)
        page.wait_for_timeout(3000)

        page.screenshot(path="artifacts/02_after_login.png")
        print("\n=== POST-LOGIN URL:", page.url, "===")

        links = page.eval_on_selector_all(
            "a[href]",
            """els => els.map(a => ({
                text: a.innerText.trim().replace(/\\s+/g, ' '),
                href: a.href
            })).filter(x => x.text.length > 0)""",
        )
        print("\n=== NAVIGATION LINKS ===")
        for link in links:
            print(" ", link)

        # Try opening Working Permit page automatically if visible in menu
        permit_link = page.locator("a", has_text="Working Permit").first
        if permit_link.count() > 0:
            permit_link.click()
            page.wait_for_load_state("networkidle", timeout=60000)
            page.wait_for_timeout(3000)
            page.screenshot(path="artifacts/03_working_permit.png")
            dump_controls(page, "WORKING PERMIT PAGE")
            dump_tables(page)

            pagination = page.eval_on_selector_all(
                ".pagination a, .pagination button, [wire\\:click*='Page']",
                "els => els.map(e => e.innerText.trim()).filter(Boolean)",
            )
            print("\n=== PAGINATION CONTROLS ===", pagination)

        browser.close()


if __name__ == "__main__":
    main()