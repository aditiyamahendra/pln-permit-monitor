import html
import json
import os
import re
from datetime import datetime, timedelta, timezone
import requests
from playwright.sync_api import sync_playwright

PORTAL_USER = os.environ["PORTAL_USER"]
PORTAL_PASS = os.environ["PORTAL_PASS"]
TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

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
            # Approval rows have 3 columns: [Role, PIC Name, Status/Timestamp]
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


def build_new_permit_msg(detail: dict) -> str:
    return (
        f"🆕 <b>New Working Permit Submitted</b>\n"
        f"<b>No. Form:</b> <code>{esc(detail['nomor_formulir'])}</code>\n"
        f"<b>Pekerjaan:</b> {esc(detail['nama_pekerjaan'])}\n"
        f"<b>Perusahaan:</b> {esc(detail['nama_perusahaan'])}\n"
        f"<b>Unit:</b> {esc(detail['unit_pelaksana'])}\n"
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


def discover_candidate_urls(page, config: dict) -> list[str]:
    supervisors = config.get("supervisors", [])
    company_keywords = config.get("company_keywords", [])
    match_terms = supervisors + company_keywords
    lookback_days = int(config.get("lookback_days", 30))
    max_pages = int(config.get("max_scan_pages", 25))
    cutoff_date = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).strftime("%Y-%m-%d")

    page.goto(PERMITS_URL, wait_until="networkidle", timeout=60000)

    # Filter by Status = Waiting Approval across all regions
    status_select = page.locator('select[name="status_id"]')
    if status_select.count() > 0:
        status_select.select_option(label="Waiting Approval")
        page.locator('input[type="submit"][value="Cari"], input[type="submit"]:visible').first.click()
        page.wait_for_load_state("networkidle", timeout=60000)
        page.wait_for_timeout(1500)

    found_urls = []
    seen = set()

    for page_num in range(1, max_pages + 1):
        rows = page.eval_on_selector_all(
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


def is_terminal_status(status: str) -> bool:
    s = (status or "").strip().lower()
    return s in {"approved", "in progress", "done", "canceled", "cancelled"}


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

        # 1. Login
        page.goto(BASE_URL, wait_until="networkidle", timeout=60000)
        page.locator('input[name="username"]').fill(PORTAL_USER)
        page.locator('input[name="password"]').fill(PORTAL_PASS)
        page.locator('button[type="submit"]').first.click()
        page.wait_for_load_state("networkidle", timeout=60000)

        swal_btn = page.locator("button.swal2-confirm").first
        if swal_btn.is_visible():
            swal_btn.click()
            page.wait_for_timeout(500)

        # 2. Discover new company permits + combine with active tracked permits
        candidate_urls = discover_candidate_urls(page, config)
        for url in config.get("watch_urls", []):
            if url and url not in candidate_urls:
                candidate_urls.append(url)

        urls_to_check = list(candidate_urls)
        for pid, entry in state.items():
            if not entry.get("archived", False) and entry.get("url") not in urls_to_check:
                urls_to_check.append(entry["url"])

        print(f"Checking {len(urls_to_check)} candidate/active permit(s)...")

        # 3. Inspect each permit detail page and compute state diffs
        for url in urls_to_check:
            pid = extract_permit_id(url)
            existing = state.get(pid)

            detail = parse_detail_page(page, url)

            # Confirm company ownership on new discoveries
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
                # Newly discovered permit
                if not is_initial_baseline and not terminal:
                    notifications.append(build_new_permit_msg(detail))
                state_changed = True
            else:
                # Existing tracked permit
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


if __name__ == "__main__":
    main()