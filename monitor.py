from pathlib import Path
import html
import json
import os
import re
from datetime import datetime, timedelta, timezone
import requests
import asyncio
from playwright.async_api import async_playwright

def _is_pengawas_k3(item) -> bool:
    if isinstance(item, dict):
        role = str(item.get("role") or item.get("key") or "")
    else:
        role = str(item)
    return "pengawas k3" in role.lower()


def _order_k3_last(items):
    if not isinstance(items, list):
        return items
    return sorted(items, key=lambda x: 1 if _is_pengawas_k3(x) else 0)


async def resolve_watch_target(page, target: str, config: dict | None=None, state: dict | None=None, max_pages: int=10) -> str | None:
    import json as _json
    import re as _re
    from pathlib import Path as _Path
    if config is None:
        p_cfg = _Path('config.json')
        config = _json.loads(p_cfg.read_text(encoding='utf-8')) if p_cfg.exists() else {}
    if state is None:
        p_st = _Path('state.json')
        state = _json.loads(p_st.read_text(encoding='utf-8')) if p_st.exists() else {}
    raw = target.strip()
    m = _re.search('(https?://hsse\\.pln\\.co\\.id/working_permits/[A-Za-z0-9_-]+|/working_permits/[A-Za-z0-9_-]+)', raw)
    if m:
        url = m.group(1)
        return url if url.startswith('http') else f'https://hsse.pln.co.id{url}'
    norm_target = raw.lower()
    is_form_number = '/' in norm_target
    for url, info in state.items():
        if norm_target == str(info.get('nomor_formulir', '')).lower():
            return url
        if not is_form_number and norm_target in str(info.get('nama_pekerjaan', '')).lower():
            return url
    await page.goto('https://hsse.pln.co.id/working_permits', wait_until='domcontentloaded')
    company_keywords = [k.lower() for k in config.get('company_keywords', ['guntur jaya makmur'])]
    search_term = config.get('company_keywords', ['Guntur Jaya Makmur'])[0] if is_form_number else raw
    for sel in ['input[type="search"]', 'input[placeholder*="Cari" i]', 'input[placeholder*="Search" i]', 'input[wire\\:model*="search" i]', 'input[wire\\:model\\.live*="search" i]', 'input[wire\\:model\\.debounce*="search" i]']:
        box = page.locator(sel).first
        if await box.count() > 0 and await box.is_visible():
            await box.fill('')
            await box.fill(search_term)
            await page.wait_for_timeout(2500)
            break
    candidate_urls = []
    for _ in range(max_pages):
        rows = page.locator('table tbody tr')
        for i in range(await rows.count()):
            row = rows.nth(i)
            row_text = (await row.inner_text()).lower()
            link = row.locator('a[href*="/working_permits/"]').first
            if await link.count() == 0:
                continue
            href = await link.get_attribute('href') or ''
            full_url = href if href.startswith('http') else f'https://hsse.pln.co.id{href}'
            if not is_form_number and norm_target in row_text:
                return full_url
            if is_form_number and any((k in row_text for k in company_keywords)):
                if full_url not in state and full_url not in candidate_urls:
                    candidate_urls.append(full_url)
        next_btn = page.locator('a[rel="next"], button[wire\\:click*="nextPage"]').first
        if await next_btn.count() > 0 and await next_btn.is_enabled():
            await next_btn.click()
            await page.wait_for_timeout(2000)
        else:
            break
    for url in candidate_urls:
        await page.goto(url, wait_until='domcontentloaded')
        detail_text = (await page.locator('table').first.inner_text()).lower()
        if norm_target in detail_text:
            return url
    return None
PORTAL_USER = os.environ.get('PORTAL_USER', '').strip()
PORTAL_PASS = os.environ.get('PORTAL_PASS', '').strip()
TELEGRAM_TOKEN = os.environ['TELEGRAM_TOKEN']
TELEGRAM_CHAT_ID = os.environ['TELEGRAM_CHAT_ID']
EVENT_NAME = os.environ.get('EVENT_NAME', 'schedule')
CMD_NAME = os.environ.get('CMD_NAME', '').strip().lower()
CMD_TARGET = os.environ.get('CMD_TARGET', '').strip()
BASE_URL = 'https://hsse.pln.co.id'
PERMITS_URL = f'{BASE_URL}/working_permits'
CONFIG_FILE = 'config.json'
STATE_FILE = 'state.json'

def load_json(path: str, default):
    if os.path.exists(path):
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    return default

def save_json(path: str, data) -> None:
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

TEXTS = {
    "en": {
        "new_header": "🆕 <b>New Working Permit Submitted</b>",
        "level_header": "☑️ <b>Permit Level Approved (+{cnt})</b>",
        "complete_header": "🎉 <b>Working Permit Completely Approved</b>",
        "rejected_header": "⚠️ <b>Working Permit Rejected / Revision Needed</b>",
        "lbl_form": "Form No.:",
        "lbl_job": "Work:",
        "lbl_loc": "Location:",
        "lbl_company": "Company:",
        "lbl_unit": "Unit:",
        "lbl_status": "Status:",
        "lbl_schedule": "Schedule:",
        "lbl_to": "to",
        "lbl_owner": "Account / Supervisor:",
        "lbl_approval_status": "Approval Status:",
        "lbl_newly_approved": "Newly Approved:",
        "lbl_approval_progress": "Approval Progress ({done}/{total}):",
        "lbl_final_signoff": "Final Approval Sign-Off:",
        "lbl_rejection_detail": "Rejection Details:",
        "lbl_open_detail": "Open Detail",
        "lbl_open_permit_detail": "Open Permit Detail",
        "lbl_pending": "Pending",
        "lbl_no_stages": "<i>No approval stages listed</i>",
        "lbl_valid": "Valid:",
        "lbl_expires": "Expires:",
        "exp_48h_header": "⏳ <b>Expiring in ~2 Days (H-2)</b>",
        "exp_24h_header": "⚠️ <b>Expiring Tomorrow (H-1)</b>",
        "exp_action": "👉 Extend the permit if work continues, or complete <b>Pengawas K3</b> close-out once finished.",
        "overdue_header": "🚨 <b>Overdue Close-Out — Pengawas K3 Needed</b>",
        "overdue_note": "<i>(status still <code>In Progress</code>)</i>",
        "overdue_action": "👉 Please complete close-out approval by <b>Pengawas K3</b>.",
        "pdf_not_found": "❌ Could not find permit <code>{target}</code> to export PDF.\nTry sending the exact form number or full permit URL.",
        "pdf_not_ready": "⚠️ PDF is not available yet for <code>{target}</code>.\nCurrent status: <code>{status}</code> (PDF export becomes available once status reaches In Progress / Approved).",
        "pdf_failed": "⚠️ <b>Failed to fetch PDF</b> for <code>{target}</code>.\nInspekta portal timed out or did not respond. Please try again shortly.",
        "pdf_redownload": "📥 Re-download PDF",
        "scan_warn": "⚠️ <b>Inspekta Login/Scan Warning ({label})</b>\n<code>{err}</code>",
        "user_not_found": "❌ User <code>{target}</code> not found in configured accounts.",
        "lic_alert_m6": "🟡 <b>K3 License Expiring in ≤6 Months (M-6)</b>\n<b>{label}</b> — {lic}\n📅 Expires: <code>{exp}</code> ({days} days left)\n👉 Start renewal preparation soon.",
        "lic_alert_m4": "🟠 <b>K3 License Expiring in ≤4 Months (M-4)</b>\n<b>{label}</b> — {lic}\n📅 Expires: <code>{exp}</code> ({days} days left)\n👉 Please submit renewal paperwork.",
        "lic_alert_m3": "🔴 <b>K3 License Expiring in ≤3 Months (M-3)</b>\n<b>{label}</b> — {lic}\n📅 Expires: <code>{exp}</code> ({days} days left)\n👉 Urgent: follow up renewal immediately.",
        "lic_alert_expired": "🚨 <b>K3 License EXPIRED</b>\n<b>{label}</b> — {lic}\n📅 Expired: <code>{exp}</code> ({days} days ago)\n👉 Do not assign as active Pengawas K3 until renewed.",
    },
    "id": {
        "new_header": "🆕 <b>Working Permit Baru Diajukan</b>",
        "level_header": "☑️ <b>Persetujuan Naik Level (+{cnt})</b>",
        "complete_header": "🎉 <b>Working Permit Disetujui Sepenuhnya</b>",
        "rejected_header": "⚠️ <b>Working Permit Ditolak / Perlu Revisi</b>",
        "lbl_form": "No. Form:",
        "lbl_job": "Pekerjaan:",
        "lbl_loc": "Lokasi Kerja:",
        "lbl_company": "Perusahaan:",
        "lbl_unit": "Unit:",
        "lbl_status": "Status:",
        "lbl_schedule": "Jadwal:",
        "lbl_to": "s/d",
        "lbl_owner": "Akun / Pengawas:",
        "lbl_approval_status": "Status Approval:",
        "lbl_newly_approved": "Baru Disetujui:",
        "lbl_approval_progress": "Progress Approval ({done}/{total}):",
        "lbl_final_signoff": "Persetujuan Akhir:",
        "lbl_rejection_detail": "Detail Penolakan:",
        "lbl_open_detail": "Buka Detail",
        "lbl_open_permit_detail": "Buka Detail Permit",
        "lbl_pending": "Menunggu",
        "lbl_no_stages": "<i>Belum ada tahap approval</i>",
        "lbl_valid": "Berlaku:",
        "lbl_expires": "Berakhir:",
        "exp_48h_header": "⏳ <b>Akan Berakhir ~2 Hari Lagi (H-2)</b>",
        "exp_24h_header": "⚠️ <b>Berakhir Besok (H-1)</b>",
        "exp_action": "👉 Perpanjang izin jika pekerjaan berlanjut, atau lakukan close-out <b>Pengawas K3</b> setelah selesai.",
        "overdue_header": "🚨 <b>Lewat Jatuh Tempo — Perlu Close-Out Pengawas K3</b>",
        "overdue_note": "<i>(status masih <code>In Progress</code>)</i>",
        "overdue_action": "👉 Segera selesaikan approval penutupan oleh <b>Pengawas K3</b>.",
        "pdf_not_found": "❌ Izin <code>{target}</code> tidak ditemukan untuk ekspor PDF.\nCoba kirim nomor formulir lengkap atau URL izin.",
        "pdf_not_ready": "⚠️ PDF belum tersedia untuk <code>{target}</code>.\nStatus saat ini: <code>{status}</code> (PDF tersedia setelah status In Progress / Approved).",
        "pdf_failed": "⚠️ <b>Gagal mengambil PDF</b> untuk <code>{target}</code>.\nPortal Inspekta timeout atau tidak merespons. Silakan coba beberapa saat lagi.",
        "pdf_redownload": "📥 Unduh Ulang PDF",
        "scan_warn": "⚠️ <b>Peringatan Login/Scan Inspekta ({label})</b>\n<code>{err}</code>",
        "user_not_found": "❌ Pengguna <code>{target}</code> tidak ditemukan di daftar akun.",
        "lic_alert_m6": "🟡 <b>Lisensi K3 Berakhir ≤6 Bulan (M-6)</b>\n<b>{label}</b> — {lic}\n📅 Berakhir: <code>{exp}</code> ({days} hari lagi)\n👉 Mulai siapkan perpanjangan lisensi.",
        "lic_alert_m4": "🟠 <b>Lisensi K3 Berakhir ≤4 Bulan (M-4)</b>\n<b>{label}</b> — {lic}\n📅 Berakhir: <code>{exp}</code> ({days} hari lagi)\n👉 Segera ajukan proses perpanjangan.",
        "lic_alert_m3": "🔴 <b>Lisensi K3 Berakhir ≤3 Bulan (M-3)</b>\n<b>{label}</b> — {lic}\n📅 Berakhir: <code>{exp}</code> ({days} hari lagi)\n👉 Mendesak: segera tindak lanjuti perpanjangan.",
        "lic_alert_expired": "🚨 <b>Lisensi K3 KEDALUWARSA</b>\n<b>{label}</b> — {lic}\n📅 Berakhir: <code>{exp}</code> ({days} hari lalu)\n👉 Jangan ditugaskan sebagai Pengawas K3 aktif sebelum diperpanjang.",
    },
}


def get_lang() -> str:
    try:
        lang = str(load_json(CONFIG_FILE, {}).get("lang") or "en").lower()
        return lang if lang in TEXTS else "en"
    except Exception:
        return "en"


def t(key: str, **kwargs) -> str:
    table = TEXTS[get_lang()]
    s = table.get(key) or TEXTS["en"][key]
    return s.format(**kwargs) if kwargs else s


def send_telegram(message: str, reply_markup: dict | None = None) -> None:
    import time
    url = f'https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage'
    payload = {
        'chat_id': TELEGRAM_CHAT_ID,
        'text': message,
        'parse_mode': 'HTML',
        'disable_web_page_preview': True,
    }
    if reply_markup:
        payload['reply_markup'] = reply_markup
    for attempt in range(1, 4):
        try:
            resp = requests.post(url, json=payload, timeout=20)
            if resp.ok:
                return
            print(f'Telegram API error ({resp.status_code}): {resp.text}', flush=True)
            if resp.status_code < 500:
                return
        except requests.RequestException as e:
            print(f'Telegram send attempt {attempt}/3 failed: {e}', flush=True)
        if attempt < 3:
            time.sleep(attempt * 2)


def send_telegram_document(
    pdf_bytes: bytes,
    filename: str,
    caption: str = "",
    reply_markup: dict | None = None,
) -> str | None:
    token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    chat_ids = [c.strip() for c in os.environ.get("TELEGRAM_CHAT_ID", "").split(",") if c.strip()]
    if not token or not chat_ids:
        print("[telegram] Missing TELEGRAM_TOKEN or TELEGRAM_CHAT_ID; skipping PDF upload.")
        return None

    cached_file_id = None
    url = f"https://api.telegram.org/bot{token}/sendDocument"
    for cid in chat_ids:
        data = {"chat_id": cid, "parse_mode": "HTML"}
        if caption:
            data["caption"] = caption
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup)
        try:
            if cached_file_id:
                data["document"] = cached_file_id
                resp = requests.post(url, data=data, timeout=30)
            else:
                files = {"document": (filename, pdf_bytes, "application/pdf")}
                resp = requests.post(url, data=data, files=files, timeout=45)
            rj = resp.json()
            if rj.get("ok"):
                fid = rj.get("result", {}).get("document", {}).get("file_id")
                if fid and not cached_file_id:
                    cached_file_id = fid
            else:
                print(f"[telegram] sendDocument failed for {cid}: {rj}")
        except Exception as e:
            print(f"[telegram] sendDocument error for {cid}: {e}")
    return cached_file_id


def build_pdf_filename(detail: dict) -> str:
    form_no = str(detail.get('nomor_formulir') or '').strip()
    if form_no and form_no != '-':
        safe = re.sub(r'[^A-Za-z0-9._-]+', '-', form_no).strip('-')
        if safe:
            return f'WP_{safe}.pdf'
    return f"Working_Permit-{detail.get('id', 'permit')}.pdf"


WIB = timezone(timedelta(hours=7))


def wib_now() -> datetime:
    return datetime.now(WIB)


def parse_wib_dt(val: str):
    s = str(val or "").strip()
    if not s or s == "-":
        return None

    tz = wib_now().tzinfo
    def _build(y, mo, d, hh=0, mm=0, ss=0):
        try:
            dt = datetime(int(y), int(mo), int(d), int(hh), int(mm), int(ss))
            return dt.replace(tzinfo=tz) if tz else dt
        except ValueError:
            return None

    # 1. YYYY-MM-DD or YYYY/MM/DD
    m = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?", s)
    if m:
        return _build(m.group(1), m.group(2), m.group(3), m.group(4) or 0, m.group(5) or 0, m.group(6) or 0)

    # 2. DD-MM-YYYY or DD/MM/YYYY
    m = re.match(r"^(\d{1,2})[-/](\d{1,2})[-/](\d{4})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?", s)
    if m:
        return _build(m.group(3), m.group(2), m.group(1), m.group(4) or 0, m.group(5) or 0, m.group(6) or 0)

    # 3. DD Mon YYYY (English & Indonesian month names)
    months = {
        "jan": 1, "januari": 1, "january": 1,
        "feb": 2, "februari": 2, "february": 2,
        "mar": 3, "maret": 3, "march": 3,
        "apr": 4, "april": 4,
        "mei": 5, "may": 5,
        "jun": 6, "juni": 6, "june": 6,
        "jul": 7, "juli": 7, "july": 7,
        "agu": 8, "agt": 8, "agustus": 8, "aug": 8, "august": 8,
        "sep": 9, "sept": 9, "september": 9,
        "okt": 10, "oktober": 10, "oct": 10, "october": 10,
        "nov": 11, "nop": 11, "november": 11, "nopember": 11,
        "des": 12, "desember": 12, "dec": 12, "december": 12,
    }
    m = re.match(r"^(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?", s)
    if m:
        mo = months.get(m.group(2).lower())
        if mo:
            return _build(m.group(3), mo, m.group(1), m.group(4) or 0, m.group(5) or 0, m.group(6) or 0)

    return None


def get_session_path(username: str) -> Path:
    safe = re.sub(r"[^a-zA-Z0-9_.-]", "_", str(username or "default"))
    return Path(".sessions") / f"{safe}.json"


def update_pending_tracker(existing: dict | None, entry: dict) -> None:
    approvals = _order_k3_last(entry.get("approvals") or [])
    next_pending = next((a.get("role") or a.get("key") for a in approvals if a.get("state") != "approved"), "")
    entry["pending_role"] = next_pending
    if not next_pending:
        entry["pending_since"] = ""
        return
    if existing and existing.get("pending_role") == next_pending and existing.get("pending_since"):
        entry["pending_since"] = existing["pending_since"]
    else:
        entry["pending_since"] = wib_now().strftime("%Y-%m-%d %H:%M:%S")


def check_license_expiry_alerts(config: dict) -> bool:
    lics = config.get("licenses") or []
    if not lics:
        return False
    today = wib_now().date()
    changed = False
    for lic in lics:
        exp = str(lic.get("expires") or "").strip()
        try:
            exp_date = datetime.strptime(exp, "%Y-%m-%d").date()
        except ValueError:
            continue
        days_left = (exp_date - today).days
        notified = set(lic.get("notified") or [])
        lbl = esc(lic.get("label") or "-")
        lname = esc(lic.get("license_name") or "-")
        key = msg = None
        if days_left <= 0 and "expired" not in notified:
            key = "expired"
            msg = t("lic_alert_expired", label=lbl, lic=lname, exp=esc(exp), days=abs(days_left))
        elif 0 < days_left <= 90 and "m3" not in notified:
            key = "m3"
            msg = t("lic_alert_m3", label=lbl, lic=lname, exp=esc(exp), days=days_left)
        elif 90 < days_left <= 120 and "m4" not in notified:
            key = "m4"
            msg = t("lic_alert_m4", label=lbl, lic=lname, exp=esc(exp), days=days_left)
        elif 120 < days_left <= 180 and "m6" not in notified:
            key = "m6"
            msg = t("lic_alert_m6", label=lbl, lic=lname, exp=esc(exp), days=days_left)
        if key and msg:
            send_telegram(msg)
            notified.add(key)
            lic["notified"] = sorted(notified)
            changed = True
    return changed


def check_expiry_and_closeout_alerts(entry: dict) -> bool:
    if str(entry.get("status") or "").strip().lower() != "in progress":
        return False
    end_dt = parse_wib_dt(entry.get("tgl_selesai", ""))
    if not end_dt:
        return False

    now = wib_now()
    hours_left = (end_dt - now).total_seconds() / 3600.0
    notified = set(entry.get("notified_alerts") or [])
    changed = False

    form_no = esc(entry.get("nomor_formulir") or entry.get("id") or "-")
    job = esc(entry.get("nama_pekerjaan") or "-")
    owner = esc(entry.get("account_label") or entry.get("pengawas") or "-")
    end_label = esc(end_dt.strftime("%d %b %Y %H:%M"))
    url = esc(entry.get("url") or BASE_URL)

    if 24 < hours_left <= 48 and "48h" not in notified:
        send_telegram(
            f"{t('exp_48h_header')}\n"
            f"<code>{form_no}</code> · <b>{owner}</b>\n"
            f"<b>{job}</b>\n{format_lokasi_compact(entry)}\n"
            f"⏰ <b>{t('lbl_expires')}</b> <code>{end_label} WIB</code>\n"
            f"{t('exp_action')}\n"
            f"🔗 <a href=\"{url}\">{t('lbl_open_detail')}</a>"
        )
        notified.add("48h")
        changed = True
    elif 0 < hours_left <= 24 and "24h" not in notified:
        send_telegram(
            f"{t('exp_24h_header')}\n"
            f"<code>{form_no}</code> · <b>{owner}</b>\n"
            f"<b>{job}</b>\n{format_lokasi_compact(entry)}\n"
            f"⏰ <b>{t('lbl_expires')}</b> <code>{end_label} WIB</code>\n"
            f"{t('exp_action')}\n"
            f"🔗 <a href=\"{url}\">{t('lbl_open_detail')}</a>"
        )
        notified.add("24h")
        changed = True
    elif hours_left <= 0 and "overdue" not in notified:
        send_telegram(
            f"{t('overdue_header')}\n"
            f"<code>{form_no}</code> · <b>{owner}</b>\n"
            f"<b>{job}</b>\n{format_lokasi_compact(entry)}\n"
            f"⏰ <b>{t('lbl_expires')}</b> <code>{end_label} WIB</code> {t('overdue_note')}\n"
            f"{t('overdue_action')}\n"
            f"🔗 <a href=\"{url}\">{t('lbl_open_detail')}</a>"
        )
        notified.add("overdue")
        changed = True

    if changed:
        entry["notified_alerts"] = sorted(notified)
    return changed


def maybe_send_morning_digest(state: dict, config: dict) -> bool:
    now = wib_now()
    if now.hour < 7:
        return False
    today_str = now.strftime("%Y-%m-%d")
    if config.get("last_digest_date") == today_str:
        return False

    active_permits = [v for v in state.values() if not v.get("archived")]
    in_progress = [v for v in active_permits if str(v.get("status") or "").strip().lower() == "in progress"]
    waiting = [
        v for v in active_permits
        if str(v.get("status") or "").strip().lower() not in {"in progress", "approved", "done"}
    ]

    action_needed = []
    healthy_active = []
    for p in sorted(in_progress, key=lambda x: str(x.get("account_label") or "")):
        end_dt = parse_wib_dt(p.get("tgl_selesai", ""))
        if end_dt:
            rem_sec = (end_dt - now).total_seconds()
            if rem_sec <= 48 * 3600:
                if rem_sec <= 0:
                    overdue_d = max(1, int((-rem_sec) // 86400))
                    badge = f"Overdue Close-Out ({overdue_d}d)"
                elif rem_sec <= 24 * 3600:
                    badge = "Ends today"
                else:
                    badge = "Expiring in 2d"
                action_needed.append((p, badge))
            else:
                days_left = max(1, int((rem_sec + 86399) // 86400))
                healthy_active.append((p, f"{days_left}d left"))
        else:
            healthy_active.append((p, "Active"))

    pills = []
    if action_needed:
        pills.append(f"{len(action_needed)} Action Needed")
    pills.append(f"{len(healthy_active)} Active")
    pills.append(f"{len(waiting)} Waiting")

    lines = [
        f"☀️ <b>Morning Field Digest — {now.strftime('%d %b %Y')}</b>",
        f"<code>{' · '.join(pills)}</code>\n",
    ]

    if action_needed:
        lines.append(f"🚨 <b>Action Needed ({len(action_needed)})</b>")
        for p, badge in action_needed:
            form_no = esc(p.get("nomor_formulir") or p.get("id"))
            owner = esc(p.get("account_label") or p.get("pengawas") or "-")
            job = esc((p.get("nama_pekerjaan") or "-")[:60])
            lok_s = format_lokasi_compact(p, "  ").rstrip(); lines.append(f"• <code>{form_no}</code> (<b>{owner}</b>) — <b>{badge}</b>\n  {job}" + (f"\n{lok_s}" if lok_s else ""))
        lines.append("")

    lines.append(f"🟢 <b>Active on Site ({len(healthy_active)})</b>")
    if not healthy_active:
        lines.append("• None")
    for p, badge in healthy_active:
        form_no = esc(p.get("nomor_formulir") or p.get("id"))
        owner = esc(p.get("account_label") or p.get("pengawas") or "-")
        job = esc((p.get("nama_pekerjaan") or "-")[:60])
        lok_s = format_lokasi_compact(p, "  ").rstrip(); lines.append(f"• <code>{form_no}</code> (<b>{owner}</b>) — <code>{badge}</code>\n  {job}" + (f"\n{lok_s}" if lok_s else ""))

    lines.append(f"\n⏳ <b>Waiting Approval ({len(waiting)})</b>")
    if not waiting:
        lines.append("• None")
    for p in sorted(waiting, key=lambda x: str(x.get("account_label") or "")):
        form_no = esc(p.get("nomor_formulir") or p.get("id"))
        owner = esc(p.get("account_label") or p.get("pengawas") or "-")
        job = esc((p.get("nama_pekerjaan") or "-")[:60])

        approvals = _order_k3_last(p.get("approvals") or [])
        next_stage = next((a for a in approvals if a.get("state") != "approved"), None)
        done_cnt = sum(1 for a in approvals if a.get("state") == "approved")
        tot_cnt = len(approvals)

        role_name = (
            p.get("pending_role")
            or (next_stage.get("role") or next_stage.get("key") if next_stage else "")
            or p.get("status")
            or "Pending"
        )
        progress_tag = f" ({done_cnt}/{tot_cnt})" if tot_cnt else ""

        wait_tag = ""
        since_dt = parse_wib_dt(p.get("pending_since") or p.get("last_changed") or p.get("first_seen") or "")
        if since_dt:
            hrs = int((now - since_dt).total_seconds() // 3600)
            if hrs >= 24:
                wait_tag = f" <i>({hrs // 24}d {hrs % 24}h)</i>"
            elif hrs >= 1:
                wait_tag = f" <i>({hrs}h)</i>"

        lines.append(
            f"• <code>{form_no}</code> (<b>{owner}</b>) → <b>{esc(role_name)}{progress_tag}</b>{wait_tag}\n" + format_lokasi_compact(p, "  ") +
            f"  {job}"
        )

    send_telegram("\n".join(lines))
    config["last_digest_date"] = today_str
    return True


def is_pdf_ready_status(status: str) -> bool:
    return str(status or '').strip().lower() in {'in progress', 'approved', 'done'}


def build_pdf_caption(entry: dict) -> str:
    form_no = esc(entry.get("nomor_formulir") or entry.get("id") or "-")
    job = esc(entry.get("nama_pekerjaan") or "-")
    owner = esc(entry.get("account_label") or entry.get("pengawas") or "-")
    s_dt = parse_wib_dt(entry.get("tgl_mulai", ""))
    e_dt = parse_wib_dt(entry.get("tgl_selesai", ""))
    if s_dt and e_dt:
        period = f"\n📅 {t('lbl_valid')} <code>{s_dt.strftime('%d %b %Y')} – {e_dt.strftime('%d %b %Y')}</code>"
    else:
        period = ""
    return (
        f"📄 <b>Working Permit PDF</b>\n"
        f"<code>{form_no}</code> · <b>{owner}</b>\n"
        f"<b>{job}</b>{chr(10) + format_lokasi_compact(entry).rstrip() if format_lokasi_compact(entry) else str()}{period}"
    )


async def fetch_permit_pdf(context, permit_id: str) -> bytes | None:
    pdf_url = f'{BASE_URL}/working_permit_pdf/{permit_id}'
    try:
        resp = await context.request.get(pdf_url, timeout=45000)
        if not resp.ok:
            print(f'[pdf:{permit_id}] HTTP {resp.status} from {pdf_url}', flush=True)
            return None
        data = await resp.body()
        if not data.startswith(b'%PDF'):
            print(f'[pdf:{permit_id}] Response was not a valid PDF ({len(data)} bytes)', flush=True)
            return None
        return data
    except Exception as e:
        print(f'[pdf:{permit_id}] Fetch error: {e}', flush=True)
        return None

def esc(text: str) -> str:
    return html.escape(str(text or '-'))

def matches_any(text: str, keywords: list[str]) -> bool:
    target = (text or '').strip().lower()
    if not target:
        return False
    return any((k.strip().lower() in target for k in keywords if k.strip()))

def extract_permit_id(url: str) -> str:
    return url.rstrip('/').split('/')[-1]

async def login_portal(page, username: str, password: str, session_path: Path | None = None) -> None:
    await goto_retry(page, BASE_URL)
    await page.wait_for_timeout(800)

    user_input = page.locator('input[name="username"]')
    if await user_input.count() == 0:
        swal = page.locator("button.swal2-confirm").first
        if await swal.is_visible():
            await swal.click()
        return

    await user_input.fill(username)
    await page.locator('input[name="password"]').fill(password)
    await page.locator('button[type="submit"]').first.click()
    await page.wait_for_load_state("networkidle", timeout=65000)
    swal = page.locator("button.swal2-confirm").first
    if await swal.is_visible():
        await swal.click()

    if session_path:
        try:
            session_path.parent.mkdir(parents=True, exist_ok=True)
            await page.context.storage_state(path=str(session_path))
        except Exception as e:
            print(f"[session] Could not save storage state: {e}")


async def parse_detail_page(page, url: str) -> dict:
    await goto_retry(page, url)
    await page.wait_for_timeout(1200)
    tables = await page.eval_on_selector_all('table', "tbls => tbls.map(t =>\n            Array.from(t.querySelectorAll('tbody tr')).map(tr =>\n                Array.from(tr.querySelectorAll('td')).map(td => td.innerText.trim().replace(/\\s+/g, ' '))\n            )\n        )")
    info = {}
    if len(tables) >= 1:
        for row in tables[0]:
            if len(row) >= 2:
                info[row[0].rstrip(':')] = row[1]
    approvals = []
    if len(tables) >= 2:
        for idx, row in enumerate(tables[1]):
            if len(row) >= 3:
                role, pic, raw_status = (row[0], row[1], row[2])
                lower_st = raw_status.lower()
                if 'approved' in lower_st:
                    state = 'approved'
                elif any((w in lower_st for w in ('reject', 'ditolak', 'revisi'))):
                    state = 'rejected'
                else:
                    state = 'pending'
                approvals.append({'key': f'{idx}:{role}|{pic}', 'role': role, 'pic': pic, 'raw_status': raw_status, 'state': state})
    return {'id': extract_permit_id(url), 'url': url, 'nomor_formulir': info.get('Nomor Formulir', '-'), 'nama_pekerjaan': info.get('Nama Pekerjaan', '-'), 'nama_perusahaan': info.get('Nama Perusahaan', '-'), 'unit_pelaksana': info.get('Unit Pelaksana', '-'), 'lokasi_kerja': info.get('Lokasi Kerja') or info.get('Lokasi') or '', 'status': info.get('Status', 'Waiting Approval'), 'tgl_mulai': info.get('Tgl/Jam Mulai', '-'), 'tgl_selesai': info.get('Tgl/Jam Selesai', '-'), 'pengawas': info.get('Dibuat oleh', '-'), 'approvals': _order_k3_last(approvals)}

def format_checklist(approvals: list[dict]) -> str:
    lines = []
    for item in _order_k3_last(approvals):
        role = esc(item['role'])
        raw = esc(item['raw_status'])
        if item['state'] == 'approved':
            lines.append(f'✅ {role} — <i>{raw}</i>')
        elif item['state'] == 'rejected':
            lines.append(f'❌ {role} — <i>{raw}</i>')
        else:
            lines.append(f"⏳ {role} — <i>{t('lbl_pending')}</i>")
    return '\n'.join(lines) if lines else t('lbl_no_stages')

def format_owner_line(detail: dict) -> str:
    acc_label = str(detail.get("account_label") or "").strip()
    pengawas = str(detail.get("pengawas") or "").strip()
    if acc_label and pengawas and acc_label.lower() not in pengawas.lower():
        return f"<b>{t('lbl_owner')}</b> {esc(acc_label)} ({esc(pengawas)})\n"
    owner = acc_label or pengawas
    return f"<b>{t('lbl_owner')}</b> {esc(owner)}\n" if owner else ""


def format_lokasi_line(detail: dict) -> str:
    lok = str(detail.get("lokasi_kerja") or "").strip()
    return f"<b>{t('lbl_loc')}</b> {esc(lok)}\n" if lok and lok != "-" else ""


def format_lokasi_compact(entry: dict, indent: str = "") -> str:
    lok = str(entry.get("lokasi_kerja") or "").strip()
    return f"{indent}📍 {esc(lok)}\n" if lok and lok != "-" else ""


def build_new_permit_msg(detail: dict, header: str | None = None) -> str:
    hdr = header if header is not None else t('new_header')
    return (
        f"{hdr}\n"
        f"<b>{t('lbl_form')}</b> <code>{esc(detail['nomor_formulir'])}</code>\n"
        f"<b>{t('lbl_job')}</b> {esc(detail['nama_pekerjaan'])}\n"
        f"{format_lokasi_line(detail)}"
        f"<b>{t('lbl_company')}</b> {esc(detail['nama_perusahaan'])}\n"
        f"<b>{t('lbl_unit')}</b> {esc(detail['unit_pelaksana'])}\n"
        f"<b>{t('lbl_status')}</b> <code>{esc(detail['status'])}</code>\n"
        f"<b>{t('lbl_schedule')}</b> {esc(detail['tgl_mulai'])} {t('lbl_to')} {esc(detail['tgl_selesai'])}\n\n"
        f"<b>{t('lbl_approval_status')}</b>\n{format_checklist(detail['approvals'])}\n\n"
        f'🔗 <a href="{esc(detail["url"])}">{t("lbl_open_permit_detail")}</a>'
    )

def build_level_update_msg(detail: dict, newly_approved: list[dict]) -> str:
    approved_count = sum((1 for a in detail['approvals'] if a['state'] == 'approved'))
    total_count = len(detail['approvals'])
    new_lines = '\n'.join((f"• <b>{esc(a['role'])}</b> ({esc(a['pic'])}) — <code>{esc(a['raw_status'])}</code>" for a in newly_approved))
    return (
        f"{t('level_header', cnt=len(newly_approved))}\n"
        f"<b>{t('lbl_form')}</b> <code>{esc(detail['nomor_formulir'])}</code>\n"
        f"<b>{t('lbl_job')}</b> {esc(detail['nama_pekerjaan'])}\n"
        f"{format_lokasi_line(detail)}"
        f"<b>{t('lbl_unit')}</b> {esc(detail['unit_pelaksana'])}\n\n"
        f"<b>{t('lbl_newly_approved')}</b>\n{new_lines}\n\n"
        f"<b>{t('lbl_approval_progress', done=approved_count, total=total_count)}</b>\n{format_checklist(detail['approvals'])}\n\n"
        f'🔗 <a href="{esc(detail["url"])}">{t("lbl_open_permit_detail")}</a>'
    )

def build_complete_msg(detail: dict) -> str:
    return (
        f"{t('complete_header')}\n"
        f"<b>{t('lbl_form')}</b> <code>{esc(detail['nomor_formulir'])}</code>\n"
        f"<b>{t('lbl_job')}</b> {esc(detail['nama_pekerjaan'])}\n"
        f"{format_lokasi_line(detail)}"
        f"<b>{t('lbl_unit')}</b> {esc(detail['unit_pelaksana'])}\n"
        f"<b>{t('lbl_status')}</b> <code>{esc(detail['status'])}</code>\n\n"
        f"<b>{t('lbl_final_signoff')}</b>\n{format_checklist(detail['approvals'])}\n\n"
        f'🔗 <a href="{esc(detail["url"])}">{t("lbl_open_permit_detail")}</a>'
    )

def build_rejected_msg(detail: dict, rejected_items: list[dict]) -> str:
    rej_lines = '\n'.join((f"• <b>{esc(a['role'])}</b> ({esc(a['pic'])}) — <code>{esc(a['raw_status'])}</code>" for a in rejected_items))
    reason_block = f"\n<b>{t('lbl_rejection_detail')}</b>\n{rej_lines}\n" if rej_lines else ''
    return (
        f"{t('rejected_header')}\n"
        f"<b>{t('lbl_form')}</b> <code>{esc(detail['nomor_formulir'])}</code>\n"
        f"<b>{t('lbl_job')}</b> {esc(detail['nama_pekerjaan'])}\n"
        f"{format_lokasi_line(detail)}"
        f"<b>{t('lbl_status')}</b> <code>{esc(detail['status'])}</code>\n"
        f"{reason_block}\n"
        f"<b>{t('lbl_approval_status')}</b>\n{format_checklist(detail['approvals'])}\n\n"
        f'🔗 <a href="{esc(detail["url"])}">{t("lbl_open_permit_detail")}</a>'
    )

def is_terminal_status(status: str) -> bool:
    s = (status or '').strip().lower()
    return s in {'approved', 'done', 'canceled', 'cancelled'}


PERSONAL_ROUTES = [
    ("waiting_my_approval", f"{BASE_URL}/working_permits/waiting_my_approval", False),
    ("concept_by_me", f"{BASE_URL}/working_permits/concept_by_me", True),
    ("approved_by_me", f"{BASE_URL}/working_permits/approved_by_me", True),
]


def decrypt_config_accounts(token_str: str, secret: str) -> list[dict]:
    import base64
    import hashlib
    import hmac

    if not token_str or not token_str.startswith("v1:") or not secret:
        return []
    raw = base64.b64decode(token_str[3:])
    if len(raw) < 48:
        return []

    enc_key = hashlib.sha256(f"enc:{secret.strip()}".encode("utf-8")).digest()
    mac_key = hashlib.sha256(f"mac:{secret.strip()}".encode("utf-8")).digest()

    nonce = raw[:16]
    cipher = raw[16:-32]
    tag = raw[-32:]
    expected_tag = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        raise RuntimeError("Invalid MAC on config.json encrypted_accounts")

    plain = bytearray(len(cipher))
    offset = 0
    counter = 0
    while offset < len(cipher):
        ks = hmac.new(enc_key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        take = min(32, len(cipher) - offset)
        for i in range(take):
            plain[offset + i] = cipher[offset + i] ^ ks[i]
        offset += take
        counter += 1

    return json.loads(plain.decode("utf-8"))


def decrypt_config_accounts(token_str: str, secret: str) -> list[dict]:
    import base64
    import hashlib
    import hmac

    if not token_str or not token_str.startswith("v1:") or not secret:
        return []
    raw = base64.b64decode(token_str[3:])
    if len(raw) < 48:
        return []

    enc_key = hashlib.sha256(f"enc:{secret.strip()}".encode("utf-8")).digest()
    mac_key = hashlib.sha256(f"mac:{secret.strip()}".encode("utf-8")).digest()

    nonce = raw[:16]
    cipher = raw[16:-32]
    tag = raw[-32:]
    expected_tag = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        raise RuntimeError("Invalid MAC on config.json encrypted_accounts")

    plain = bytearray(len(cipher))
    offset = 0
    counter = 0
    while offset < len(cipher):
        ks = hmac.new(enc_key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        take = min(32, len(cipher) - offset)
        for i in range(take):
            plain[offset + i] = cipher[offset + i] ^ ks[i]
        offset += take
        counter += 1

    return json.loads(plain.decode("utf-8"))


def get_portal_accounts(config: dict | None = None) -> list[dict]:
    cfg = config if config is not None else load_json(CONFIG_FILE, {})
    merged: dict[str, dict] = {}

    def _ingest(items: list[dict]):
        for idx, item in enumerate(items, 1):
            u = str(item.get("user", "")).strip()
            p = str(item.get("pass", "")).strip()
            label = str(item.get("label") or u or f"Account #{idx}").strip()
            if u and p:
                merged[label.lower()] = {"label": label, "user": u, "pass": p}

    # 1. Base accounts from PORTAL_ACCOUNTS env or accounts.local.json
    raw_accounts = os.environ.get("PORTAL_ACCOUNTS", "").strip()
    if not raw_accounts and os.path.exists("accounts.local.json"):
        with open("accounts.local.json", "r", encoding="utf-8") as f:
            raw_accounts = f.read().strip()
    if raw_accounts:
        _ingest(json.loads(raw_accounts))
    elif PORTAL_USER and PORTAL_PASS:
        _ingest([{"label": PORTAL_USER, "user": PORTAL_USER, "pass": PORTAL_PASS}])

    # 2. Merge Telegram-managed encrypted_accounts from config.json
    if cfg.get("encrypted_accounts"):
        tg_accounts = decrypt_config_accounts(cfg["encrypted_accounts"], TELEGRAM_TOKEN)
        _ingest(tg_accounts)

    # 3. Filter out any accounts removed via Telegram
    disabled = {str(x).strip().lower() for x in cfg.get("disabled_accounts", [])}
    accounts = [
        acc for acc in merged.values()
        if acc["label"].lower() not in disabled and acc["user"].lower() not in disabled
    ]
    if not accounts:
        raise RuntimeError("No active portal credentials configured.")
    return accounts


async def read_personal_table_rows(page, has_status_col: bool) -> list[dict]:
    return await page.eval_on_selector_all(
        "table >> nth=0 >> tbody tr",
        """(trs, hasStatus) => trs.map(tr => {
            const tds = Array.from(tr.querySelectorAll('td'));
            const link = tr.querySelector('a[href*="/working_permits/"]');
            return {
                nama_pekerjaan: tds[1] ? tds[1].innerText.trim() : '',
                status: hasStatus ? (tds[2] ? tds[2].innerText.trim() : '') : 'Waiting Approval',
                tanggal: hasStatus ? (tds[3] ? tds[3].innerText.trim() : '') : (tds[2] ? tds[2].innerText.trim() : ''),
                pengawas: hasStatus ? (tds[4] ? tds[4].innerText.trim() : '') : (tds[3] ? tds[3].innerText.trim() : ''),
                href: link ? link.href : ''
            };
        })""",
        has_status_col,
    )


def parse_row_date(raw_date: str):
    s = (raw_date or "").strip()[:10]
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%Y/%m/%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def get_cutoff_date(lookback_days: int = 14):
    today_wib = (datetime.now(timezone.utc) + timedelta(hours=7)).date()
    return today_wib - timedelta(days=lookback_days)


async def collect_account_permits(page, max_pages: int = 10, lookback_days: int = 14) -> list[dict]:
    collected = []
    seen = set()
    cutoff = get_cutoff_date(lookback_days)

    for route_name, route_url, has_status in PERSONAL_ROUTES:
        await goto_retry(page, route_url)

        for _ in range(max_pages):
            rows = await read_personal_table_rows(page, has_status)
            if not rows:
                break

            kept_on_page = 0
            dated_rows_on_page = 0

            for r in rows:
                href = r.get("href", "")
                if not href:
                    continue

                row_dt = parse_row_date(r.get("tanggal", ""))
                if row_dt is not None:
                    dated_rows_on_page += 1
                    if route_name != "waiting_my_approval" and row_dt < cutoff:
                        continue

                kept_on_page += 1
                if href not in seen:
                    seen.add(href)
                    collected.append({**r, "source": route_name})

            if route_name != "waiting_my_approval" and dated_rows_on_page > 0 and kept_on_page == 0:
                break

            next_link = page.locator(".pagination a[rel='next'], .pagination a:has-text('›')").first
            if await next_link.count() == 0 or not await next_link.is_visible():
                break
            await next_link.click()
            await page.wait_for_load_state("domcontentloaded", timeout=60000)
            await page.wait_for_timeout(500)

    return collected


async def new_fast_context(browser, session_path: Path | None = None):
    ctx_kwargs = {'viewport': {'width': 1366, 'height': 768}}
    if session_path and session_path.exists():
        ctx_kwargs['storage_state'] = str(session_path)
    context = await browser.new_context(**ctx_kwargs)
    context.set_default_timeout(30000)
    await context.route(
        "**/*",
        lambda route: route.abort()
        if route.request.resource_type in {"image", "media", "font"}
        else route.continue_(),
    )
    return context


async def goto_retry(page, url: str, attempts: int = 2, timeout: int = 65000) -> None:
    last_err = None
    for attempt in range(1, attempts + 1):
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
            return
        except Exception as e:
            last_err = e
            if attempt < attempts:
                await page.wait_for_timeout(1000)
    raise last_err


async def find_permit_across_accounts(browser, accounts: list[dict], target: str, config: dict, state: dict) -> dict | None:
    def _norm(s: str) -> str:
        return re.sub(r"\s+", "", str(s or "")).lower()

    raw = target.strip()
    target_norm = _norm(raw)
    is_direct_url = "/working_permits/" in raw.lower()
    is_form_number = ("/" in raw) and not is_direct_url
    max_pages = int(config.get("max_watch_scan_pages", 10))
    lookback_days = int(config.get("lookback_days", 14))
    max_conc = int(config.get("max_concurrent_accounts", 4))
    sem = asyncio.Semaphore(max_conc)

    # 1. Check existing state.json cache first
    cached_meta = {}
    if not is_direct_url:
        for entry in state.values():
            if _norm(entry.get("nomor_formulir", "")) == target_norm and entry.get("url"):
                raw = entry["url"]
                cached_meta = {
                    "account_label": entry.get("account_label", ""),
                    "pengawas": entry.get("pengawas", ""),
                }
                is_direct_url = True
                break

    sessions = []

    async def _login_and_list(idx: int, acc: dict):
        await asyncio.sleep(idx * 0.4)
        async with sem:
            context = await new_fast_context(browser, get_session_path(acc['user']))
            page = await context.new_page()
            try:
                await login_portal(page, acc["user"], acc["pass"], get_session_path(acc["user"]))

                if is_direct_url:
                    m = re.search(
                        r"(https?://hsse\.pln\.co\.id/working_permits/[A-Za-z0-9_-]+|/working_permits/[A-Za-z0-9_-]+)",
                        raw,
                    )
                    url = m.group(1) if m else raw
                    if not url.startswith("http"):
                        url = f"{BASE_URL}/{url.lstrip('/')}"
                    try:
                        detail = await parse_detail_page(page, url)
                        detail["account_label"] = cached_meta.get("account_label") or acc["label"]
                        if cached_meta.get("pengawas"):
                            detail["pengawas"] = cached_meta["pengawas"]
                        return detail
                    finally:
                        try:
                            await context.close()
                        except Exception:
                            pass

                permits = await collect_account_permits(page, max_pages=max_pages, lookback_days=lookback_days)
                print(f"[watch:{acc['label']}] Found {len(permits)} permit(s) in last {lookback_days}d", flush=True)

                if not is_form_number:
                    for p in permits:
                        if target_norm in _norm(p["nama_pekerjaan"]):
                            try:
                                detail = await parse_detail_page(page, p["href"])
                                detail["account_label"] = acc["label"]
                                detail["pengawas"] = p.get("pengawas", "")
                                return detail
                            finally:
                                try:
                                    await context.close()
                                except Exception:
                                    pass

                sessions.append((acc, context, page, permits))
                return None
            except asyncio.CancelledError:
                try:
                    await context.close()
                except Exception:
                    pass
                return None
            except Exception as e:
                print(f"[watch:{acc['label']}] Account error: {e}", flush=True)
                try:
                    await context.close()
                except Exception:
                    pass
                return None

    try:
        login_tasks = [asyncio.create_task(_login_and_list(i, a)) for i, a in enumerate(accounts)]
        try:
            for fut in asyncio.as_completed(login_tasks):
                res = await fut
                if res is not None:
                    return res
        finally:
            for t in login_tasks:
                if not t.done():
                    t.cancel()
            await asyncio.gather(*login_tasks, return_exceptions=True)

        for check_terminal in (False, True):
            async def _check_session(acc, page, permits):
                candidates = [p for p in permits if is_terminal_status(p["status"]) == check_terminal]
                for p in candidates:
                    try:
                        detail = await parse_detail_page(page, p["href"])
                    except asyncio.CancelledError:
                        return None
                    except Exception as e:
                        print(f"[watch:{acc['label']}] Detail error: {e}", flush=True)
                        continue
                    print(f"[watch:{acc['label']}]   {detail['nomor_formulir']} ({detail['status']})", flush=True)
                    if _norm(detail["nomor_formulir"]) == target_norm:
                        detail["account_label"] = acc["label"]
                        detail["pengawas"] = p.get("pengawas", "")
                        return detail
                return None

            check_tasks = [
                asyncio.create_task(_check_session(acc, page, permits))
                for acc, _ctx, page, permits in sessions
            ]
            try:
                for fut in asyncio.as_completed(check_tasks):
                    res = await fut
                    if res is not None:
                        return res
            finally:
                for t in check_tasks:
                    if not t.done():
                        t.cancel()
                await asyncio.gather(*check_tasks, return_exceptions=True)
    finally:
        for _acc, context, _page, _permits in sessions:
            try:
                await context.close()
            except Exception:
                pass

    return None


async def handle_watch_command(browser, accounts: list[dict], config: dict, state: dict, target: str) -> bool:
    detail = await find_permit_across_accounts(browser, accounts, target, config, state)
    if not detail:
        lookback_days = int(config.get("lookback_days", 14))
        send_telegram(
            f"❌ Could not find permit <code>{esc(target)}</code> in the last {lookback_days} days across your accounts.\n"
            f"Try sending the full URL instead: <code>/watch https://hsse.pln.co.id/working_permits/...</code>"
        )
        return False

    pid = detail["id"]
    existing = state.get(pid, {})
    terminal = is_terminal_status(detail["status"])
    state[pid] = {
        **detail,
        "account_label": detail.get("account_label") or existing.get("account_label", ""),
        "pengawas": detail.get("pengawas") or existing.get("pengawas", ""),
        "pinned": True,
        "archived": terminal,
        "last_checked": datetime.now(timezone.utc).isoformat(),
    }

    header = (
        "📌 <b>Permit Found &amp; Saved</b> (already finalized)"
        if terminal
        else "📌 <b>Now Watching Working Permit</b>"
    )
    send_telegram(build_new_permit_msg(state[pid], header=header))
    return True


async def handle_pdf_command(browser, accounts: list[dict], config: dict, state: dict, target: str) -> bool:
    def _norm(s: str) -> str:
        return re.sub(r'\s+', '', str(s or '')).lower()

    raw = target.strip()
    target_norm = _norm(raw)
    matched_pid = None
    state_changed = False

    m = re.search(r'/working_permits/([A-Za-z0-9_-]+)', raw)
    if m and m.group(1) in state:
        matched_pid = m.group(1)
    elif raw in state:
        matched_pid = raw
    else:
        for pid, entry in state.items():
            if _norm(entry.get('nomor_formulir', '')) == target_norm:
                matched_pid = pid
                break
        if not matched_pid and '/' not in raw:
            for pid, entry in state.items():
                if target_norm and target_norm in _norm(entry.get('nama_pekerjaan', '')):
                    matched_pid = pid
                    break

    if not matched_pid:
        detail = await find_permit_across_accounts(browser, accounts, raw, config, state)
        if not detail:
            send_telegram(t("pdf_not_found", target=esc(raw)))
            return False
        matched_pid = detail['id']
        existing = state.get(matched_pid, {})
        terminal = is_terminal_status(detail['status'])
        state[matched_pid] = {
            **detail,
            'account_label': detail.get('account_label') or existing.get('account_label', ''),
            'pengawas': detail.get('pengawas') or existing.get('pengawas', ''),
            'pinned': existing.get('pinned', False),
            'archived': terminal,
            'last_checked': datetime.now(timezone.utc).isoformat(),
        }
        state_changed = True

    entry = state[matched_pid]
    preferred_label = str(entry.get('account_label') or '').strip().lower()
    ordered_accounts = sorted(
        accounts,
        key=lambda a: 0 if a['label'].lower() == preferred_label else 1,
    )

    context = await new_fast_context(browser)
    page = await context.new_page()
    try:
        acc = ordered_accounts[0]
        await login_portal(page, acc['user'], acc['pass'])
        pdf_bytes = await fetch_permit_pdf(context, matched_pid)
        if not pdf_bytes:
            fresh = await parse_detail_page(page, entry.get('url') or f'{BASE_URL}/working_permits/{matched_pid}')
            if fresh.get('status') != entry.get('status'):
                state[matched_pid] = {
                    **entry,
                    **fresh,
                    'archived': is_terminal_status(fresh.get('status', '')),
                    'last_checked': datetime.now(timezone.utc).isoformat(),
                }
                entry = state[matched_pid]
                state_changed = True
            pdf_bytes = await fetch_permit_pdf(context, matched_pid)

        if not pdf_bytes:
            send_telegram(t("pdf_not_ready", target=esc(entry.get("nomor_formulir", matched_pid)), status=esc(entry.get("status", "Unknown"))))
            return state_changed

        cached_fid = send_telegram_document(
            pdf_bytes,
            build_pdf_filename(entry),
            caption=build_pdf_caption(entry),
        )
        if cached_fid:
            entry['pdf_file_id'] = cached_fid
            state_changed = True
        return state_changed
    except Exception as e:
        print(f"[pdf:{matched_pid}] Error: {e}", flush=True)
        send_telegram(t("pdf_failed", target=esc(entry.get("nomor_formulir", matched_pid))))
        return state_changed
    finally:
        try:
            await context.close()
        except Exception:
            pass


def evaluate_permit_update(
    detail: dict,
    existing: dict | None,
    is_initial_baseline: bool,
    account_label: str = "",
    pengawas: str = "",
    is_creator: bool = False,
) -> tuple[dict, bool, list[str]]:
    prev_creator = bool(existing.get("is_creator", False)) if existing else False
    if existing and existing.get("account_label") and not is_creator and prev_creator:
        resolved_label = existing.get("account_label", "")
    else:
        resolved_label = account_label or (existing.get("account_label", "") if existing else "")
    resolved_pengawas = pengawas or (existing.get("pengawas", "") if existing else "")

    enriched = {
        **detail,
        "account_label": resolved_label,
        "pengawas": resolved_pengawas,
        "is_creator": is_creator or prev_creator,
    }

    prev_approvals = (
        {a["key"]: a["state"] for a in existing.get("approvals", [])}
        if existing
        else {}
    )
    prev_status = existing.get("status", "") if existing else ""

    newly_approved = [
        a
        for a in enriched["approvals"]
        if a["state"] == "approved" and prev_approvals.get(a["key"]) != "approved"
    ]
    newly_rejected = [
        a
        for a in enriched["approvals"]
        if a["state"] == "rejected" and prev_approvals.get(a["key"]) != "rejected"
    ]

    terminal = is_terminal_status(enriched["status"])
    status_lower = enriched["status"].strip().lower()
    prev_status_lower = prev_status.strip().lower()
    changed = False
    notes = []

    if existing is None:
        if not is_initial_baseline and not terminal:
            notes.append(build_new_permit_msg(enriched))
        changed = True
    else:
        if terminal and not is_terminal_status(prev_status):
            if status_lower in {"approved", "done"}:
                notes.append(build_complete_msg(enriched))
            changed = True
        elif (
            any(w in status_lower for w in ("reject", "ditolak", "revisi"))
            and status_lower != prev_status_lower
        ) or newly_rejected:
            notes.append(build_rejected_msg(enriched, newly_rejected))
            changed = True
        elif newly_approved:
            notes.append(build_level_update_msg(enriched, newly_approved))
            changed = True
        elif (
            enriched["status"] != prev_status
            or len(enriched["approvals"]) != len(prev_approvals)
            or enriched.get("account_label") != existing.get("account_label")
            or enriched.get("pengawas") != existing.get("pengawas")
            or enriched.get("lokasi_kerja") != existing.get("lokasi_kerja")
        ):
            changed = True

    updated_entry = {
        **enriched,
        "pinned": existing.get("pinned", False) if existing else False,
        "archived": terminal,
        "last_checked": datetime.now(timezone.utc).isoformat(),
    }
    return updated_entry, changed, notes


async def scan_account_worker(
    browser,
    sem: asyncio.Semaphore,
    idx: int,
    acc: dict,
    config: dict,
    state: dict,
    is_initial_baseline: bool,
    claimed_owners: dict[str, bool],
) -> tuple[bool, list[str]]:
    lookback_days = int(config.get("lookback_days", 14))
    local_changed = False
    local_notifications = []

    await asyncio.sleep(idx * 0.4)
    async with sem:
        context = await new_fast_context(browser, get_session_path(acc['user']))
        page = await context.new_page()
        try:
            print(f"[{acc['label']}] Logging into Inspekta...", flush=True)
            await login_portal(page, acc["user"], acc["pass"], get_session_path(acc["user"]))
            permits = await collect_account_permits(
                page,
                max_pages=int(config.get("max_scan_pages", 10)),
                lookback_days=lookback_days,
            )
            print(f"[{acc['label']}] Found {len(permits)} permit(s) in last {lookback_days} days.", flush=True)

            for item in permits:
                pid = extract_permit_id(item["href"])
                if is_terminal_status(item["status"]) and (pid not in state or state[pid].get("archived", False)):
                    continue
                is_creator = bool(item.get("is_creator", False))
                if pid in claimed_owners and (claimed_owners[pid] or not is_creator):
                    continue
                claimed_owners[pid] = is_creator

                existing = state.get(pid)
                detail = await parse_detail_page(page, item["href"])
                updated_entry, changed, notes = evaluate_permit_update(
                    detail,
                    existing,
                    is_initial_baseline,
                    account_label=acc["label"],
                    pengawas=item.get("pengawas", ""),
                    is_creator=is_creator,
                )
                state[pid] = updated_entry
                if changed:
                    local_changed = True
                if existing:
                    if existing.get("pdf_file_id") and not updated_entry.get("pdf_file_id"):
                        updated_entry["pdf_file_id"] = existing["pdf_file_id"]
                    if existing.get("notified_alerts") and not updated_entry.get("notified_alerts"):
                        updated_entry["notified_alerts"] = existing["notified_alerts"]
                update_pending_tracker(existing, updated_entry)
                if check_expiry_and_closeout_alerts(updated_entry):
                    state_changed = True
                just_approved = (
                    existing is not None
                    and not is_pdf_ready_status(existing.get("status", ""))
                    and is_pdf_ready_status(updated_entry.get("status", ""))
                )
                if just_approved and notes:
                    pdf_bytes = await fetch_permit_pdf(context, pid)
                    redownload_kb = {
                        "inline_keyboard": [[{"text": t("pdf_redownload"), "callback_data": f"pdf:{pid}"}]]
                    }
                    for n_idx, n in enumerate(notes):
                        if n_idx == len(notes) - 1:
                            local_notifications.append({
                                "text": n,
                                "reply_markup": redownload_kb,
                                "pdf_bytes": pdf_bytes,
                                "pdf_filename": build_pdf_filename(updated_entry),
                                "pdf_caption": build_pdf_caption(updated_entry),
                            })
                        else:
                            local_notifications.append(n)
                else:
                    local_notifications.extend(notes)
        except Exception as e:
            print(f"[{acc['label']}] Error scanning account: {e}", flush=True)
            local_notifications.append(t("scan_warn", label=esc(acc["label"]), err=esc(e)))
        finally:
            try:
                await context.close()
            except Exception:
                pass

    return local_changed, local_notifications


async def async_main() -> None:
    config = load_json(CONFIG_FILE, {})
    state = load_json(STATE_FILE, {})
    accounts = get_portal_accounts(config)
    if EVENT_NAME == "repository_dispatch" and CMD_NAME == "check_user" and CMD_TARGET:
        target_lbl = CMD_TARGET.strip().lower()
        filtered = [a for a in accounts if a["label"].lower() == target_lbl or a["user"].lower() == target_lbl]
        if not filtered:
            send_telegram(t("user_not_found", target=esc(CMD_TARGET)))
            return
        accounts = filtered
    lookback_days = int(config.get("lookback_days", 14))
    max_conc = int(config.get("max_concurrent_accounts", 4))
    is_initial_baseline = len(state) == 0
    state_changed = False
    notifications = []
    claimed_owners: dict[str, bool] = {}
    if EVENT_NAME != "repository_dispatch" or CMD_NAME == "check":
        if check_license_expiry_alerts(config):
            save_json(CONFIG_FILE, config)

    async with async_playwright() as p:
        engine = str(config.get("browser_engine") or os.environ.get("BROWSER_ENGINE", "lightpanda")).strip().lower()
        cdp_url = os.environ.get("CDP_URL", "ws://127.0.0.1:9222").strip() if engine != "chromium" else ""
        try:
            if not cdp_url:
                raise RuntimeError("chromium engine selected")
            browser = await p.chromium.connect_over_cdp(cdp_url)
        except Exception:
            try:
                browser = await p.chromium.launch(channel="chrome", headless=True)
            except Exception:
                browser = await p.chromium.launch(headless=True)

        if EVENT_NAME == "repository_dispatch" and CMD_NAME == "pdf" and CMD_TARGET:
            print(f"Fetching approved permit PDF for: {CMD_TARGET}", flush=True)
            state_changed = await handle_pdf_command(browser, accounts, config, state, CMD_TARGET)
            await browser.close()
            if state_changed:
                save_json(STATE_FILE, state)
            return

        if EVENT_NAME == "repository_dispatch" and CMD_NAME == "watch" and CMD_TARGET:
            print(
                f"Running concurrent /watch lookup across {len(accounts)} account(s) "
                f"(max {max_conc} parallel, last {lookback_days}d) for: {CMD_TARGET}",
                flush=True,
            )
            state_changed = await handle_watch_command(browser, accounts, config, state, CMD_TARGET)
            await browser.close()
            if state_changed:
                save_json(STATE_FILE, state)
            return

        sem = asyncio.Semaphore(max_conc)
        results = await asyncio.gather(
            *[
                scan_account_worker(browser, sem, idx, acc, config, state, is_initial_baseline, claimed_owners)
                for idx, acc in enumerate(accounts)
            ]
        )

        # Check any leftover watch_urls or active state entries not seen on personal routes
        leftover_urls = []
        for url in config.get("watch_urls", []):
            if url and extract_permit_id(url) not in claimed_owners and url not in leftover_urls:
                leftover_urls.append(url)
        for pid, entry in state.items():
            if not entry.get("archived", False) and pid not in claimed_owners and entry.get("url"):
                if entry["url"] not in leftover_urls:
                    leftover_urls.append(entry["url"])

        if leftover_urls and accounts:
            context = await new_fast_context(browser)
            page = await context.new_page()
            try:
                await login_portal(page, accounts[0]["user"], accounts[0]["pass"])
                for url in leftover_urls:
                    pid = extract_permit_id(url)
                    if pid in claimed_owners:
                        continue
                    claimed_owners[pid] = False
                    existing = state.get(pid)
                    detail = await parse_detail_page(page, url)
                    updated_entry, changed, notes = evaluate_permit_update(detail, existing, is_initial_baseline)
                    state[pid] = updated_entry
                    if changed:
                        state_changed = True
                    notifications.extend(notes)
            except Exception as e:
                print(f"[leftover] Error checking remaining watch URLs: {e}", flush=True)
            finally:
                try:
                    await context.close()
                except Exception:
                    pass

        await browser.close()

    for changed, notes in results:
        if changed:
            state_changed = True
        notifications.extend(notes)

    purged = purge_old_permits(state, config)
    if purged:
        state_changed = True
        print(f"Purged {purged} expired archived permit(s).", flush=True)
    if state_changed:
        save_json(STATE_FILE, state)
        print(f"Updated {STATE_FILE} ({len(state)} total permits tracked).")

    if is_initial_baseline:
        print(f"Initial baseline recorded ({len(state)} permits). No alerts sent on first run.")
        if EVENT_NAME == "repository_dispatch" and CMD_NAME in {"check", "check_user"}:
            active_count = sum(1 for p in state.values() if not p.get("archived", False))
            send_telegram(
                f"✅ <b>Initial Baseline Recorded</b>\n"
                f"Tracking <b>{active_count}</b> active permit(s) across {len(accounts)} account(s)."
            )
    else:
        _collapsed_notifications = []
        _timeout_accounts = []
        for item in notifications:
            _txt = item["text"] if isinstance(item, dict) else str(item)
            if "Timeout" in _txt and ("Error scanning account" in _txt or "Error checking remaining" in _txt):
                m_acc = re.search(r"<b>([^<]+)</b>", _txt)
                _timeout_accounts.append(m_acc.group(1) if m_acc else "account")
            else:
                _collapsed_notifications.append(item)
        if _timeout_accounts:
            _who = ", ".join(dict.fromkeys(_timeout_accounts))
            _collapsed_notifications.append(
                f"⚠️ <b>Inspekta Portal Timeout</b> ({esc(_who)})\n"
                f"<code>hsse.pln.co.id</code> took too long to respond. Will retry on the next run."
            )
        notifications = _collapsed_notifications

        for item in notifications:
            if isinstance(item, dict):
                send_telegram(item["text"], reply_markup=item.get("reply_markup"))
                if item.get("pdf_bytes"):
                    send_telegram_document(
                        item["pdf_bytes"],
                        item["pdf_filename"],
                        caption=item.get("pdf_caption", ""),
                    )
            else:
                send_telegram(item)
        print(f"Sent {len(notifications)} Telegram notification(s).")
        _evt = os.environ.get('GITHUB_EVENT_NAME', '')
        _cmd = (os.environ.get('CMD_NAME') or (__import__('sys').argv[1] if len(__import__('sys').argv) > 1 else '')).strip()
        _tgt = (os.environ.get('CMD_TARGET') or (__import__('sys').argv[2] if len(__import__('sys').argv) > 2 else '')).strip()
        _st = locals().get('state')
        if not isinstance(_st, dict):
            _st = json.loads(Path('state.json').read_text(encoding='utf-8')) if Path('state.json').exists() else {}
        _cfg = locals().get('config')
        if not isinstance(_cfg, dict):
            _cfg = json.loads(Path('config.json').read_text(encoding='utf-8')) if Path('config.json').exists() else {}
        if _evt != 'repository_dispatch' or _cmd == 'check':
            if maybe_send_morning_digest(_st, _cfg):
                Path('config.json').write_text(json.dumps(_cfg, indent=2) + '\n', encoding='utf-8')
        if _cmd in {'check', 'check_user'}:
            _now = wib_now()
            _active = [v for v in _st.values() if not v.get('archived')]
            _ok, _ov, _wt = 0, 0, 0
            for _p in _active:
                _s = str(_p.get('status') or '').strip().lower()
                if _s == 'in progress':
                    _ed = parse_wib_dt(_p.get('tgl_selesai', ''))
                    if _ed and _ed <= _now:
                        _ov += 1
                    else:
                        _ok += 1
                elif _s not in {'approved', 'done'}:
                    _wt += 1
            _scope = esc(_tgt) if _cmd == 'check_user' and _tgt else 'all accounts'
            send_telegram(
                f'✅ <b>Live Check Complete</b> <i>({_scope})</i>\n'
                f'🟢 <code>{_ok} Active</code> · 🚨 <code>{_ov} Overdue</code> · ⏳ <code>{_wt} Waiting</code> · 🔔 <code>{len(notifications)} New Updates</code>'
            )




def purge_old_permits(state: dict, config: dict) -> int:
    now = wib_now()
    to_delete = []
    for pid, entry in state.items():
        if not entry.get("archived") or entry.get("pinned"):
            continue
        end_dt = parse_wib_dt(entry.get("tgl_selesai", ""))
        if end_dt and end_dt <= now:
            to_delete.append(pid)
    for pid in to_delete:
        del state[pid]
    return len(to_delete)


def main() -> None:
    asyncio.run(async_main())


if __name__ == "__main__":
    main()
