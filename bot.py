#!/usr/bin/env python3
"""1:1 local port of the PLN Permit Monitor Cloudflare Worker (stdlib only)."""
import base64
import fcntl
import hashlib
import hmac
import html
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
PYTHON_BIN = "/mnt/data/apps/gemini-pc-agent/.venv/bin/python"
MONITOR_PY = str(BASE_DIR / "monitor.py")
LOCK_FILE = "/tmp/pln-permit-monitor.lock"
CDP_URL = os.environ.get("CDP_URL", "ws://127.0.0.1:9222")
WIB = timezone(timedelta(hours=7))
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

MAIN_KEYBOARD = {
    "keyboard": [
        [{"text": "📋 Status"}, {"text": "👥 Users"}],
        [{"text": "🔄 Check Now"}, {"text": "🔍 Watch Permit"}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
}

MENU_COMMANDS = {
    "/start", "/help", "/status", "/users", "/check", "/watch",
    "/pdf", "/find", "/cancel", "/chatid",
    "🏠 Menu", "📋 Status", "👥 Users", "🔄 Check Now", "🔍 Watch Permit",
}

TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
ALLOWED_CHATS = {
    c.strip() for c in os.environ.get("TELEGRAM_CHAT_ID", "").split(",") if c.strip()
}
CONFIG_LOCK = threading.Lock()


def is_authorized(chat_id: str) -> bool:
    if not ALLOWED_CHATS:
        return True
    return str(chat_id) in ALLOWED_CHATS


def normalize_cmd(text: str) -> str:
    return re.sub(r"^(/[a-zA-Z0-9_]+)@[a-zA-Z0-9_]+(?=\s|$)", r"\1", text)


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def load_json(name: str, default):
    p = BASE_DIR / name
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return default


def save_json(name: str, obj) -> None:
    p = BASE_DIR / name
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(p)


# -------------------- Telegram API --------------------

def tg_call(method: str, payload: dict, timeout: int = 40) -> dict:
    url = f"https://api.telegram.org/bot{TOKEN}/{method}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def send_msg(chat_id: str, text: str, reply_markup: dict | None = None, thread_id=None) -> dict | None:
    body = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup is not None:
        body["reply_markup"] = reply_markup
    if thread_id:
        body["message_thread_id"] = thread_id
    try:
        return tg_call("sendMessage", body, timeout=20)
    except Exception as e:
        print(f"[bot] sendMessage error: {e}", flush=True)
        return None


def edit_msg(chat_id: str, message_id: int, text: str, reply_markup: dict | None = None) -> None:
    body = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup is not None:
        body["reply_markup"] = reply_markup
    try:
        tg_call("editMessageText", body, timeout=20)
    except Exception as e:
        print(f"[bot] editMessageText error: {e}", flush=True)


def delete_msg(chat_id: str, message_id: int) -> None:
    try:
        tg_call("deleteMessage", {"chat_id": chat_id, "message_id": message_id}, timeout=10)
    except Exception:
        pass


def answer_cb(cb_id: str, text: str = "") -> None:
    try:
        tg_call("answerCallbackQuery", {"callback_query_id": cb_id, "text": text}, timeout=10)
    except Exception:
        pass


# -------------------- Symmetric Encryption (matches monitor.py) --------------------

def encrypt_secret(plaintext: str, secret: str) -> str:
    enc_key = hashlib.sha256(f"enc:{secret.strip()}".encode("utf-8")).digest()
    mac_key = hashlib.sha256(f"mac:{secret.strip()}".encode("utf-8")).digest()
    plain = plaintext.encode("utf-8")
    nonce = os.urandom(16)
    cipher = bytearray(len(plain))
    offset = 0
    counter = 0
    while offset < len(plain):
        ks = hmac.new(enc_key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        take = min(32, len(plain) - offset)
        for i in range(take):
            cipher[offset + i] = plain[offset + i] ^ ks[i]
        offset += take
        counter += 1
    tag = hmac.new(mac_key, nonce + bytes(cipher), hashlib.sha256).digest()
    return "v1:" + base64.b64encode(nonce + bytes(cipher) + tag).decode("ascii")


def decrypt_secret(token_str: str, secret: str) -> str:
    if not token_str or not token_str.startswith("v1:"):
        raise ValueError("Unsupported format")
    raw = base64.b64decode(token_str[3:])
    if len(raw) < 48:
        raise ValueError("Ciphertext too short")
    enc_key = hashlib.sha256(f"enc:{secret.strip()}".encode("utf-8")).digest()
    mac_key = hashlib.sha256(f"mac:{secret.strip()}".encode("utf-8")).digest()
    nonce, cipher, tag = raw[:16], raw[16:-32], raw[-32:]
    expected = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("Invalid MAC")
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
    return bytes(plain).decode("utf-8")


# -------------------- Helpers --------------------

def parse_wib_dt(val: str) -> datetime | None:
    s = str(val or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2})(?::(\d{2}))?)?", s)
    if not m:
        return None
    y, mo, d, hh, mm, ss = m.groups()
    try:
        return datetime(int(y), int(mo), int(d), int(hh or 0), int(mm or 0), int(ss or 0), tzinfo=WIB)
    except ValueError:
        return None


def fmt_short_date(d: datetime | None) -> str:
    if not d:
        return ""
    return f"{d.day:02d} {MONTHS[d.month - 1]} {d.year}"


def fmt_compact_range(start: datetime, end: datetime) -> str:
    if start.month == end.month and start.year == end.year:
        return f"{start.day:02d}–{end.day:02d} {MONTHS[end.month - 1]} {end.year}"
    return f"{start.day:02d} {MONTHS[start.month - 1]}–{end.day:02d} {MONTHS[end.month - 1]} {end.year}"


def get_validity_info(permit: dict) -> dict | None:
    start = parse_wib_dt(permit.get("tgl_mulai", ""))
    end = parse_wib_dt(permit.get("tgl_selesai", ""))
    if not start or not end:
        return None
    rng = f"{fmt_short_date(start)} – {fmt_short_date(end)}"
    compact = fmt_compact_range(start, end)
    end_label = fmt_short_date(end)
    now = datetime.now(WIB)
    if now < start:
        days = max(1, int(((start - now).total_seconds() + 86399) // 86400))
        return {"range": rng, "compactRange": compact, "endLabel": end_label, "badge": f"starts in {days}d", "expired": False}
    if now <= end:
        days = max(1, int(((end - now).total_seconds() + 86399) // 86400))
        badge = "ends today" if days <= 1 else f"{days}d left"
        return {"range": rng, "compactRange": compact, "endLabel": end_label, "badge": badge, "expired": False}
    days_ago = max(1, int((now - end).total_seconds() // 86400))
    return {"range": rng, "compactRange": compact, "endLabel": end_label, "badge": f"{days_ago}d overdue", "expired": True}


def make_progress_bar(done: int, total: int) -> str:
    if not total:
        return ""
    return "▰" * done + "▱" * max(0, total - done)


def is_pengawas_k3(item) -> bool:
    label = str((item or {}).get("role") or (item or {}).get("key") or "").lower()
    return "pengawas k3" in label


def order_k3_last(approvals) -> list[dict]:
    if not isinstance(approvals, list):
        return []
    return sorted(approvals, key=lambda x: 1 if is_pengawas_k3(x) else 0)


def get_next_stage_info(permit: dict) -> tuple[str, str]:
    approvals = order_k3_last(permit.get("approvals") or [])
    nxt = next((a for a in approvals if a.get("state") != "approved"), None)
    if not nxt:
        return "", ""
    role = nxt.get("role") or nxt.get("key") or ""
    since = parse_wib_dt(permit.get("pending_since") or permit.get("first_seen") or "")
    if not since:
        return role, ""
    hrs = int((datetime.now(WIB) - since).total_seconds() // 3600)
    if hrs < 1:
        return role, ""
    days, rem_h = divmod(hrs, 24)
    dur = f"{days}d {rem_h}h" if days > 0 else f"{rem_h}h"
    return role, dur


def is_pdf_ready(permit: dict) -> bool:
    return str(permit.get("status") or "").strip().lower() in {"in progress", "approved", "done"}


def matches_user(permit: dict, filter_label: str | None) -> bool:
    if not filter_label:
        return True
    target = filter_label.lower()
    return (
        str(permit.get("account_label") or "").lower() == target
        or target in str(permit.get("pengawas") or "").lower()
    )


def get_known_users(config: dict, state: dict) -> list[dict]:
    disabled = {str(x).lower() for x in (config.get("disabled_accounts") or [])}
    found = {}
    for item in config.get("accounts_meta") or []:
        lbl = str((item or {}).get("label") or "").strip()
        if lbl and lbl.lower() not in disabled:
            found[lbl.lower()] = {"label": lbl, "user": str(item.get("user") or "")}
    for p in (state or {}).values():
        lbl = str((p or {}).get("account_label") or "").strip()
        if lbl and lbl.lower() not in disabled and lbl.lower() not in found:
            found[lbl.lower()] = {"label": lbl, "user": ""}
    return list(found.values())


# -------------------- Views --------------------

def format_lokasi_compact(entry: dict) -> str:
    lok = str(entry.get("lokasi_kerja") or "").strip()
    return f"📍 {esc(lok)}\n" if lok and lok != "-" else ""


def show_status(chat_id: str, filter_label: str | None = None, thread_id=None) -> None:
    state = load_json("state.json", {})
    all_permits = list(state.values())
    active = [p for p in all_permits if not p.get("archived") and matches_user(p, filter_label)]
    approved_cnt = sum(1 for p in all_permits if is_pdf_ready(p) and matches_user(p, filter_label))

    cb_data = f"approved:user:{urllib.parse.quote(filter_label, safe='')}" if filter_label else "approved:all"
    approved_markup = {"inline_keyboard": [[{"text": f"✅ Approved Permits ({approved_cnt})", "callback_data": cb_data}]]}

    title = (
        f"📋 <b>Active Permits — {esc(filter_label)} ({len(active)})</b>"
        if filter_label
        else f"📋 <b>Active Permits — All Users ({len(active)})</b>"
    )

    if not active:
        msg = (
            f"{title}\n\nNo active permits found for <b>{esc(filter_label)}</b>."
            if filter_label
            else f"{title}\n\nNo active permits currently tracked."
        )
        send_msg(chat_id, msg, approved_markup, thread_id)
        return

    active.sort(key=lambda p: (
        1 if is_pengawas_k3({"role": get_next_stage_info(p)[0]}) else 0,
        str(p.get("account_label") or ""),
        str(p.get("nomor_formulir") or ""),
    ))

    cards = []
    for p in active:
        approvals = order_k3_last(p.get("approvals") or [])
        done_cnt = sum(1 for a in approvals if a.get("state") == "approved")
        total_cnt = len(approvals)
        bar = make_progress_bar(done_cnt, total_cnt)
        st_lower = str(p.get("status") or "").strip().lower()
        validity = get_validity_info(p)
        owner = p.get("account_label") or p.get("pengawas") or "-"
        form_no = esc(p.get("nomor_formulir") or p.get("id"))
        job = esc(p.get("nama_pekerjaan") or "-")
        link = f'<a href="{esc(p.get("url") or "https://hsse.pln.co.id")}">Buka Detail</a>'

        if st_lower == "in progress":
            if validity and validity["expired"]:
                cards.append(
                    f"🚨 <b>OVERDUE CLOSE-OUT</b> · <code>{form_no}</code> · <b>{esc(owner)}</b>\n"
                    f"<b>{job}</b>\n{format_lokasi_compact(p)}"
                    f"📅 Ended {esc(validity['endLabel'])} (<b>{esc(validity['badge'])}</b>) · Pending: <b>Pengawas K3</b> · {link}"
                )
            else:
                date_part = f"📅 {esc(validity['compactRange'])} (<b>{esc(validity['badge'])}</b>) · " if validity else ""
                cards.append(
                    f"🟢 <b>ACTIVE</b> · <code>{form_no}</code> · <b>{esc(owner)}</b>\n"
                    f"<b>{job}</b>\n{format_lokasi_compact(p)}"
                    f"{date_part}{bar} {done_cnt}/{total_cnt} · {link}"
                )
        else:
            role, dur = get_next_stage_info(p)
            dur_html = f" <i>(waiting {esc(dur)})</i>" if dur else ""
            next_part = f"⏱️ Next: <b>{esc(role)}</b>{dur_html} · " if role else ""
            cards.append(
                f"⏳ <b>WAITING ({done_cnt}/{total_cnt})</b> · <code>{form_no}</code> · <b>{esc(owner)}</b>\n"
                f"<b>{job}</b>\n{format_lokasi_compact(p)}"
                f"{next_part}{link}"
            )

    chunks = []
    buf = f"{title}\n\n"
    for card in cards:
        if len(buf) + len(card) + 2 > 3800:
            chunks.append(buf.strip())
            buf = ""
        buf += card + "\n\n"
    if buf.strip():
        chunks.append(buf.strip())

    for i, chunk in enumerate(chunks):
        send_msg(chat_id, chunk, approved_markup if i == len(chunks) - 1 else MAIN_KEYBOARD, thread_id)


def show_approved(chat_id: str, filter_label: str | None = None, thread_id=None) -> None:
    state = load_json("state.json", {})
    all_approved = [p for p in state.values() if is_pdf_ready(p)]
    approved = [p for p in all_approved if matches_user(p, filter_label)]
    approved.sort(key=lambda p: (
        0 if str(p.get("status") or "").strip().lower() == "in progress" else 1,
        # Reverse lexicographic for newest first via negative key isn't simple on strings, so sort twice:
    ))
    approved = sorted(
        approved,
        key=lambda p: (
            str(p.get("tgl_mulai") or p.get("last_checked") or ""),
            str(p.get("nomor_formulir") or ""),
        ),
        reverse=True,
    )
    approved.sort(key=lambda p: 0 if str(p.get("status") or "").strip().lower() == "in progress" else 1)

    title = (
        f"✅ <b>Approved Permits — {esc(filter_label)} ({len(approved)})</b>"
        if filter_label
        else f"✅ <b>Approved Permits ({len(approved)})</b>"
    )
    if not approved:
        markup = (
            {"inline_keyboard": [[{"text": f"✅ All Approved Permits ({len(all_approved)})", "callback_data": "approved:all"}]]}
            if (filter_label and all_approved)
            else MAIN_KEYBOARD
        )
        send_msg(chat_id, f"{title}\n\nNo approved permits recorded yet.", markup, thread_id)
        return

    max_items = 15
    shown = approved[:max_items]
    lines = [title, "Tap a button below to download (<code>⚡</code> = instant cached PDF):\n"]
    kb = []
    for i, p in enumerate(shown, 1):
        form_no = p.get("nomor_formulir") if (p.get("nomor_formulir") and p.get("nomor_formulir") != "-") else p.get("id")
        owner = p.get("account_label") or p.get("pengawas") or ""
        owner_tag = f" · <i>{esc(owner)}</i>" if owner else ""
        st_lower = str(p.get("status") or "").strip().lower()
        validity = get_validity_info(p)
        if st_lower == "in progress":
            if validity and validity["expired"]:
                state_tag = "🚨 <b>Overdue Close-Out</b>"
            else:
                v_badge = f" ({esc(validity['badge'])})" if validity else ""
                state_tag = f"🟢 <b>Active{v_badge}</b>"
        else:
            state_tag = "🏁 <b>Completed</b>"
        date_tag = f" · <code>{esc(validity['compactRange'])}</code>" if validity else ""
        lines.append(
            f"<b>{i}.</b> <code>{esc(form_no)}</code> · {state_tag}\n"
            f"    {esc(p.get('nama_pekerjaan') or '-')}{owner_tag}{date_tag}"
        )
        zap = "⚡ " if p.get("pdf_file_id") else ""
        kb.append([{"text": f"📥 {zap}PDF #{i} — {form_no}", "callback_data": f"pdf:{p.get('id')}"}])

    if len(approved) > max_items:
        lines.append(f"\n<i>Showing latest {max_items} of {len(approved)}. Use /find &lt;keyword&gt; or /pdf &lt;no. form&gt; for older permits.</i>")
    if filter_label and len(all_approved) > len(approved):
        kb.append([{"text": f"✅ All Approved Permits ({len(all_approved)})", "callback_data": "approved:all"}])

    send_msg(chat_id, "\n".join(lines), {"inline_keyboard": kb}, thread_id)


def search_permits(chat_id: str, keyword: str, thread_id=None) -> None:
    q = keyword.strip().lower()
    if not q:
        send_msg(chat_id, "❌ Please enter a keyword after /find.", MAIN_KEYBOARD, thread_id)
        return
    state = load_json("state.json", {})
    matches = []
    for p in state.values():
        hay = " ".join(str(p.get(k) or "") for k in (
            "id", "nomor_formulir", "nama_pekerjaan", "nama_perusahaan",
            "lokasi_kerja", "account_label", "pengawas", "status",
        )).lower()
        if q in hay:
            matches.append(p)
    if not matches:
        send_msg(chat_id, f"🔎 No permits matched <code>{esc(keyword)}</code>.", MAIN_KEYBOARD, thread_id)
        return
    matches.sort(key=lambda p: str(p.get("tgl_mulai") or p.get("last_checked") or ""), reverse=True)
    lines = [f'🔎 <b>Search Results for "{esc(keyword)}" ({len(matches)})</b>\n']
    kb = []
    for i, p in enumerate(matches[:10], 1):
        form_no = p.get("nomor_formulir") if (p.get("nomor_formulir") and p.get("nomor_formulir") != "-") else p.get("id")
        owner = p.get("account_label") or p.get("pengawas") or "-"
        st_lower = str(p.get("status") or "").strip().lower()
        validity = get_validity_info(p)
        if st_lower == "in progress":
            v_badge = f" ({esc(validity['badge'])})" if validity else ""
            badge = "🚨 <b>Overdue Close-Out</b>" if (validity and validity["expired"]) else f"🟢 <b>Active{v_badge}</b>"
        elif is_pdf_ready(p):
            badge = "🏁 <b>Completed</b>"
        else:
            badge = f"⏳ {esc(p.get('status') or 'Waiting')}"
        lines.append(
            f"<b>{i}.</b> <code>{esc(form_no)}</code> · {badge}\n"
            f"    {esc(p.get('nama_pekerjaan') or '-')} · <i>{esc(owner)}</i>"
        )
        if is_pdf_ready(p):
            zap = "⚡ " if p.get("pdf_file_id") else ""
            kb.append([{"text": f"📥 {zap}PDF #{i} — {form_no}", "callback_data": f"pdf:{p.get('id')}"}])
    send_msg(chat_id, "\n".join(lines), {"inline_keyboard": kb} if kb else MAIN_KEYBOARD, thread_id)


def show_users_menu(chat_id: str, edit_msg_id: int | None = None, thread_id=None) -> None:
    cfg = load_json("config.json", {})
    state = load_json("state.json", {})
    users = get_known_users(cfg, state)
    active = [p for p in state.values() if not p.get("archived")]

    lines = [
        f"👥 <b>Monitored Inspekta Users ({len(users)})</b>",
        "Select a user to view active permits or run a live check:\n",
    ]
    kb = []
    for u in users:
        lbl = u["label"]
        cnt = sum(1 for p in active if matches_user(p, lbl))
        utag = f" (<code>{esc(u['user'])}</code>)" if u["user"] else ""
        lines.append(f"• <b>{esc(lbl)}</b>{utag} — {cnt} active")
        enc = urllib.parse.quote(lbl, safe="")
        kb.append([
            {"text": f"📋 {lbl} ({cnt})", "callback_data": f"user:status:{enc}"},
            {"text": f"🔄 Check {lbl}", "callback_data": f"user:check:{enc}"},
        ])
    if not users:
        lines.append("<i>No users registered yet. Tap Add User below.</i>")
    kb.append([{"text": f"📋 All Users Status ({len(active)})", "callback_data": "status:all"}])
    kb.append([
        {"text": "➕ Add User", "callback_data": "user:add"},
        {"text": "➖ Remove User", "callback_data": "user:remove_menu"},
    ])
    text = "\n".join(lines)
    markup = {"inline_keyboard": kb}
    if edit_msg_id:
        edit_msg(chat_id, edit_msg_id, text, markup)
    else:
        send_msg(chat_id, text, markup, thread_id)


def show_remove_user_menu(chat_id: str, edit_msg_id: int) -> None:
    users = get_known_users(load_json("config.json", {}), load_json("state.json", {}))
    if not users:
        edit_msg(chat_id, edit_msg_id, "ℹ️ No active users available to remove.", {"inline_keyboard": [[{"text": "⬅️ Back to Users", "callback_data": "users:menu"}]]})
        return
    rows = [
        [{"text": f"🗑️ Remove {u['label']}" + (f" ({u['user']})" if u['user'] else ""), "callback_data": f"user:del_confirm:{urllib.parse.quote(u['label'], safe='')}"}]
        for u in users
    ]
    rows.append([{"text": "⬅️ Back", "callback_data": "users:menu"}])
    edit_msg(chat_id, edit_msg_id, "➖ <b>Select a user to remove:</b>", {"inline_keyboard": rows})


# -------------------- Account Wizard (local config.json) --------------------

def clear_wizard() -> None:
    with CONFIG_LOCK:
        cfg = load_json("config.json", {})
        if "pending_wizard" in cfg:
            cfg.pop("pending_wizard", None)
            save_json("config.json", cfg)


def save_new_account(chat_id: str, new_acc: dict, thread_id=None) -> None:
    with CONFIG_LOCK:
        cfg = load_json("config.json", {})
        accounts = []
        if cfg.get("encrypted_accounts"):
            try:
                accounts = json.loads(decrypt_secret(cfg["encrypted_accounts"], TOKEN))
            except Exception:
                accounts = []
        idx = next((i for i, a in enumerate(accounts) if a["label"].lower() == new_acc["label"].lower()), -1)
        if idx >= 0:
            accounts[idx] = new_acc
        else:
            accounts.append(new_acc)
        cfg["disabled_accounts"] = [x for x in (cfg.get("disabled_accounts") or []) if str(x).lower() != new_acc["label"].lower()]
        meta_map = {str(m["label"]).lower(): m for m in (cfg.get("accounts_meta") or []) if m and m.get("label")}
        for a in accounts:
            meta_map[a["label"].lower()] = {"label": a["label"], "user": a["user"]}
        cfg["encrypted_accounts"] = encrypt_secret(json.dumps(accounts), TOKEN)
        cfg["accounts_meta"] = list(meta_map.values())
        cfg.pop("pending_wizard", None)
        save_json("config.json", cfg)

    send_msg(
        chat_id,
        f"✅ Saved user <b>{esc(new_acc['label'])}</b> (<code>{esc(new_acc['user'])}</code>) securely.\n"
        f"Tap <b>👥 Users</b> to view or run a live check.",
        MAIN_KEYBOARD,
        thread_id,
    )


def remove_account(chat_id: str, label: str, thread_id=None) -> None:
    with CONFIG_LOCK:
        cfg = load_json("config.json", {})
        accounts = []
        if cfg.get("encrypted_accounts"):
            try:
                accounts = json.loads(decrypt_secret(cfg["encrypted_accounts"], TOKEN))
            except Exception:
                accounts = []
        filtered = [a for a in accounts if a["label"].lower() != label.lower()]
        cfg["encrypted_accounts"] = encrypt_secret(json.dumps(filtered), TOKEN)
        cfg["accounts_meta"] = [m for m in (cfg.get("accounts_meta") or []) if str(m.get("label") or "").lower() != label.lower()]
        disabled = {str(x) for x in (cfg.get("disabled_accounts") or [])}
        disabled.add(label)
        cfg["disabled_accounts"] = sorted(disabled)
        cfg.pop("pending_wizard", None)
        save_json("config.json", cfg)

    send_msg(chat_id, f"🗑️ Removed user <b>{esc(label)}</b> from monitoring.", MAIN_KEYBOARD, thread_id)


# -------------------- Dispatch & Instant Cached PDF --------------------

def run_monitor_async(chat_id: str, cmd: str, target: str, confirm_msg: str, thread_id=None) -> None:
    send_msg(chat_id, confirm_msg, MAIN_KEYBOARD, thread_id)

    def _worker():
        lock_fd = open(LOCK_FILE, "w")
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock_fd.close()
            send_msg(chat_id, "⏳ A check is already running on Hub. Please wait a minute and try again.", MAIN_KEYBOARD, thread_id)
            return
        try:
            env = os.environ.copy()
            env["CDP_URL"] = CDP_URL
            env["EVENT_NAME"] = "repository_dispatch"
            env["CMD_NAME"] = cmd
            if target:
                env["CMD_TARGET"] = target
            print(f"[bot] Starting monitor.py cmd={cmd} target={target!r}", flush=True)
            res = subprocess.run(
                [PYTHON_BIN, MONITOR_PY],
                cwd=str(BASE_DIR),
                env=env,
                timeout=300,
            )
            print(f"[bot] Finished monitor.py cmd={cmd} exit={res.returncode}", flush=True)
            if res.returncode != 0:
                send_msg(chat_id, f"⚠️ <code>monitor.py</code> failed during <code>{esc(cmd)}</code> (exit {res.returncode}).", MAIN_KEYBOARD, thread_id)
        except subprocess.TimeoutExpired:
            send_msg(chat_id, f"⚠️ <code>{esc(cmd)}</code> timed out after 5 minutes.", MAIN_KEYBOARD, thread_id)
        except Exception as e:
            send_msg(chat_id, f"⚠️ Error running <code>{esc(cmd)}</code>: <code>{esc(e)}</code>", MAIN_KEYBOARD, thread_id)
        finally:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
                lock_fd.close()
            except Exception:
                pass

    threading.Thread(target=_worker, daemon=True).start()


def trigger_pdf(chat_id: str, raw_target: str, thread_id=None) -> None:
    clean = raw_target.strip()
    force_refresh = False
    if clean.lower().startswith("refresh "):
        force_refresh = True
        clean = clean[8:].strip()
    if not clean:
        send_msg(chat_id, "❌ Please provide a permit number or URL.", MAIN_KEYBOARD, thread_id)
        return

    state = load_json("state.json", {})
    low = clean.lower()
    found = state.get(clean) or next(
        (p for p in state.values() if str(p.get("id") or "").lower() == low or str(p.get("nomor_formulir") or "").lower() == low),
        None,
    )
    display_target = found["nomor_formulir"] if (found and found.get("nomor_formulir") and found["nomor_formulir"] != "-") else clean

    if found and found.get("pdf_file_id") and not force_refresh:
        validity = get_validity_info(found)
        period_line = f"\n📅 Berlaku: <code>{esc(validity['range'])}</code>" if validity else ""
        body = {
            "chat_id": chat_id,
            "document": found["pdf_file_id"],
            "caption": (
                f"📄 <b>Working Permit PDF</b> ⚡\n"
                f"<code>{esc(found.get('nomor_formulir') or found.get('id') or '-')}</code> · <b>{esc(found.get('account_label') or found.get('pengawas') or '-')}</b>\n"
                f"<b>{esc(found.get('nama_pekerjaan') or '-')}</b>{period_line}"
            ),
            "parse_mode": "HTML",
        }
        if thread_id:
            body["message_thread_id"] = thread_id
        try:
            res = tg_call("sendDocument", body, timeout=20)
            if res.get("ok"):
                return
        except Exception as e:
            print(f"[bot] cached sendDocument error: {e}", flush=True)

    run_monitor_async(chat_id, "pdf", clean, f"📄 Fetching PDF for <code>{esc(display_target)}</code>...", thread_id)


# -------------------- Handlers --------------------

def handle_message(msg: dict) -> None:
    raw_text = (msg.get("text") or "").strip()
    if not raw_text:
        return
    chat = msg.get("chat") or {}
    chat_id = str(chat.get("id", ""))
    thread_id = msg.get("message_thread_id")
    sender_id = str((msg.get("from") or {}).get("id") or "")
    is_private = chat.get("type") == "private"
    text = normalize_cmd(raw_text)
    reply_text = (msg.get("reply_to_message") or {}).get("text") or ""

    if text == "/chatid":
        topic_line = f"\nTopic ID: <code>{thread_id}</code>" if thread_id else ""
        send_msg(chat_id, f"🆔 <b>Chat ID:</b> <code>{chat_id}</code>{topic_line}", None, thread_id)
        return
    if not is_authorized(chat_id):
        return

    if text in {"/cancel", "❌ Cancel"}:
        clear_wizard()
        send_msg(chat_id, "Cancelled.", MAIN_KEYBOARD, thread_id)
        return

    if "🔍 Reply with the Nomor Formulir" in reply_text:
        run_monitor_async(chat_id, "watch", raw_text, f"🔍 Searching for <code>{esc(raw_text)}</code> across your accounts...", thread_id)
        return
    if "📄 Reply with the Nomor Formulir" in reply_text:
        trigger_pdf(chat_id, raw_text, thread_id)
        return
    if "🔎 Reply with a keyword" in reply_text:
        search_permits(chat_id, raw_text, thread_id)
        return

    if text in {"/start", "/help", "🏠 Menu"}:
        clear_wizard()
        send_msg(
            chat_id,
            "⚡ <b>PLN Inspekta Permit Monitor</b>\n\n"
            "• <b>📋 Status</b> — Active permits, bottlenecks & approved PDFs\n"
            "• <b>👥 Users</b> — Per-user status, individual checks & account management\n"
            "• <b>🔄 Check Now</b> — Run live check across all accounts\n"
            "• <b>🔍 Watch Permit</b> — Track a specific Nomor Formulir or URL\n"
            "• <b>/find &lt;keyword&gt;</b> — Search by job title, location, user, or form no.\n"
            "• <b>/pdf &lt;no. form&gt;</b> — Instant PDF export (add <code>refresh</code> to re-fetch)",
            MAIN_KEYBOARD,
            thread_id,
        )
        return
    if text in {"📋 Status", "/status"}:
        show_status(chat_id, None, thread_id)
        return
    if text in {"👥 Users", "/users"}:
        show_users_menu(chat_id, None, thread_id)
        return
    if text in {"🔄 Check Now", "/check"}:
        run_monitor_async(chat_id, "check", "", "🔄 Triggered live check across all accounts...", thread_id)
        return
    if text in {"🔍 Watch Permit", "/watch"}:
        send_msg(
            chat_id,
            "🔍 Reply with the <b>Nomor Formulir</b> (e.g. <code>0013/25002540/XII/2026</code>) or full Inspekta permit URL:",
            {"force_reply": True, "selective": True},
            thread_id,
        )
        return
    if text.startswith("/watch "):
        run_monitor_async(chat_id, "watch", text[7:].strip(), f"🔍 Searching for <code>{esc(text[7:].strip())}</code> across your accounts...", thread_id)
        return
    if text == "/find":
        send_msg(
            chat_id,
            "🔎 Reply with a keyword (e.g. <code>Kapasitor</code>, <code>Nganjuk</code>, <code>Yazid</code>, or form number):",
            {"force_reply": True, "selective": True},
            thread_id,
        )
        return
    if text.startswith("/find "):
        search_permits(chat_id, text[6:].strip(), thread_id)
        return
    if text == "/pdf":
        send_msg(
            chat_id,
            "📄 Reply with the <b>Nomor Formulir</b> (e.g. <code>0048/25002530/XII/2026</code>) or full Inspekta permit URL to download its PDF:",
            {"force_reply": True, "selective": True},
            thread_id,
        )
        return
    if text.startswith("/pdf "):
        trigger_pdf(chat_id, text[5:].strip(), thread_id)
        return

    if text not in MENU_COMMANDS:
        cfg = load_json("config.json", {})
        wiz = cfg.get("pending_wizard")
        if wiz and wiz.get("expires", 0) > time.time() * 1000 and (not wiz.get("userId") or wiz["userId"] == sender_id):
            step = wiz.get("step")
            if step == 1:
                label = re.sub(r"[^\w\s.-]", "", raw_text).strip()
                if not label:
                    send_msg(chat_id, "❌ Invalid label. Reply with a display name (e.g. <code>Budi</code>) or /cancel:", {"force_reply": True, "selective": True}, thread_id)
                    return
                with CONFIG_LOCK:
                    cfg = load_json("config.json", {})
                    cfg["pending_wizard"] = {"step": 2, "userId": sender_id, "label": label, "expires": int(time.time() * 1000) + 600_000}
                    save_json("config.json", cfg)
                send_msg(chat_id, f"➕ <b>Step 2/3 — Username</b>\nLabel: <b>{esc(label)}</b>\n\nReply with the <b>Inspekta Username</b> (e.g. <code>JBM_233</code>) or /cancel:", {"force_reply": True, "selective": True}, thread_id)
                return
            if step == 2:
                username = raw_text.strip()
                if not username:
                    send_msg(chat_id, "❌ Invalid username. Reply with the Inspekta username or /cancel:", {"force_reply": True, "selective": True}, thread_id)
                    return
                with CONFIG_LOCK:
                    cfg = load_json("config.json", {})
                    cfg["pending_wizard"] = {"step": 3, "userId": sender_id, "label": wiz["label"], "user": username, "expires": int(time.time() * 1000) + 600_000}
                    save_json("config.json", cfg)
                send_msg(chat_id, f"➕ <b>Step 3/3 — Password</b>\nAccount: <b>{esc(wiz['label'])}</b> (<code>{esc(username)}</code>)\n\nReply with the <b>Inspekta Password</b> (will be deleted immediately):", {"force_reply": True, "selective": True}, thread_id)
                return
            if step == 3:
                delete_msg(chat_id, int(msg["message_id"]))
                save_new_account(chat_id, {"label": wiz["label"], "user": wiz["user"], "pass": raw_text}, thread_id)
                return

    if is_private:
        send_msg(chat_id, "Use the menu buttons below:", MAIN_KEYBOARD, thread_id)


def handle_callback(cb: dict) -> None:
    msg = cb.get("message") or {}
    chat_id = str((msg.get("chat") or {}).get("id", ""))
    message_id = int(msg.get("message_id") or 0)
    thread_id = msg.get("message_thread_id")
    sender_id = str((cb.get("from") or {}).get("id") or "")
    data = str(cb.get("data") or "")

    if not is_authorized(chat_id):
        answer_cb(cb["id"], "Unauthorized")
        return
    answer_cb(cb["id"], "⏳ Loading...")

    if data == "users:menu":
        clear_wizard()
        show_users_menu(chat_id, message_id, thread_id)
    elif data == "status:all":
        show_status(chat_id, None, thread_id)
    elif data == "approved:all":
        show_approved(chat_id, None, thread_id)
    elif data.startswith("approved:user:"):
        show_approved(chat_id, urllib.parse.unquote(data[len("approved:user:"):]), thread_id)
    elif data.startswith("pdf:"):
        trigger_pdf(chat_id, data[4:], thread_id)
    elif data.startswith("user:status:"):
        show_status(chat_id, urllib.parse.unquote(data[len("user:status:"):]), thread_id)
    elif data.startswith("user:check:"):
        lbl = urllib.parse.unquote(data[len("user:check:"):])
        run_monitor_async(chat_id, "check_user", lbl, f"🔄 Triggered live check for <b>{esc(lbl)}</b>...", thread_id)
    elif data == "user:add":
        with CONFIG_LOCK:
            cfg = load_json("config.json", {})
            cfg["pending_wizard"] = {"step": 1, "userId": sender_id, "expires": int(time.time() * 1000) + 600_000}
            save_json("config.json", cfg)
        send_msg(chat_id, "➕ <b>Step 1/3 — Display Label</b>\nReply with the <b>User Display Label</b> (e.g. <code>Budi</code>) or /cancel:", {"force_reply": True, "selective": True}, thread_id)
    elif data == "user:remove_menu":
        show_remove_user_menu(chat_id, message_id)
    elif data.startswith("user:del_confirm:"):
        lbl = urllib.parse.unquote(data[len("user:del_confirm:"):])
        edit_msg(
            chat_id, message_id,
            f"⚠️ Remove user <b>{esc(lbl)}</b> from Inspekta monitoring?",
            {"inline_keyboard": [[{"text": f"✅ Yes, Remove {lbl}", "callback_data": f"user:del_exec:{urllib.parse.quote(lbl, safe='')}"}, {"text": "Cancel", "callback_data": "users:menu"}]]},
        )
    elif data.startswith("user:del_exec:"):
        lbl = urllib.parse.unquote(data[len("user:del_exec:"):])
        remove_account(chat_id, lbl, thread_id)
        show_users_menu(chat_id, message_id, thread_id)


def self_test() -> None:
    enc = encrypt_secret('[{"label":"A","user":"u","pass":"p"}]', "secret123")
    assert decrypt_secret(enc, "secret123") == '[{"label":"A","user":"u","pass":"p"}]'
    assert normalize_cmd("/watch@MonitorWPBot 123") == "/watch 123"
    assert make_progress_bar(6, 7) == "▰▰▰▰▰▰▱"
    assert is_pengawas_k3({"role": "Pengawas K3"}) and not is_pengawas_k3({"role": "Supervisor K3L"})
    assert [x["role"] for x in order_k3_last([{"role": "Pengawas K3"}, {"role": "Direksi"}])] == ["Direksi", "Pengawas K3"]
    print("SELF_TEST_OK")


def main() -> None:
    if "--self-test" in sys.argv:
        self_test()
        return
    if not TOKEN:
        raise SystemExit("Missing TELEGRAM_TOKEN")

    offset = 0
    print(f"[bot] Polling started for {len(ALLOWED_CHATS)} allowed chat(s).", flush=True)
    while True:
        try:
            data = tg_call("getUpdates", {"offset": offset, "timeout": 30, "allowed_updates": ["message", "callback_query"]}, timeout=40)
            for upd in data.get("result", []):
                offset = max(offset, int(upd["update_id"]) + 1)
                if "message" in upd:
                    handle_message(upd["message"])
                elif "callback_query" in upd:
                    handle_callback(upd["callback_query"])
        except urllib.error.HTTPError as e:
            print(f"[bot] HTTP error {e.code}: {e.reason}", flush=True)
            time.sleep(5)
        except Exception as e:
            print(f"[bot] Poll error: {e}", flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
