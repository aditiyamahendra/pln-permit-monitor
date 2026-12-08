import html
import json
import os
import re
from datetime import datetime, timedelta, timezone
import requests
import asyncio
from playwright.async_api import async_playwright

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

def send_telegram(message: str) -> None:
    url = f'https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage'
    resp = requests.post(url, json={'chat_id': TELEGRAM_CHAT_ID, 'text': message, 'parse_mode': 'HTML', 'disable_web_page_preview': True}, timeout=20)
    if not resp.ok:
        print(f'Telegram API error ({resp.status_code}): {resp.text}')

def esc(text: str) -> str:
    return html.escape(str(text or '-'))

def matches_any(text: str, keywords: list[str]) -> bool:
    target = (text or '').strip().lower()
    if not target:
        return False
    return any((k.strip().lower() in target for k in keywords if k.strip()))

def extract_permit_id(url: str) -> str:
    return url.rstrip('/').split('/')[-1]

async def login_portal(page, username: str=PORTAL_USER, password: str=PORTAL_PASS) -> None:
    await goto_retry(page, BASE_URL)
    await page.locator('input[name="username"]').fill(username)
    await page.locator('input[name="password"]').fill(password)
    await page.locator('button[type="submit"]').first.click()
    await page.wait_for_load_state('networkidle', timeout=60000)
    swal_btn = page.locator('button.swal2-confirm').first
    if await swal_btn.is_visible():
        await swal_btn.click()
        await page.wait_for_timeout(500)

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
    return {'id': extract_permit_id(url), 'url': url, 'nomor_formulir': info.get('Nomor Formulir', '-'), 'nama_pekerjaan': info.get('Nama Pekerjaan', '-'), 'nama_perusahaan': info.get('Nama Perusahaan', '-'), 'unit_pelaksana': info.get('Unit Pelaksana', '-'), 'status': info.get('Status', 'Waiting Approval'), 'tgl_mulai': info.get('Tgl/Jam Mulai', '-'), 'tgl_selesai': info.get('Tgl/Jam Selesai', '-'), 'pengawas': info.get('Dibuat oleh', '-'), 'approvals': approvals}

def format_checklist(approvals: list[dict]) -> str:
    lines = []
    for item in approvals:
        role = esc(item['role'])
        raw = esc(item['raw_status'])
        if item['state'] == 'approved':
            lines.append(f'✅ {role} — <i>{raw}</i>')
        elif item['state'] == 'rejected':
            lines.append(f'❌ {role} — <i>{raw}</i>')
        else:
            lines.append(f'⏳ {role} — <i>Pending</i>')
    return '\n'.join(lines) if lines else '<i>No approval stages listed</i>'

def build_new_permit_msg(detail: dict, header: str='🆕 <b>New Working Permit Submitted</b>') -> str:
    return f'''{header}\n<b>No. Form:</b> <code>{esc(detail['nomor_formulir'])}</code>\n<b>Pekerjaan:</b> {esc(detail['nama_pekerjaan'])}\n<b>Perusahaan:</b> {esc(detail['nama_perusahaan'])}\n<b>Unit:</b> {esc(detail['unit_pelaksana'])}\n<b>Status:</b> <code>{esc(detail['status'])}</code>\n<b>Jadwal:</b> {esc(detail['tgl_mulai'])} s/d {esc(detail['tgl_selesai'])}\n\n<b>Approval Status:</b>\n{format_checklist(detail['approvals'])}\n\n🔗 <a href="{esc(detail['url'])}">Buka Detail Permit</a>'''

def build_level_update_msg(detail: dict, newly_approved: list[dict]) -> str:
    approved_count = sum((1 for a in detail['approvals'] if a['state'] == 'approved'))
    total_count = len(detail['approvals'])
    new_lines = '\n'.join((f"• <b>{esc(a['role'])}</b> ({esc(a['pic'])}) — <code>{esc(a['raw_status'])}</code>" for a in newly_approved))
    return f'''☑️ <b>Permit Level Approved (+{len(newly_approved)})</b>\n<b>No. Form:</b> <code>{esc(detail['nomor_formulir'])}</code>\n<b>Pekerjaan:</b> {esc(detail['nama_pekerjaan'])}\n<b>Unit:</b> {esc(detail['unit_pelaksana'])}\n\n<b>Baru Disetujui:</b>\n{new_lines}\n\n<b>Progress Approval ({approved_count}/{total_count}):</b>\n{format_checklist(detail['approvals'])}\n\n🔗 <a href="{esc(detail['url'])}">Buka Detail Permit</a>'''

def build_complete_msg(detail: dict) -> str:
    return f'''🎉 <b>Working Permit Completely Approved</b>\n<b>No. Form:</b> <code>{esc(detail['nomor_formulir'])}</code>\n<b>Pekerjaan:</b> {esc(detail['nama_pekerjaan'])}\n<b>Unit:</b> {esc(detail['unit_pelaksana'])}\n<b>Status:</b> <code>{esc(detail['status'])}</code>\n\n<b>Final Approval Sign-Off:</b>\n{format_checklist(detail['approvals'])}\n\n🔗 <a href="{esc(detail['url'])}">Buka Detail Permit</a>'''

def build_rejected_msg(detail: dict, rejected_items: list[dict]) -> str:
    rej_lines = '\n'.join((f"• <b>{esc(a['role'])}</b> ({esc(a['pic'])}) — <code>{esc(a['raw_status'])}</code>" for a in rejected_items))
    reason_block = f'\n<b>Detail Penolakan:</b>\n{rej_lines}\n' if rej_lines else ''
    return f'''⚠️ <b>Working Permit Rejected / Revision Needed</b>\n<b>No. Form:</b> <code>{esc(detail['nomor_formulir'])}</code>\n<b>Pekerjaan:</b> {esc(detail['nama_pekerjaan'])}\n<b>Status:</b> <code>{esc(detail['status'])}</code>\n{reason_block}\n<b>Approval Status:</b>\n{format_checklist(detail['approvals'])}\n\n🔗 <a href="{esc(detail['url'])}">Buka Detail Permit</a>'''

def is_terminal_status(status: str) -> bool:
    s = (status or '').strip().lower()
    return s in {'approved', 'done', 'canceled', 'cancelled'}


PERSONAL_ROUTES = [
    ("waiting_my_approval", f"{BASE_URL}/working_permits/waiting_my_approval", False),
    ("concept_by_me", f"{BASE_URL}/working_permits/concept_by_me", True),
    ("approved_by_me", f"{BASE_URL}/working_permits/approved_by_me", True),
]


def get_portal_accounts() -> list[dict]:
    raw_accounts = os.environ.get("PORTAL_ACCOUNTS", "").strip()
    if not raw_accounts and os.path.exists("accounts.local.json"):
        with open("accounts.local.json", "r", encoding="utf-8") as f:
            raw_accounts = f.read().strip()

    accounts = []
    if raw_accounts:
        parsed = json.loads(raw_accounts)
        for idx, item in enumerate(parsed, 1):
            u = str(item.get("user", "")).strip()
            p = str(item.get("pass", "")).strip()
            label = str(item.get("label") or u or f"Account #{idx}").strip()
            if u and p:
                accounts.append({"label": label, "user": u, "pass": p})
    if not accounts and PORTAL_USER and PORTAL_PASS:
        accounts.append({"label": PORTAL_USER, "user": PORTAL_USER, "pass": PORTAL_PASS})
    if not accounts:
        raise RuntimeError("No portal credentials configured (set PORTAL_ACCOUNTS, accounts.local.json, or PORTAL_USER/PORTAL_PASS).")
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


async def new_fast_context(browser):
    context = await browser.new_context(viewport={"width": 1366, "height": 768})
    context.set_default_timeout(30000)
    await context.route(
        "**/*",
        lambda route: route.abort()
        if route.request.resource_type in {"image", "media", "font"}
        else route.continue_(),
    )
    return context


async def goto_retry(page, url: str, attempts: int = 2, timeout: int = 35000) -> None:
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
    if not is_direct_url:
        for entry in state.values():
            if _norm(entry.get("nomor_formulir", "")) == target_norm and entry.get("url"):
                raw = entry["url"]
                is_direct_url = True
                break

    sessions = []

    async def _login_and_list(idx: int, acc: dict):
        await asyncio.sleep(idx * 0.4)
        async with sem:
            context = await new_fast_context(browser)
            page = await context.new_page()
            try:
                await login_portal(page, acc["user"], acc["pass"])

                if is_direct_url:
                    m = re.search(
                        r"(https?://hsse\.pln\.co\.id/working_permits/[A-Za-z0-9_-]+|/working_permits/[A-Za-z0-9_-]+)",
                        raw,
                    )
                    url = m.group(1) if m else raw
                    if not url.startswith("http"):
                        url = f"{BASE_URL}/{url.lstrip('/')}"
                    try:
                        return await parse_detail_page(page, url)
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
                                return await parse_detail_page(page, p["href"])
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
        # 2. Log into up to 4 accounts concurrently; cancel remaining tasks immediately on direct/title match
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

        # 3. Check active permits concurrently across accounts; abort siblings the instant any account matches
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


async def scan_account_worker(
    browser,
    sem: asyncio.Semaphore,
    idx: int,
    acc: dict,
    config: dict,
    state: dict,
    is_initial_baseline: bool,
    claimed_pids: set[str],
) -> tuple[bool, list[str]]:
    lookback_days = int(config.get("lookback_days", 14))
    local_changed = False
    local_notifications = []

    await asyncio.sleep(idx * 0.4)
    async with sem:
        context = await new_fast_context(browser)
        page = await context.new_page()
        try:
            print(f"[{acc['label']}] Logging into Inspekta...", flush=True)
            await login_portal(page, acc["user"], acc["pass"])
            permits = await collect_account_permits(
                page,
                max_pages=int(config.get("max_scan_pages", 10)),
                lookback_days=lookback_days,
            )
            print(f"[{acc['label']}] Found {len(permits)} permit(s) in last {lookback_days} days.", flush=True)

            urls_to_check = []
            for item in permits:
                pid = extract_permit_id(item["href"])
                if is_terminal_status(item["status"]) and (pid not in state or state[pid].get("archived", False)):
                    continue
                if item["href"] not in urls_to_check:
                    urls_to_check.append(item["href"])

            if idx == 0:
                for url in config.get("watch_urls", []):
                    if url and url not in urls_to_check:
                        urls_to_check.append(url)
                for pid, entry in state.items():
                    if not entry.get("archived", False) and entry.get("url") and entry["url"] not in urls_to_check:
                        urls_to_check.append(entry["url"])

            for url in urls_to_check:
                pid = extract_permit_id(url)
                if pid in claimed_pids:
                    continue
                claimed_pids.add(pid)

                existing = state.get(pid)
                detail = await parse_detail_page(page, url)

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
                        local_notifications.append(build_new_permit_msg(detail))
                    local_changed = True
                else:
                    if terminal and not is_terminal_status(prev_status):
                        if status_lower in {"approved", "done"}:
                            local_notifications.append(build_complete_msg(detail))
                        local_changed = True
                    elif (
                        any(w in status_lower for w in ("reject", "ditolak", "revisi"))
                        and status_lower != prev_status_lower
                    ) or newly_rejected:
                        local_notifications.append(build_rejected_msg(detail, newly_rejected))
                        local_changed = True
                    elif newly_approved:
                        local_notifications.append(build_level_update_msg(detail, newly_approved))
                        local_changed = True
                    elif detail["status"] != prev_status or len(detail["approvals"]) != len(prev_approvals):
                        local_changed = True

                state[pid] = {
                    **detail,
                    "pinned": existing.get("pinned", False) if existing else False,
                    "archived": terminal,
                    "last_checked": datetime.now(timezone.utc).isoformat(),
                }
        except Exception as e:
            print(f"[{acc['label']}] Error scanning account: {e}", flush=True)
            local_notifications.append(f"⚠️ <b>Inspekta Login/Scan Warning ({esc(acc['label'])})</b>\n<code>{esc(e)}</code>")
        finally:
            try:
                await context.close()
            except Exception:
                pass

    return local_changed, local_notifications


async def async_main() -> None:
    config = load_json(CONFIG_FILE, {})
    state = load_json(STATE_FILE, {})
    accounts = get_portal_accounts()
    lookback_days = int(config.get("lookback_days", 14))
    max_conc = int(config.get("max_concurrent_accounts", 4))
    is_initial_baseline = len(state) == 0
    state_changed = False
    notifications = []
    claimed_pids: set[str] = set()

    async with async_playwright() as p:
        try:
            browser = await p.chromium.launch(channel="chrome", headless=True)
        except Exception:
            browser = await p.chromium.launch(headless=True)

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
                scan_account_worker(browser, sem, idx, acc, config, state, is_initial_baseline, claimed_pids)
                for idx, acc in enumerate(accounts)
            ]
        )
        await browser.close()

    for changed, notes in results:
        if changed:
            state_changed = True
        notifications.extend(notes)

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


def main() -> None:
    asyncio.run(async_main())


if __name__ == "__main__":
    main()
