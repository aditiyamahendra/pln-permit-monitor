#!/usr/bin/env python3
"""1:1 local port of the PLN Permit Monitor Cloudflare Worker (stdlib only)."""
import base64
import fcntl
import hashlib
import hmac
import html
import json
import os
import queue
import re
import secrets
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

TEXTS = {
    "en": {
        "btn_status": "📋 Status",
        "btn_approved": "✅ Approved",
        "btn_check": "🔄 Check Now",
        "btn_settings": "⚙️ Settings",
        "btn_users": "👥 Users",
        "btn_licenses": "🪪 Licenses",
        "btn_lang": "🌐 Language: EN",
        "btn_help": "❓ Help",
        "btn_back_settings": "⬅️ Settings",
        "btn_back_users": "⬅️ Back to Users",
        "btn_back": "⬅️ Back",
        "btn_add_user": "➕ Add User",
        "btn_remove_user": "➖ Remove User",
        "btn_cancel": "Cancel",
        "settings_title": "⚙️ <b>Settings</b>",
        "settings_desc": "Manage language, monitored users, and commands:",
        "lang_updated": "🌐 Language switched to <b>English</b>.",
        "lang_usage": "Usage: <code>/lang en</code> or <code>/lang id</code>",
        "help_text": (
            "⚡ <b>PLN Inspekta Permit Monitor</b>\n\n"
            "• <b>📋 Status</b> — Active permits &amp; bottlenecks\n"
            "• <b>✅ Approved</b> — Approved permits &amp; instant PDFs\n"
            "• <b>🔄 Check Now</b> — Run live check across all accounts\n"
            "• <b>⚙️ Settings</b> — Users, language (EN/ID) &amp; help\n"
            "• <b>/watch &lt;form/url&gt;</b> — Track a specific permit\n"
            "• <b>/find &lt;keyword&gt;</b> — Search by job, location, user, or form no.\n"
            "• <b>/pdf &lt;form no.&gt;</b> — Instant PDF (add <code>refresh</code> to re-fetch)\n"
            "• <b>/lang &lt;en|id&gt;</b> — Switch bot language"
        ),
        "cancelled": "Cancelled.",
        "loading": "⏳ Loading...",
        "unauthorized": "Unauthorized",
        "use_menu": "Use the menu buttons below:",
        "active_user_title": "📋 <b>Active Permits — {label} ({cnt})</b>",
        "active_all_title": "📋 <b>Active Permits — All Users ({cnt})</b>",
        "no_active_user": "No active permits found for <b>{label}</b>.",
        "no_active_all": "No active permits currently tracked.",
        "approved_btn": "✅ Approved Permits ({cnt})",
        "approved_all_btn": "✅ All Approved Permits ({cnt})",
        "approved_user_title": "✅ <b>Approved Permits — {label} ({cnt})</b>",
        "approved_all_title": "✅ <b>Approved Permits ({cnt})</b>",
        "no_approved": "No approved permits recorded yet.",
        "approved_hint": "Tap a button below to download (<code>⚡</code> = instant cached PDF):\n",
        "approved_more": "\n<i>Showing latest {max_items} of {total}. Use /find &lt;keyword&gt; or /pdf &lt;no. form&gt; for older permits.</i>",
        "find_empty": "❌ Please enter a keyword after /find.",
        "find_none": "🔎 No permits matched <code>{q}</code>.",
        "find_title": '🔎 <b>Search Results for "{q}" ({cnt})</b>\n',
        "users_title": "👥 <b>Monitored Inspekta Users ({cnt})</b>",
        "users_desc": "Select a user to view active permits or run a live check:\n",
        "users_none": "<i>No users registered yet. Tap Add User below.</i>",
        "users_active": "active",
        "users_check": "🔄 Check {label}",
        "users_all_status": "📋 All Users Status ({cnt})",
        "users_remove_empty": "ℹ️ No active users available to remove.",
        "users_remove_title": "➖ <b>Select a user to remove:</b>",
        "users_remove_btn": "🗑️ Remove {label}",
        "users_del_confirm": "⚠️ Remove user <b>{label}</b> from Inspekta monitoring?",
        "users_del_yes": "✅ Yes, Remove {label}",
        "users_saved": "✅ Saved user <b>{label}</b> (<code>{user}</code>) securely.\nTap <b>⚙️ Settings → 👥 Users</b> to view or run a live check.",
        "users_removed": "🗑️ Removed user <b>{label}</b> from monitoring.",
        "watch_prompt": "🔍 Reply with the <b>Nomor Formulir</b> (e.g. <code>0013/25002540/XII/2026</code>) or full Inspekta permit URL:",
        "watch_start": "🔍 Searching for <code>{target}</code> across your accounts...",
        "find_prompt": "🔎 Reply with a keyword (e.g. <code>Kapasitor</code>, <code>Nganjuk</code>, <code>Yazid</code>, or form number):",
        "pdf_prompt": "📄 Reply with the <b>Nomor Formulir</b> (e.g. <code>0048/25002530/XII/2026</code>) or full Inspekta permit URL to download its PDF:",
        "pdf_missing": "❌ Please provide a permit number or URL.",
        "pdf_start": "📄 Fetching PDF for <code>{target}</code>...",
        "check_start": "🔄 Triggered live check across all accounts...",
        "check_user_start": "🔄 Triggered live check for <b>{label}</b>...",
        "job_queued": "⏳ Another job is running. Added to queue (#{pos}).",
        "job_dup_running": "⏳ That job is already running. Please wait for it to finish.",
        "job_dup_queued": "⏳ That job is already in the queue (#{pos}).",
        "job_failed": "⚠️ <code>monitor.py</code> failed during <code>{cmd}</code> (exit {code}).",
        "job_timeout": "⚠️ <code>{cmd}</code> timed out after 5 minutes.",
        "job_error": "⚠️ Error running <code>{cmd}</code>: <code>{err}</code>",
        "wiz_step1": "➕ <b>Step 1/3 — Display Label</b>\nReply with the <b>User Display Label</b> (e.g. <code>Budi</code>) or /cancel:",
        "wiz_bad_label": "❌ Invalid label. Reply with a display name (e.g. <code>Budi</code>) or /cancel:",
        "wiz_step2": "➕ <b>Step 2/3 — Username</b>\nLabel: <b>{label}</b>\n\nReply with the <b>Inspekta Username</b> (e.g. <code>JBM_233</code>) or /cancel:",
        "wiz_bad_user": "❌ Invalid username. Reply with the Inspekta username or /cancel:",
        "wiz_step3": "➕ <b>Step 3/3 — Password</b>\nAccount: <b>{label}</b> (<code>{user}</code>)\n\nReply with the <b>Inspekta Password</b> (will be deleted immediately):",
        "lic_title": "🪪 <b>K3 Licenses ({cnt})</b>",
        "lic_none": "<i>No licenses recorded yet. Tap Add License below.</i>",
        "lic_add_btn": "➕ Add License",
        "lic_pick_title": "🪪 <b>Add License — Select Person</b>\nPick a monitored user or choose Other:",
        "lic_pick_other": "➕ Other / External",
        "lic_step1": "🪪 <b>Step 1/3 — Name</b>\nReply with the <b>Person's Name</b> (e.g. <code>Budi</code>) or /cancel:",
        "lic_bad_name": "❌ Invalid name. Reply with a name or /cancel:",
        "lic_step2": "🪪 <b>Step 2/3 — License Type</b>\nPerson: <b>{label}</b>\n\nReply with the <b>License Type</b> (e.g. <code>Pengawas K3</code>, <code>AK3U</code>) or /cancel:",
        "lic_bad_type": "❌ Invalid license type. Reply with a license name or /cancel:",
        "lic_step3": "🪪 <b>Step 3/3 — Expiry Date</b>\n{label} — <b>{lic}</b>\n\nReply with the expiry date in <code>YYYY-MM-DD</code> format (e.g. <code>2027-06-30</code>) or /cancel:",
        "lic_bad_date": "❌ Invalid date. Use <code>YYYY-MM-DD</code> (e.g. <code>2027-06-30</code>) or /cancel:",
        "lic_saved": "✅ Saved license <b>{lic}</b> for <b>{label}</b> (expires <code>{exp}</code>).",
        "lic_edit_prompt": "✏️ <b>Update Expiry Date</b>\n{label} — <b>{lic}</b>\nCurrent: <code>{exp}</code>\n\nReply with the new date (<code>YYYY-MM-DD</code>) or /cancel:",
        "lic_updated": "✅ Updated <b>{label}</b> — <b>{lic}</b> expiry to <code>{exp}</code> (reminders reset).",
        "lic_del_confirm": "⚠️ Remove license <b>{lic}</b> for <b>{label}</b>?",
        "lic_del_yes": "✅ Yes, Remove",
        "lic_removed": "🗑️ Removed license <b>{lic}</b> for <b>{label}</b>.",
        "lic_expired": "Expired {days}d ago",
        "lic_days_left": "{days}d left",
        "lic_not_found": "⚠️ License not found.",
    },
    "id": {
        "btn_status": "📋 Status",
        "btn_approved": "✅ Disetujui",
        "btn_check": "🔄 Cek Sekarang",
        "btn_settings": "⚙️ Pengaturan",
        "btn_users": "👥 Pengguna",
        "btn_licenses": "🪪 Lisensi",
        "btn_lang": "🌐 Bahasa: ID",
        "btn_help": "❓ Bantuan",
        "btn_back_settings": "⬅️ Pengaturan",
        "btn_back_users": "⬅️ Kembali ke Pengguna",
        "btn_back": "⬅️ Kembali",
        "btn_add_user": "➕ Tambah Pengguna",
        "btn_remove_user": "➖ Hapus Pengguna",
        "btn_cancel": "Batal",
        "settings_title": "⚙️ <b>Pengaturan</b>",
        "settings_desc": "Atur bahasa, daftar pengguna, dan panduan perintah:",
        "lang_updated": "🌐 Bahasa diubah ke <b>Bahasa Indonesia</b>.",
        "lang_usage": "Penggunaan: <code>/lang en</code> atau <code>/lang id</code>",
        "help_text": (
            "⚡ <b>PLN Inspekta Permit Monitor</b>\n\n"
            "• <b>📋 Status</b> — Izin aktif &amp; antrean persetujuan\n"
            "• <b>✅ Disetujui</b> — Izin disetujui &amp; PDF instan\n"
            "• <b>🔄 Cek Sekarang</b> — Cek langsung semua akun\n"
            "• <b>⚙️ Pengaturan</b> — Pengguna, bahasa (EN/ID) &amp; bantuan\n"
            "• <b>/watch &lt;no. form/url&gt;</b> — Pantau izin tertentu\n"
            "• <b>/find &lt;kata kunci&gt;</b> — Cari judul, lokasi, pengguna, atau no. form\n"
            "• <b>/pdf &lt;no. form&gt;</b> — PDF instan (tambah <code>refresh</code> untuk muat ulang)\n"
            "• <b>/lang &lt;en|id&gt;</b> — Ganti bahasa bot"
        ),
        "cancelled": "Dibatalkan.",
        "loading": "⏳ Memuat...",
        "unauthorized": "Tidak diizinkan",
        "use_menu": "Gunakan tombol menu di bawah:",
        "active_user_title": "📋 <b>Izin Aktif — {label} ({cnt})</b>",
        "active_all_title": "📋 <b>Izin Aktif — Semua Pengguna ({cnt})</b>",
        "no_active_user": "Tidak ada izin aktif untuk <b>{label}</b>.",
        "no_active_all": "Belum ada izin aktif yang dipantau.",
        "approved_btn": "✅ Izin Disetujui ({cnt})",
        "approved_all_btn": "✅ Semua Izin Disetujui ({cnt})",
        "approved_user_title": "✅ <b>Izin Disetujui — {label} ({cnt})</b>",
        "approved_all_title": "✅ <b>Izin Disetujui ({cnt})</b>",
        "no_approved": "Belum ada izin yang disetujui.",
        "approved_hint": "Ketuk tombol di bawah untuk unduh (<code>⚡</code> = PDF cache instan):\n",
        "approved_more": "\n<i>Menampilkan {max_items} terbaru dari {total}. Gunakan /find &lt;kata kunci&gt; atau /pdf &lt;no. form&gt; untuk izin lama.</i>",
        "find_empty": "❌ Masukkan kata kunci setelah /find.",
        "find_none": "🔎 Tidak ada izin yang cocok dengan <code>{q}</code>.",
        "find_title": '🔎 <b>Hasil Pencarian "{q}" ({cnt})</b>\n',
        "users_title": "👥 <b>Pengguna Inspekta Dipantau ({cnt})</b>",
        "users_desc": "Pilih pengguna untuk melihat izin aktif atau cek langsung:\n",
        "users_none": "<i>Belum ada pengguna terdaftar. Ketuk Tambah Pengguna di bawah.</i>",
        "users_active": "aktif",
        "users_check": "🔄 Cek {label}",
        "users_all_status": "📋 Status Semua Pengguna ({cnt})",
        "users_remove_empty": "ℹ️ Tidak ada pengguna aktif untuk dihapus.",
        "users_remove_title": "➖ <b>Pilih pengguna yang akan dihapus:</b>",
        "users_remove_btn": "🗑️ Hapus {label}",
        "users_del_confirm": "⚠️ Hapus pengguna <b>{label}</b> dari pemantauan Inspekta?",
        "users_del_yes": "✅ Ya, Hapus {label}",
        "users_saved": "✅ Pengguna <b>{label}</b> (<code>{user}</code>) tersimpan aman.\nKetuk <b>⚙️ Pengaturan → 👥 Pengguna</b> untuk melihat atau cek langsung.",
        "users_removed": "🗑️ Pengguna <b>{label}</b> dihapus dari pemantauan.",
        "watch_prompt": "🔍 Balas dengan <b>Nomor Formulir</b> (mis. <code>0013/25002540/XII/2026</code>) atau URL izin Inspekta:",
        "watch_start": "🔍 Mencari <code>{target}</code> di akun Anda...",
        "find_prompt": "🔎 Balas dengan kata kunci (mis. <code>Kapasitor</code>, <code>Nganjuk</code>, <code>Yazid</code>, atau no. form):",
        "pdf_prompt": "📄 Balas dengan <b>Nomor Formulir</b> (mis. <code>0048/25002530/XII/2026</code>) atau URL izin Inspekta untuk unduh PDF:",
        "pdf_missing": "❌ Masukkan nomor izin atau URL.",
        "pdf_start": "📄 Mengambil PDF untuk <code>{target}</code>...",
        "check_start": "🔄 Cek langsung semua akun dimulai...",
        "check_user_start": "🔄 Cek langsung untuk <b>{label}</b> dimulai...",
        "job_queued": "⏳ Proses lain sedang berjalan. Masuk antrean (#{pos}).",
        "job_dup_running": "⏳ Proses tersebut sedang berjalan. Mohon tunggu selesai.",
        "job_dup_queued": "⏳ Proses tersebut sudah ada di antrean (#{pos}).",
        "job_failed": "⚠️ <code>monitor.py</code> gagal saat <code>{cmd}</code> (exit {code}).",
        "job_timeout": "⚠️ <code>{cmd}</code> timeout setelah 5 menit.",
        "job_error": "⚠️ Error menjalankan <code>{cmd}</code>: <code>{err}</code>",
        "wiz_step1": "➕ <b>Langkah 1/3 — Nama Label</b>\nBalas dengan <b>Label Tampilan Pengguna</b> (mis. <code>Budi</code>) atau /cancel:",
        "wiz_bad_label": "❌ Label tidak valid. Balas dengan nama tampilan (mis. <code>Budi</code>) atau /cancel:",
        "wiz_step2": "➕ <b>Langkah 2/3 — Username</b>\nLabel: <b>{label}</b>\n\nBalas dengan <b>Username Inspekta</b> (mis. <code>JBM_233</code>) atau /cancel:",
        "wiz_bad_user": "❌ Username tidak valid. Balas dengan username Inspekta atau /cancel:",
        "wiz_step3": "➕ <b>Langkah 3/3 — Password</b>\nAkun: <b>{label}</b> (<code>{user}</code>)\n\nBalas dengan <b>Password Inspekta</b> (akan langsung dihapus):",
        "lic_title": "🪪 <b>Lisensi K3 ({cnt})</b>",
        "lic_none": "<i>Belum ada lisensi tercatat. Ketuk Tambah Lisensi di bawah.</i>",
        "lic_add_btn": "➕ Tambah Lisensi",
        "lic_pick_title": "🪪 <b>Tambah Lisensi — Pilih Nama</b>\nPilih pengguna terdaftar atau pilih Lainnya:",
        "lic_pick_other": "➕ Lainnya / Eksternal",
        "lic_step1": "🪪 <b>Langkah 1/3 — Nama</b>\nBalas dengan <b>Nama Personel</b> (mis. <code>Budi</code>) atau /cancel:",
        "lic_bad_name": "❌ Nama tidak valid. Balas dengan nama atau /cancel:",
        "lic_step2": "🪪 <b>Langkah 2/3 — Jenis Lisensi</b>\nNama: <b>{label}</b>\n\nBalas dengan <b>Jenis Lisensi</b> (mis. <code>Pengawas K3</code>, <code>AK3U</code>) atau /cancel:",
        "lic_bad_type": "❌ Jenis lisensi tidak valid. Balas dengan nama lisensi atau /cancel:",
        "lic_step3": "🪪 <b>Langkah 3/3 — Tanggal Berakhir</b>\n{label} — <b>{lic}</b>\n\nBalas dengan tanggal berakhir format <code>YYYY-MM-DD</code> (mis. <code>2027-06-30</code>) atau /cancel:",
        "lic_bad_date": "❌ Tanggal tidak valid. Gunakan format <code>YYYY-MM-DD</code> (mis. <code>2027-06-30</code>) atau /cancel:",
        "lic_saved": "✅ Lisensi <b>{lic}</b> untuk <b>{label}</b> tersimpan (berakhir <code>{exp}</code>).",
        "lic_edit_prompt": "✏️ <b>Ubah Tanggal Berakhir</b>\n{label} — <b>{lic}</b>\nSaat ini: <code>{exp}</code>\n\nBalas dengan tanggal baru (<code>YYYY-MM-DD</code>) atau /cancel:",
        "lic_updated": "✅ Masa berlaku <b>{label}</b> — <b>{lic}</b> diperbarui ke <code>{exp}</code> (pengingat direset).",
        "lic_del_confirm": "⚠️ Hapus lisensi <b>{lic}</b> milik <b>{label}</b>?",
        "lic_del_yes": "✅ Ya, Hapus",
        "lic_removed": "🗑️ Lisensi <b>{lic}</b> milik <b>{label}</b> dihapus.",
        "lic_expired": "Kedaluwarsa {days} hari lalu",
        "lic_days_left": "{days} hari lagi",
        "lic_not_found": "⚠️ Lisensi tidak ditemukan.",
    },
}

MENU_COMMANDS = {
    "/start", "/help", "/status", "/approved", "/users", "/license", "/licenses", "/settings", "/lang",
    "/check", "/watch", "/pdf", "/find", "/cancel", "/chatid",
    "🏠 Menu", "📋 Status", "✅ Approved", "✅ Disetujui",
    "🔄 Check Now", "🔄 Cek Sekarang", "⚙️ Settings", "⚙️ Pengaturan",
    "👥 Users", "👥 Pengguna",
}

TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
ALLOWED_CHATS = {
    c.strip() for c in os.environ.get("TELEGRAM_CHAT_ID", "").split(",") if c.strip()
}
CONFIG_LOCK = threading.Lock()
JOB_QUEUE: queue.Queue = queue.Queue()
QUEUE_LOCK = threading.Lock()
ACTIVE_JOB: tuple[str, str] | None = None
QUEUED_JOBS: list[tuple[str, str]] = []
WORKER_STARTED = False


def get_lang() -> str:
    lang = str(load_json("config.json", {}).get("lang") or "en").lower()
    return lang if lang in TEXTS else "en"


def set_lang(lang: str) -> str:
    clean = lang if lang in TEXTS else "en"
    with CONFIG_LOCK:
        cfg = load_json("config.json", {})
        cfg["lang"] = clean
        save_json("config.json", cfg)
    return clean


def t(key: str, **kwargs) -> str:
    table = TEXTS[get_lang()]
    s = table.get(key) or TEXTS["en"][key]
    return s.format(**kwargs) if kwargs else s


def main_keyboard() -> dict:
    return {
        "keyboard": [
            [{"text": t("btn_status")}, {"text": t("btn_approved")}],
            [{"text": t("btn_check")}, {"text": t("btn_settings")}],
        ],
        "resize_keyboard": True,
        "is_persistent": True,
    }


def wizard_key(chat_id: str, user_id: str) -> str:
    return f"{chat_id}:{user_id}" 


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
    approved_markup = {"inline_keyboard": [[{"text": t("approved_btn", cnt=approved_cnt), "callback_data": cb_data}]]}

    title = (
        t("active_user_title", label=esc(filter_label), cnt=len(active))
        if filter_label
        else t("active_all_title", cnt=len(active))
    )

    if not active:
        msg = (
            f"{title}\n\n{t('no_active_user', label=esc(filter_label))}"
            if filter_label
            else f"{title}\n\n{t('no_active_all')}"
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
        send_msg(chat_id, chunk, approved_markup if i == len(chunks) - 1 else main_keyboard(), thread_id)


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
        t("approved_user_title", label=esc(filter_label), cnt=len(approved))
        if filter_label
        else t("approved_all_title", cnt=len(approved))
    )
    if not approved:
        markup = (
            {"inline_keyboard": [[{"text": t("approved_all_btn", cnt=len(all_approved)), "callback_data": "approved:all"}]]}
            if (filter_label and all_approved)
            else main_keyboard()
        )
        send_msg(chat_id, f"{title}\n\n{t('no_approved')}", markup, thread_id)
        return

    max_items = 15
    shown = approved[:max_items]
    lines = [title, t("approved_hint")]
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
        lines.append(t("approved_more", max_items=max_items, total=len(approved)))
    if filter_label and len(all_approved) > len(approved):
        kb.append([{"text": t("approved_all_btn", cnt=len(all_approved)), "callback_data": "approved:all"}])

    send_msg(chat_id, "\n".join(lines), {"inline_keyboard": kb}, thread_id)


def search_permits(chat_id: str, keyword: str, thread_id=None) -> None:
    q = keyword.strip().lower()
    if not q:
        send_msg(chat_id, t("find_empty"), main_keyboard(), thread_id)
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
        send_msg(chat_id, t("find_none", q=esc(keyword)), main_keyboard(), thread_id)
        return
    matches.sort(key=lambda p: str(p.get("tgl_mulai") or p.get("last_checked") or ""), reverse=True)
    lines = [t("find_title", q=esc(keyword), cnt=len(matches))]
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
    send_msg(chat_id, "\n".join(lines), {"inline_keyboard": kb} if kb else main_keyboard(), thread_id)


def show_settings_menu(chat_id: str, edit_msg_id: int | None = None, thread_id=None) -> None:
    text = f"{t('settings_title')}\n{t('settings_desc')}"
    markup = {
        "inline_keyboard": [
            [{"text": t("btn_users"), "callback_data": "users:menu"}],
            [{"text": t("btn_licenses"), "callback_data": "lic:menu"}],
            [{"text": t("btn_lang"), "callback_data": "lang:toggle"}],
            [{"text": t("btn_help"), "callback_data": "settings:help"}],
        ]
    }
    if edit_msg_id:
        edit_msg(chat_id, edit_msg_id, text, markup)
    else:
        send_msg(chat_id, text, markup, thread_id)


def _parse_iso_date(s: str) -> datetime | None:
    try:
        return datetime.strptime(s.strip(), "%Y-%m-%d").replace(tzinfo=WIB)
    except ValueError:
        return None


def show_licenses_menu(chat_id: str, edit_msg_id: int | None = None, thread_id=None) -> None:
    cfg = load_json("config.json", {})
    lics = sorted(cfg.get("licenses") or [], key=lambda x: str(x.get("expires") or "9999-99-99"))
    today = datetime.now(WIB).date()
    lines = [t("lic_title", cnt=len(lics)), ""]
    kb = []
    if not lics:
        lines.append(t("lic_none"))
    for lic in lics:
        lid = lic.get("id") or ""
        lbl = lic.get("label") or "-"
        lname = lic.get("license_name") or "-"
        exp = lic.get("expires") or "-"
        dt = _parse_iso_date(exp)
        if dt:
            days = (dt.date() - today).days
            if days <= 0:
                badge, status_txt = "🔴", t("lic_expired", days=abs(days))
            elif days <= 90:
                badge, status_txt = "🟠", t("lic_days_left", days=days)
            elif days <= 180:
                badge, status_txt = "🟡", t("lic_days_left", days=days)
            else:
                badge, status_txt = "🟢", t("lic_days_left", days=days)
        else:
            badge, status_txt = "⚪", exp
        lines.append(f"{badge} <b>{esc(lbl)}</b> — {esc(lname)}\n    <code>{esc(exp)}</code> ({status_txt})")
        kb.append([
            {"text": f"✏️ {lbl} · {lname}"[:38], "callback_data": f"lic:edit:{lid}"},
            {"text": "🗑️", "callback_data": f"lic:del_confirm:{lid}"},
        ])
    kb.append([{"text": t("lic_add_btn"), "callback_data": "lic:add"}])
    kb.append([{"text": t("btn_back_settings"), "callback_data": "settings:menu"}])
    text = "\n".join(lines)
    markup = {"inline_keyboard": kb}
    if edit_msg_id:
        edit_msg(chat_id, edit_msg_id, text, markup)
    else:
        send_msg(chat_id, text, markup, thread_id)


def show_license_user_picker(chat_id: str, edit_msg_id: int) -> None:
    users = get_known_users(load_json("config.json", {}), load_json("state.json", {}))
    rows = [
        [{"text": f"👤 {u['label']}", "callback_data": f"lic:pick:{urllib.parse.quote(u['label'], safe='')}"}]
        for u in users
    ]
    rows.append([{"text": t("lic_pick_other"), "callback_data": "lic:pick_other"}])
    rows.append([{"text": t("btn_back"), "callback_data": "lic:menu"}])
    edit_msg(chat_id, edit_msg_id, t("lic_pick_title"), {"inline_keyboard": rows})


def show_users_menu(chat_id: str, edit_msg_id: int | None = None, thread_id=None) -> None:
    cfg = load_json("config.json", {})
    state = load_json("state.json", {})
    users = get_known_users(cfg, state)
    active = [p for p in state.values() if not p.get("archived")]

    lines = [
        t("users_title", cnt=len(users)),
        t("users_desc"),
    ]
    kb = []
    for u in users:
        lbl = u["label"]
        cnt = sum(1 for p in active if matches_user(p, lbl))
        utag = f" (<code>{esc(u['user'])}</code>)" if u["user"] else ""
        lines.append(f"• <b>{esc(lbl)}</b>{utag} — {cnt} {t('users_active')}")
        enc = urllib.parse.quote(lbl, safe="")
        kb.append([
            {"text": f"📋 {lbl} ({cnt})", "callback_data": f"user:status:{enc}"},
            {"text": t("users_check", label=lbl), "callback_data": f"user:check:{enc}"},
        ])
    if not users:
        lines.append(t("users_none"))
    kb.append([{"text": t("users_all_status", cnt=len(active)), "callback_data": "status:all"}])
    kb.append([
        {"text": t("btn_add_user"), "callback_data": "user:add"},
        {"text": t("btn_remove_user"), "callback_data": "user:remove_menu"},
    ])
    kb.append([{"text": t("btn_back_settings"), "callback_data": "settings:menu"}])
    text = "\n".join(lines)
    markup = {"inline_keyboard": kb}
    if edit_msg_id:
        edit_msg(chat_id, edit_msg_id, text, markup)
    else:
        send_msg(chat_id, text, markup, thread_id)


def show_remove_user_menu(chat_id: str, edit_msg_id: int) -> None:
    users = get_known_users(load_json("config.json", {}), load_json("state.json", {}))
    if not users:
        edit_msg(chat_id, edit_msg_id, t("users_remove_empty"), {"inline_keyboard": [[{"text": t("btn_back_users"), "callback_data": "users:menu"}]]})
        return
    rows = [
        [{"text": t("users_remove_btn", label=u["label"]) + (f" ({u['user']})" if u["user"] else ""), "callback_data": f"user:del_confirm:{urllib.parse.quote(u['label'], safe='')}"}]
        for u in users
    ]
    rows.append([{"text": t("btn_back"), "callback_data": "users:menu"}])
    edit_msg(chat_id, edit_msg_id, t("users_remove_title"), {"inline_keyboard": rows})


# -------------------- Account Wizard (local config.json) --------------------

def clear_wizard(chat_id: str, user_id: str) -> None:
    wk = wizard_key(chat_id, user_id)
    with CONFIG_LOCK:
        cfg = load_json("config.json", {})
        changed = bool(cfg.pop("pending_wizard", None))
        wizards = cfg.get("pending_wizards") or {}
        if wk in wizards:
            wizards.pop(wk, None)
            cfg["pending_wizards"] = wizards
            changed = True
        if changed:
            save_json("config.json", cfg)


def set_wizard(chat_id: str, user_id: str, data: dict) -> None:
    now_ms = int(time.time() * 1000)
    wk = wizard_key(chat_id, user_id)
    with CONFIG_LOCK:
        cfg = load_json("config.json", {})
        cfg.pop("pending_wizard", None)
        wizards = {k: v for k, v in (cfg.get("pending_wizards") or {}).items() if v.get("expires", 0) > now_ms}
        wizards[wk] = data
        cfg["pending_wizards"] = wizards
        save_json("config.json", cfg)


def save_new_account(chat_id: str, user_id: str, new_acc: dict, thread_id=None) -> None:
    wk = wizard_key(chat_id, user_id)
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
        wizards = cfg.get("pending_wizards") or {}
        wizards.pop(wk, None)
        cfg["pending_wizards"] = wizards
        save_json("config.json", cfg)

    send_msg(
        chat_id,
        t("users_saved", label=esc(new_acc["label"]), user=esc(new_acc["user"])),
        main_keyboard(),
        thread_id,
    )


def remove_account(chat_id: str, user_id: str, label: str, thread_id=None) -> None:
    wk = wizard_key(chat_id, user_id)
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
        wizards = cfg.get("pending_wizards") or {}
        wizards.pop(wk, None)
        cfg["pending_wizards"] = wizards
        save_json("config.json", cfg)

    send_msg(chat_id, t("users_removed", label=esc(label)), main_keyboard(), thread_id)


# -------------------- Dispatch & Instant Cached PDF --------------------

def _queue_worker() -> None:
    global ACTIVE_JOB
    while True:
        chat_id, cmd, target, thread_id = JOB_QUEUE.get()
        key = (cmd, target)
        with QUEUE_LOCK:
            if key in QUEUED_JOBS:
                QUEUED_JOBS.remove(key)
            ACTIVE_JOB = key
        lock_fd = None
        try:
            lock_fd = open(LOCK_FILE, "w")
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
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
                send_msg(chat_id, t("job_failed", cmd=esc(cmd), code=res.returncode), main_keyboard(), thread_id)
        except subprocess.TimeoutExpired:
            send_msg(chat_id, t("job_timeout", cmd=esc(cmd)), main_keyboard(), thread_id)
        except Exception as e:
            send_msg(chat_id, t("job_error", cmd=esc(cmd), err=esc(e)), main_keyboard(), thread_id)
        finally:
            with QUEUE_LOCK:
                ACTIVE_JOB = None
            if lock_fd is not None:
                try:
                    fcntl.flock(lock_fd, fcntl.LOCK_UN)
                    lock_fd.close()
                except Exception:
                    pass
            JOB_QUEUE.task_done()


def _ensure_worker() -> None:
    global WORKER_STARTED
    with QUEUE_LOCK:
        if not WORKER_STARTED:
            threading.Thread(target=_queue_worker, daemon=True).start()
            WORKER_STARTED = True


def run_monitor_async(chat_id: str, cmd: str, target: str, confirm_msg: str, thread_id=None) -> None:
    _ensure_worker()
    key = (cmd, target)
    with QUEUE_LOCK:
        if ACTIVE_JOB == key:
            send_msg(chat_id, t("job_dup_running"), main_keyboard(), thread_id)
            return
        if key in QUEUED_JOBS:
            pos = QUEUED_JOBS.index(key) + 1
            send_msg(chat_id, t("job_dup_queued", pos=pos), main_keyboard(), thread_id)
            return
        busy = ACTIVE_JOB is not None or bool(QUEUED_JOBS)
        QUEUED_JOBS.append(key)
        pos = len(QUEUED_JOBS)
    JOB_QUEUE.put((chat_id, cmd, target, thread_id))
    send_msg(chat_id, t("job_queued", pos=pos) if busy else confirm_msg, main_keyboard(), thread_id)


def trigger_pdf(chat_id: str, raw_target: str, thread_id=None) -> None:
    clean = raw_target.strip()
    force_refresh = False
    if clean.lower().startswith("refresh "):
        force_refresh = True
        clean = clean[8:].strip()
    if not clean:
        send_msg(chat_id, t("pdf_missing"), main_keyboard(), thread_id)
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

    run_monitor_async(chat_id, "pdf", clean, t("pdf_start", target=esc(display_target)), thread_id)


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

    if text in {"/cancel", "❌ Cancel", "❌ Batal"}:
        clear_wizard(chat_id, sender_id)
        send_msg(chat_id, t("cancelled"), main_keyboard(), thread_id)
        return

    if reply_text.startswith("🔍 "):
        run_monitor_async(chat_id, "watch", raw_text, t("watch_start", target=esc(raw_text)), thread_id)
        return
    if reply_text.startswith("📄 "):
        trigger_pdf(chat_id, raw_text, thread_id)
        return
    if reply_text.startswith("🔎 "):
        search_permits(chat_id, raw_text, thread_id)
        return

    if text in {"/start", "/help", "🏠 Menu"}:
        clear_wizard(chat_id, sender_id)
        send_msg(chat_id, t("help_text"), main_keyboard(), thread_id)
        return
    if text in {"📋 Status", "/status"}:
        show_status(chat_id, None, thread_id)
        return
    if text in {"✅ Approved", "✅ Disetujui", "/approved"}:
        show_approved(chat_id, None, thread_id)
        return
    if text in {"⚙️ Settings", "⚙️ Pengaturan", "/settings"}:
        show_settings_menu(chat_id, None, thread_id)
        return
    if text in {"👥 Users", "👥 Pengguna", "/users"}:
        show_users_menu(chat_id, None, thread_id)
        return
    if text in {"/license", "/licenses"}:
        show_licenses_menu(chat_id, None, thread_id)
        return
    if text == "/lang":
        send_msg(chat_id, t("lang_usage"), main_keyboard(), thread_id)
        return
    if text.startswith("/lang "):
        arg = text[6:].strip().lower()
        if arg not in TEXTS:
            send_msg(chat_id, t("lang_usage"), main_keyboard(), thread_id)
            return
        set_lang(arg)
        send_msg(chat_id, t("lang_updated"), main_keyboard(), thread_id)
        return
    if text in {"🔄 Check Now", "🔄 Cek Sekarang", "/check"}:
        run_monitor_async(chat_id, "check", "", t("check_start"), thread_id)
        return
    if text == "/watch":
        send_msg(chat_id, t("watch_prompt"), {"force_reply": True, "selective": True}, thread_id)
        return
    if text.startswith("/watch "):
        target = text[7:].strip()
        run_monitor_async(chat_id, "watch", target, t("watch_start", target=esc(target)), thread_id)
        return
    if text == "/find":
        send_msg(chat_id, t("find_prompt"), {"force_reply": True, "selective": True}, thread_id)
        return
    if text.startswith("/find "):
        search_permits(chat_id, text[6:].strip(), thread_id)
        return
    if text == "/pdf":
        send_msg(chat_id, t("pdf_prompt"), {"force_reply": True, "selective": True}, thread_id)
        return
    if text.startswith("/pdf "):
        trigger_pdf(chat_id, text[5:].strip(), thread_id)
        return

    if text not in MENU_COMMANDS:
        cfg = load_json("config.json", {})
        wiz = (cfg.get("pending_wizards") or {}).get(wizard_key(chat_id, sender_id))
        if wiz and wiz.get("expires", 0) > time.time() * 1000:
            wtype = wiz.get("type", "account")
            step = wiz.get("step")
            if wtype == "lic_add":
                if step == 1:
                    label = re.sub(r"[^\w\s.-]", "", raw_text).strip()
                    if not label:
                        send_msg(chat_id, t("lic_bad_name"), {"force_reply": True, "selective": True}, thread_id)
                        return
                    set_wizard(chat_id, sender_id, {"type": "lic_add", "step": 2, "label": label, "expires": int(time.time() * 1000) + 600_000})
                    send_msg(chat_id, t("lic_step2", label=esc(label)), {"force_reply": True, "selective": True}, thread_id)
                    return
                if step == 2:
                    lname = raw_text.strip()
                    if not lname:
                        send_msg(chat_id, t("lic_bad_type"), {"force_reply": True, "selective": True}, thread_id)
                        return
                    set_wizard(chat_id, sender_id, {"type": "lic_add", "step": 3, "label": wiz["label"], "license_name": lname, "expires": int(time.time() * 1000) + 600_000})
                    send_msg(chat_id, t("lic_step3", label=esc(wiz["label"]), lic=esc(lname)), {"force_reply": True, "selective": True}, thread_id)
                    return
                if step == 3:
                    if not _parse_iso_date(raw_text):
                        send_msg(chat_id, t("lic_bad_date"), {"force_reply": True, "selective": True}, thread_id)
                        return
                    exp = raw_text.strip()
                    with CONFIG_LOCK:
                        cfg = load_json("config.json", {})
                        lics = cfg.get("licenses") or []
                        lics.append({"id": secrets.token_hex(3), "label": wiz["label"], "license_name": wiz["license_name"], "expires": exp, "notified": []})
                        cfg["licenses"] = lics
                        wizards = cfg.get("pending_wizards") or {}
                        wizards.pop(wizard_key(chat_id, sender_id), None)
                        cfg["pending_wizards"] = wizards
                        save_json("config.json", cfg)
                    send_msg(chat_id, t("lic_saved", lic=esc(wiz["license_name"]), label=esc(wiz["label"]), exp=esc(exp)), main_keyboard(), thread_id)
                    show_licenses_menu(chat_id, None, thread_id)
                    return
            if wtype == "lic_edit":
                if not _parse_iso_date(raw_text):
                    send_msg(chat_id, t("lic_bad_date"), {"force_reply": True, "selective": True}, thread_id)
                    return
                exp = raw_text.strip()
                target_lic = None
                with CONFIG_LOCK:
                    cfg = load_json("config.json", {})
                    for lic in (cfg.get("licenses") or []):
                        if lic.get("id") == wiz.get("lic_id"):
                            lic["expires"] = exp
                            lic["notified"] = []
                            target_lic = dict(lic)
                            break
                    wizards = cfg.get("pending_wizards") or {}
                    wizards.pop(wizard_key(chat_id, sender_id), None)
                    cfg["pending_wizards"] = wizards
                    save_json("config.json", cfg)
                if target_lic:
                    send_msg(chat_id, t("lic_updated", label=esc(target_lic["label"]), lic=esc(target_lic["license_name"]), exp=esc(exp)), main_keyboard(), thread_id)
                else:
                    send_msg(chat_id, t("lic_not_found"), main_keyboard(), thread_id)
                show_licenses_menu(chat_id, None, thread_id)
                return
            if step == 1:
                label = re.sub(r"[^\w\s.-]", "", raw_text).strip()
                if not label:
                    send_msg(chat_id, t("wiz_bad_label"), {"force_reply": True, "selective": True}, thread_id)
                    return
                set_wizard(chat_id, sender_id, {"step": 2, "userId": sender_id, "label": label, "expires": int(time.time() * 1000) + 600_000})
                send_msg(chat_id, t("wiz_step2", label=esc(label)), {"force_reply": True, "selective": True}, thread_id)
                return
            if step == 2:
                username = raw_text.strip()
                if not username:
                    send_msg(chat_id, t("wiz_bad_user"), {"force_reply": True, "selective": True}, thread_id)
                    return
                set_wizard(chat_id, sender_id, {"step": 3, "userId": sender_id, "label": wiz["label"], "user": username, "expires": int(time.time() * 1000) + 600_000})
                send_msg(chat_id, t("wiz_step3", label=esc(wiz["label"]), user=esc(username)), {"force_reply": True, "selective": True}, thread_id)
                return
            if step == 3:
                delete_msg(chat_id, int(msg["message_id"]))
                save_new_account(chat_id, sender_id, {"label": wiz["label"], "user": wiz["user"], "pass": raw_text}, thread_id)
                return

    if is_private:
        send_msg(chat_id, t("use_menu"), main_keyboard(), thread_id)


def handle_callback(cb: dict) -> None:
    msg = cb.get("message") or {}
    chat_id = str((msg.get("chat") or {}).get("id", ""))
    message_id = int(msg.get("message_id") or 0)
    thread_id = msg.get("message_thread_id")
    sender_id = str((cb.get("from") or {}).get("id") or "")
    data = str(cb.get("data") or "")

    if not is_authorized(chat_id):
        answer_cb(cb["id"], t("unauthorized"))
        return
    answer_cb(cb["id"], t("loading"))

    if data == "settings:menu":
        clear_wizard(chat_id, sender_id)
        show_settings_menu(chat_id, message_id, thread_id)
    elif data == "settings:help":
        send_msg(chat_id, t("help_text"), main_keyboard(), thread_id)
    elif data == "lang:toggle":
        new_lang = set_lang("id" if get_lang() == "en" else "en")
        show_settings_menu(chat_id, message_id, thread_id)
        send_msg(chat_id, t("lang_updated"), main_keyboard(), thread_id)
    elif data == "lic:menu":
        clear_wizard(chat_id, sender_id)
        show_licenses_menu(chat_id, message_id, thread_id)
    elif data == "lic:add":
        show_license_user_picker(chat_id, message_id)
    elif data == "lic:pick_other":
        set_wizard(chat_id, sender_id, {"type": "lic_add", "step": 1, "expires": int(time.time() * 1000) + 600_000})
        send_msg(chat_id, t("lic_step1"), {"force_reply": True, "selective": True}, thread_id)
    elif data.startswith("lic:pick:"):
        lbl = urllib.parse.unquote(data[len("lic:pick:"):])
        set_wizard(chat_id, sender_id, {"type": "lic_add", "step": 2, "label": lbl, "expires": int(time.time() * 1000) + 600_000})
        send_msg(chat_id, t("lic_step2", label=esc(lbl)), {"force_reply": True, "selective": True}, thread_id)
    elif data.startswith("lic:edit:"):
        lid = data[len("lic:edit:"):]
        lic = next((x for x in (load_json("config.json", {}).get("licenses") or []) if x.get("id") == lid), None)
        if not lic:
            send_msg(chat_id, t("lic_not_found"), main_keyboard(), thread_id)
            return
        set_wizard(chat_id, sender_id, {"type": "lic_edit", "step": 1, "lic_id": lid, "expires": int(time.time() * 1000) + 600_000})
        send_msg(chat_id, t("lic_edit_prompt", label=esc(lic["label"]), lic=esc(lic["license_name"]), exp=esc(lic["expires"])), {"force_reply": True, "selective": True}, thread_id)
    elif data.startswith("lic:del_confirm:"):
        lid = data[len("lic:del_confirm:"):]
        lic = next((x for x in (load_json("config.json", {}).get("licenses") or []) if x.get("id") == lid), None)
        if not lic:
            show_licenses_menu(chat_id, message_id, thread_id)
            return
        edit_msg(
            chat_id, message_id,
            t("lic_del_confirm", lic=esc(lic["license_name"]), label=esc(lic["label"])),
            {"inline_keyboard": [[{"text": t("lic_del_yes"), "callback_data": f"lic:del_exec:{lid}"}, {"text": t("btn_cancel"), "callback_data": "lic:menu"}]]},
        )
    elif data.startswith("lic:del_exec:"):
        lid = data[len("lic:del_exec:"):]
        removed = None
        with CONFIG_LOCK:
            cfg = load_json("config.json", {})
            kept = []
            for lic in (cfg.get("licenses") or []):
                if lic.get("id") == lid:
                    removed = lic
                else:
                    kept.append(lic)
            cfg["licenses"] = kept
            save_json("config.json", cfg)
        if removed:
            send_msg(chat_id, t("lic_removed", lic=esc(removed["license_name"]), label=esc(removed["label"])), main_keyboard(), thread_id)
        show_licenses_menu(chat_id, message_id, thread_id)
    elif data == "users:menu":
        clear_wizard(chat_id, sender_id)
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
        run_monitor_async(chat_id, "check_user", lbl, t("check_user_start", label=esc(lbl)), thread_id)
    elif data == "user:add":
        set_wizard(chat_id, sender_id, {"step": 1, "userId": sender_id, "expires": int(time.time() * 1000) + 600_000})
        send_msg(chat_id, t("wiz_step1"), {"force_reply": True, "selective": True}, thread_id)
    elif data == "user:remove_menu":
        show_remove_user_menu(chat_id, message_id)
    elif data.startswith("user:del_confirm:"):
        lbl = urllib.parse.unquote(data[len("user:del_confirm:"):])
        edit_msg(
            chat_id, message_id,
            t("users_del_confirm", label=esc(lbl)),
            {"inline_keyboard": [[{"text": t("users_del_yes", label=lbl), "callback_data": f"user:del_exec:{urllib.parse.quote(lbl, safe='')}"}, {"text": t("btn_cancel"), "callback_data": "users:menu"}]]},
        )
    elif data.startswith("user:del_exec:"):
        lbl = urllib.parse.unquote(data[len("user:del_exec:"):])
        remove_account(chat_id, sender_id, lbl, thread_id)
        show_users_menu(chat_id, message_id, thread_id)


def self_test() -> None:
    enc = encrypt_secret('[{"label":"A","user":"u","pass":"p"}]', "secret123")
    assert decrypt_secret(enc, "secret123") == '[{"label":"A","user":"u","pass":"p"}]'
    assert normalize_cmd("/watch@MonitorWPBot 123") == "/watch 123"
    assert make_progress_bar(6, 7) == "▰▰▰▰▰▰▱"
    assert is_pengawas_k3({"role": "Pengawas K3"}) and not is_pengawas_k3({"role": "Supervisor K3L"})
    assert [x["role"] for x in order_k3_last([{"role": "Pengawas K3"}, {"role": "Direksi"}])] == ["Direksi", "Pengawas K3"]
    assert set(TEXTS["en"].keys()) == set(TEXTS["id"].keys())
    assert wizard_key("-100", "42") != wizard_key("-100", "99")
    assert all(b["text"] in MENU_COMMANDS for row in main_keyboard()["keyboard"] for b in row)
    assert _parse_iso_date("2027-06-30") is not None and _parse_iso_date("30-06-2027") is None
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
