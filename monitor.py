import html
import json
import os
import re
from datetime import datetime, timedelta, timezone
import requests
from playwright.sync_api import sync_playwright

def resolve_watch_target(page, target: str, config: dict | None = None, state: dict | None = None, max_pages: int = 10) -> str | None:
    import json as _json
    import re as _re
    from pathlib import Path as _Path

    if config is None:
        p_cfg = _Path("config.json")
        config = _json.loads(p_cfg.read_text(encoding="utf-8")) if p_cfg.exists() else {}
    if state is None:
        p_st = _Path("state.json")
        state = _json.loads(p_st.read_text(encoding="utf-8")) if p_st.exists() else {}

    raw = target.strip()

    # 1. Direct URL pasted by user
    m = _re.search(r"(https?://hsse\.pln\.co\.id/working_permits/[A-Za-z0-9_-]+|/working_permits/[A-Za-z0-9_-]+)", raw)
    if m:
        url = m.group(1)
        return url if url.startswith("http") else f"https://hsse.pln.co.id{url}"

    norm_target = raw.lower()
    is_form_number = "/" in norm_target  # e.g. 0013/25002540/XII/2026

    # 2. Check existing state.json cache first (instant, zero page loads)
    for url, info in state.items():
        if norm_target == str(info.get("nomor_formulir", "")).lower():
            return url
        if not is_form_number and norm_target in str(info.get("nama_pekerjaan", "")).lower():
            return url

    # 3. Open /working_permits and filter by company keyword (searchable in main table)
    page.goto("https://hsse.pln.co.id/working_permits", wait_until="networkidle")

    company_keywords = [k.lower() for k in config.get("company_keywords", ["guntur jaya makmur"])]
    search_term = config.get("company_keywords", ["Guntur Jaya Makmur"])[0] if is_form_number else raw

    for sel in [
        'input[type="search"]',
        'input[placeholder*="Cari" i]',
        'input[placeholder*="Search" i]',
        'input[wire\\:model*="search" i]',
        'input[wire\\:model\\.live*="search" i]',
        'input[wire\\:model\\.debounce*="search" i]',
    ]:
        box = page.locator(sel).first
        if box.count() > 0 and box.is_visible():
            box.fill("")
            box.fill(search_term)
            page.wait_for_timeout(2500)
            break

    candidate_urls = []

    for _ in range(max_pages):
        rows = page.locator("table tbody tr")
        for i in range(rows.count()):
            row = rows.nth(i)
            row_text = row.inner_text().lower()
            link = row.locator('a[href*="/working_permits/"]').first
            if link.count() == 0:
                continue

            href = link.get_attribute("href") or ""
            full_url = href if href.startswith("http") else f"https://hsse.pln.co.id{href}"

            # Match job title keywords directly from the main table row
            if not is_form_number and norm_target in row_text:
                return full_url

            # Collect unseen company rows when searching by Nomor Formulir
            if is_form_number and any(k in row_text for k in company_keywords):
                if full_url not in state and full_url not in candidate_urls:
                    candidate_urls.append(full_url)

        next_btn = page.locator('a[rel="next"], button[wire\\:click*="nextPage"]').first
        if next_btn.count() > 0 and next_btn.is_enabled():
            next_btn.click()
            page.wait_for_timeout(2000)
        else:
            break

    # 4. Inspect Detail Table #0 on company candidate permits until Nomor Formulir matches
    for url in candidate_urls:
        page.goto(url, wait_until="networkidle")
        detail_text = page.locator("table").first.inner_text().lower()
        if norm_target in detail_text:
            return url

    return None


PORTAL_USER = os.environ["PORTAL_USER"]
PORTAL_PASS = os.environ["PORTAL_PASS"]
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

EVENT_NAME = os.environ.get("EVENT_NAME", "schedule")
CMD_NAME = os.environ.get("CMD_NAME", "").strip().lower()
CMD_TARGET = os.environ.get("CMD_TARGET", "").strip()

BASE_URL = "https://hsse.pln.co.id"
PERMITS_URL = f"{BASE_URL}/working_permits"
CONFIG_FILE = "config.json"
STATE_FILE = "state.json"


def load_json(path: str, default):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return default


def save_json(path: str, data) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def send_telegram(message: str) -> None:
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    resp = requests.post(
        url,
        json={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": message,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=20,
    )
    if not resp.ok:
        print(f"Telegram API error ({resp.status_code}): {resp.text}")


def esc(text: str) -> str:
    return html.escape(str(text or "-"))


def matches_any(text: str, keywords: list[str]) -> bool:
    target = (text or "").strip().lower()
    if not target:
        return False
    return any(k.strip().lower() in target for k in keywords if k.strip())


def extract_permit_id(url: str) -> str:
    return url.rstrip("/").split("/")[-1]


def login_portal(page) -> None:
    page.goto(BASE_URL, wait_until="networkidle", timeout=60000)
    page.locator('input[name="username"]').fill(PORTAL_USER)
    page.locator('input[name="password"]').fill(PORTAL_PASS)
    page.locator('button[type="submit"]').first.click()
    page.wait_for_load_state("networkidle", timeout=60000)

    swal_btn = page.locator("button.swal2-confirm").first
    if swal_btn.is_visible():
        swal_btn.click()
        page.wait_for_timeout(500)


def parse_detail_page(page, url: str) -> dict:
    page.goto(url, wait_until="networkidle", timeout=60000)
    page.wait_for_timeout(1200)

    tables = page.eval_on_selector_all(
        "table",
        """tbls => tbls.map(t =>
            Array.from(t.querySelectorAll('tbody tr')).map(tr =>
                Array.from(tr.querySelectorAll('td')).map(td => td.innerText.trim().replace(/\\s+/g, ' '))
            )
        )""",
    )

    info = {}
    if len(tables) >= 1:
        for row in tables[0]:
            if len(row) >= 2:
                info[row[0].rstrip(":")] = row[1]

    approvals = []
    if len(tables) >= 2:
        for idx, row in enumerate(tables[1]):
            if len(row) >= 3:
                role, pic, raw_status = row[0], row[1], row[2]
                lower_st = raw_status.lower()
                if "approved" in lower_st:
                    state = "approved"
                elif any(w in lower_st for w in ("reject", "ditolak", "revisi")):
                    state = "rejected"
                else:
                    state = "pending"

                approvals.append(
                    {
                        "key": f"{idx}:{role}|{pic}",
                        "role": role,
                        "pic": pic,
                        "raw_status": raw_status,
                        "state": state,
                    }
                )

    return {
        "id": extract_permit_id(url),
        "url": url,
        "nomor_formulir": info.get("Nomor Formulir", "-"),
        "nama_pekerjaan": info.get("Nama Pekerjaan", "-"),
        "nama_perusahaan": info.get("Nama Perusahaan", "-"),
        "unit_pelaksana": info.get("Unit Pelaksana", "-"),
        "status": info.get("Status", "Waiting Approval"),
        "tgl_mulai": info.get("Tgl/Jam Mulai", "-"),
        "tgl_selesai": info.get("Tgl/Jam Selesai", "-"),
        "pengawas": info.get("Dibuat oleh", "-"),
        "approvals": approvals,
    }


def format_checklist(approvals: list[dict]) -> str:
    lines = []
    for item in approvals:
        role = esc(item["role"])
        raw = esc(item["raw_status"])
        if item["state"] == "approved":
            lines.append(f"✅ {role} — <i>{raw}</i>")
        elif item["state"] == "rejected":
            lines.append(f"❌ {role} — <i>{raw}</i>")
        else:
            lines.append(f"⏳ {role} — <i>Pending</i>")
    return "\n".join(lines) if lines else "<i>No approval stages listed</i>"


def build_new_permit_msg(detail: dict, header: str = "🆕 <b>New Working Permit Submitted</b>") -> str:
    return (
        f"{header}\n"
        f"<b>No. Form:</b> <code>{esc(detail['nomor_formulir'])}</code>\n"
        f"<b>Pekerjaan:</b> {esc(detail['nama_pekerjaan'])}\n"
        f"<b>Perusahaan:</b> {esc(detail['nama_perusahaan'])}\n"
        f"<b>Unit:</b> {esc(detail['unit_pelaksana'])}\n"
        f"<b>Status:</b> <code>{esc(detail['status'])}</code>\n"
        f"<b>Jadwal:</b> {esc(detail['tgl_mulai'])} s/d {esc(detail['tgl_selesai'])}\n\n"
        f"<b>Approval Status:</b>\n{format_checklist(detail['approvals'])}\n\n"
        f"🔗 <a href=\"{esc(detail['url'])}\">Buka Detail Permit</a>"
    )


def build_level_update_msg(detail: dict, newly_approved: list[dict]) -> str:
    approved_count = sum(1 for a in detail["approvals"] if a["state"] == "approved")
    total_count = len(detail["approvals"])
    new_lines = "\n".join(
        f"• <b>{esc(a['role'])}</b> ({esc(a['pic'])}) — <code>{esc(a['raw_status'])}</code>"
        for a in newly_approved
    )
    return (
        f"☑️ <b>Permit Level Approved (+{len(newly_approved)})</b>\n"
        f"<b>No. Form:</b> <code>{esc(detail['nomor_formulir'])}</code>\n"
        f"<b>Pekerjaan:</b> {esc(detail['nama_pekerjaan'])}\n"
        f"<b>Unit:</b> {esc(detail['unit_pelaksana'])}\n\n"
        f"<b>Baru Disetujui:</b>\n{new_lines}\n\n"
        f"<b>Progress Approval ({approved_count}/{total_count}):</b>\n"
        f"{format_checklist(detail['approvals'])}\n\n"
        f"🔗 <a href=\"{esc(detail['url'])}\">Buka Detail Permit</a>"
    )


def build_complete_msg(detail: dict) -> str:
    return (
        f"🎉 <b>Working Permit Completely Approved</b>\n"
        f"<b>No. Form:</b> <code>{esc(detail['nomor_formulir'])}</code>\n"
        f"<b>Pekerjaan:</b> {esc(detail['nama_pekerjaan'])}\n"
        f"<b>Unit:</b> {esc(detail['unit_pelaksana'])}\n"
        f"<b>Status:</b> <code>{esc(detail['status'])}</code>\n\n"
        f"<b>Final Approval Sign-Off:</b>\n{format_checklist(detail['approvals'])}\n\n"
        f"🔗 <a href=\"{esc(detail['url'])}\">Buka Detail Permit</a>"
    )


def build_rejected_msg(detail: dict, rejected_items: list[dict]) -> str:
    rej_lines = "\n".join(
        f"• <b>{esc(a['role'])}</b> ({esc(a['pic'])}) — <code>{esc(a['raw_status'])}</code>"
        for a in rejected_items
    )
    reason_block = f"\n<b>Detail Penolakan:</b>\n{rej_lines}\n" if rej_lines else ""
    return (
        f"⚠️ <b>Working Permit Rejected / Revision Needed</b>\n"
        f"<b>No. Form:</b> <code>{esc(detail['nomor_formulir'])}</code>\n"
        f"<b>Pekerjaan:</b> {esc(detail['nama_pekerjaan'])}\n"
        f"<b>Status:</b> <code>{esc(detail['status'])}</code>\n"
        f"{reason_block}\n"
        f"<b>Approval Status:</b>\n{format_checklist(detail['approvals'])}\n\n"
        f"🔗 <a href=\"{esc(detail['url'])}\">Buka Detail Permit</a>"
    )


def is_terminal_status(status: str) -> bool:
    s = (status or "").strip().lower()
    return s in {"approved", "in progress", "done", "canceled", "cancelled"}


def read_table_rows(page) -> list[dict]:
    return page.eval_on_selector_all(
        "table >> nth=0 >> tbody tr",
        """trs => trs.map(tr => {
            const tds = Array.from(tr.querySelectorAll('td'));
            const link = tr.querySelector('a[href*="/working_permits/"]');
            return {
                tanggal: tds[2] ? tds[2].innerText.trim() : '',
                pengawas: tds[3] ? tds[3].innerText.trim() : '',
                href: link ? link.href : ''
            };
        })""",
    )


def find_permit_by_target(page, target: str, config: dict) -> dict | None:
    target_norm = target.strip().lower()

    # Case 1: Full URL passed directly
    if "/working_permits/" in target_norm:
        url = target.strip()
        if not url.startswith("http"):
            url = f"{BASE_URL}/{url.lstrip('/')}"
        return parse_detail_page(page, url)

    # Case 2: Form number (e.g. 0032/25002540/XII/2026)
    # 2A: Try searching directly via q box first
    page.goto(PERMITS_URL, wait_until="networkidle", timeout=60000)
    q_input = page.locator('input[name="q"]').first
    if q_input.count() > 0:
        q_input.fill(target.strip())
        page.locator('input[type="submit"][value="Cari"], input[type="submit"]:visible').first.click()
        page.wait_for_load_state("networkidle", timeout=60000)
        page.wait_for_timeout(1200)

        for r in read_table_rows(page)[:10]:
            if r["href"]:
                detail = parse_detail_page(page, r["href"])
                if detail["nomor_formulir"].strip().lower() == target_norm:
                    return detail

    # 2B: Fallback scan across all statuses filtered by company/supervisors
    match_terms = config.get("supervisors", []) + config.get("company_keywords", [])
    max_watch_pages = int(config.get("max_watch_scan_pages", 40))

    page.goto(PERMITS_URL, wait_until="networkidle", timeout=60000)
    candidate_urls = []
    seen = set()

    for _ in range(max_watch_pages):
        rows = read_table_rows(page)
        if not rows:
            break

        for r in rows:
            if r["href"] and r["href"] not in seen and matches_any(r["pengawas"], match_terms):
                seen.add(r["href"])
                candidate_urls.append(r["href"])

        next_link = page.locator(".pagination a[rel='next'], .pagination a:has-text('›')").first
        if next_link.count() == 0 or not next_link.is_visible():
            break
        next_link.click()
        page.wait_for_load_state("networkidle", timeout=60000)
        page.wait_for_timeout(1000)

    print(f"/watch fallback scanning {len(candidate_urls)} company candidate(s)...")
    for url in candidate_urls:
        detail = parse_detail_page(page, url)
        if detail["nomor_formulir"].strip().lower() == target_norm:
            return detail

    return None


def discover_candidate_urls(page, config: dict) -> list[str]:
    supervisors = config.get("supervisors", [])
    company_keywords = config.get("company_keywords", [])
    match_terms = supervisors + company_keywords
    lookback_days = int(config.get("lookback_days", 30))
    max_pages = int(config.get("max_scan_pages", 25))
    cutoff_date = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).strftime("%Y-%m-%d")

    page.goto(PERMITS_URL, wait_until="networkidle", timeout=60000)

    status_select = page.locator('select[name="status_id"]')
    if status_select.count() > 0:
        status_select.select_option(label="Waiting Approval")
        page.locator('input[type="submit"][value="Cari"], input[type="submit"]:visible').first.click()
        page.wait_for_load_state("networkidle", timeout=60000)
        page.wait_for_timeout(1500)

    found_urls = []
    seen = set()

    for page_num in range(1, max_pages + 1):
        rows = read_table_rows(page)
        if not rows:
            break

        oldest_date_on_page = None
        for r in rows:
            tgl = r["tanggal"]
            if re.match(r"^\d{4}-\d{2}-\d{2}$", tgl):
                if oldest_date_on_page is None or tgl < oldest_date_on_page:
                    oldest_date_on_page = tgl

            if r["href"] and r["href"] not in seen and matches_any(r["pengawas"], match_terms):
                seen.add(r["href"])
                found_urls.append(r["href"])

        if oldest_date_on_page and oldest_date_on_page < cutoff_date:
            print(f"Reached cutoff date ({oldest_date_on_page} < {cutoff_date}) on page {page_num}.")
            break

        next_link = page.locator(".pagination a[rel='next'], .pagination a:has-text('›')").first
        if next_link.count() == 0 or not next_link.is_visible():
            break

        next_link.click()
        page.wait_for_load_state("networkidle", timeout=60000)
        page.wait_for_timeout(1200)

    return found_urls


def handle_watch_command(page, config: dict, state: dict, target: str) -> bool:
    matched_url = resolve_watch_target(page, target, config, state)
    detail = find_permit_by_target(page, matched_url, config) if matched_url else None
    if not detail:
        send_telegram(
            f"❌ Could not find permit <code>{esc(target)}</code> in recent pages.\n"
            f"Try sending the full URL instead: <code>/watch https://hsse.pln.co.id/working_permits/...</code>"
        )
        return False

    pid = detail["id"]
    terminal = is_terminal_status(detail["status"])
    state[pid] = {
        **detail,
        "pinned": True,
        "archived": terminal,
        "last_checked": datetime.now(timezone.utc).isoformat(),
    }

    header = (
        "📌 <b>Permit Found &amp; Saved</b> (already finalized)"
        if terminal
        else "📌 <b>Now Watching Working Permit</b>"
    )
    send_telegram(build_new_permit_msg(detail, header=header))
    return True


def main() -> None:
    config = load_json(CONFIG_FILE, {})
    state = load_json(STATE_FILE, {})
    is_initial_baseline = len(state) == 0
    state_changed = False

    company_keywords = config.get("company_keywords", [])
    notifications = []

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(viewport={"width": 1366, "height": 768})
        page = context.new_page()

        login_portal(page)

        # Handle /watch command directly if triggered via Telegram
        if EVENT_NAME == "repository_dispatch" and CMD_NAME == "watch" and CMD_TARGET:
            print(f"Running /watch lookup for: {CMD_TARGET}")
            state_changed = handle_watch_command(page, config, state, CMD_TARGET)
            browser.close()
            if state_changed:
                save_json(STATE_FILE, state)
            return

        # Standard discovery + active tracking (runs on schedule, manual dispatch, or /check)
        candidate_urls = discover_candidate_urls(page, config)
        for url in config.get("watch_urls", []):
            if url and url not in candidate_urls:
                candidate_urls.append(url)

        urls_to_check = list(candidate_urls)
        for pid, entry in state.items():
            if not entry.get("archived", False) and entry.get("url") not in urls_to_check:
                urls_to_check.append(entry["url"])

        print(f"Checking {len(urls_to_check)} candidate/active permit(s)...")

        for url in urls_to_check:
            pid = extract_permit_id(url)
            existing = state.get(pid)

            detail = parse_detail_page(page, url)

            if existing is None and company_keywords:
                if not matches_any(detail["nama_perusahaan"], company_keywords):
                    print(f"Skipping {pid}: Nama Perusahaan '{detail['nama_perusahaan']}' did not match.")
                    continue

            prev_approvals = (
                {a["key"]: a["state"] for a in existing.get("approvals", [])}
                if existing
                else {}
            )
            prev_status = existing.get("status", "") if existing else ""

            newly_approved = [
                a
                for a in detail["approvals"]
                if a["state"] == "approved" and prev_approvals.get(a["key"]) != "approved"
            ]
            newly_rejected = [
                a
                for a in detail["approvals"]
                if a["state"] == "rejected" and prev_approvals.get(a["key"]) != "rejected"
            ]

            terminal = is_terminal_status(detail["status"])
            status_lower = detail["status"].strip().lower()
            prev_status_lower = prev_status.strip().lower()

            if existing is None:
                if not is_initial_baseline and not terminal:
                    notifications.append(build_new_permit_msg(detail))
                state_changed = True
            else:
                if terminal and not is_terminal_status(prev_status):
                    if status_lower in {"approved", "in progress", "done"}:
                        notifications.append(build_complete_msg(detail))
                    state_changed = True
                elif (
                    any(w in status_lower for w in ("reject", "ditolak", "revisi"))
                    and status_lower != prev_status_lower
                ) or newly_rejected:
                    notifications.append(build_rejected_msg(detail, newly_rejected))
                    state_changed = True
                elif newly_approved:
                    notifications.append(build_level_update_msg(detail, newly_approved))
                    state_changed = True
                elif detail["status"] != prev_status or len(detail["approvals"]) != len(prev_approvals):
                    state_changed = True

            state[pid] = {
                **detail,
                "pinned": existing.get("pinned", False) if existing else False,
                "archived": terminal,
                "last_checked": datetime.now(timezone.utc).isoformat(),
            }

        browser.close()

    if state_changed:
        save_json(STATE_FILE, state)
        print(f"Updated {STATE_FILE} ({len(state)} total permits tracked).")

    if is_initial_baseline:
        print(f"Initial baseline recorded ({len(state)} permits). No alerts sent on first run.")
    else:
        for msg in notifications:
            send_telegram(msg)
        print(f"Sent {len(notifications)} Telegram notification(s).")

        if EVENT_NAME == "repository_dispatch" and CMD_NAME == "check" and not notifications:
            active_count = sum(1 for p in state.values() if not p.get("archived", False))
            send_telegram(
                f"✅ <b>Live Check Complete</b>\n"
                f"No new approval changes across <b>{active_count}</b> active permit(s)."
            )


if __name__ == "__main__":
    main()
