import asyncio
import json
import os
import socket
import ssl
import time
import urllib.error
import urllib.request

TARGET_HOST = "hsse.pln.co.id"
TARGET_URL = f"https://{TARGET_HOST}"
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def send_telegram_report(text: str) -> None:
    token = os.environ.get("TELEGRAM_TOKEN", "").strip()
    chat_raw = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_raw:
        return
    chat_id = chat_raw.split(",")[0].strip()
    payload = json.dumps({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }).encode("utf-8")
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10):
            pass
    except Exception as e:
        print(f"[Telegram] Failed to send summary: {e}")


def check_runner_egress() -> str:
    t0 = time.perf_counter()
    try:
        req = urllib.request.Request("https://ipinfo.io/json", headers={"User-Agent": "curl/8.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        ms = int((time.perf_counter() - t0) * 1000)
        summary = f"{data.get('ip')} ({data.get('org')} | {data.get('city')}, {data.get('country')})"
        print(f"[1/6] Runner Egress ({ms} ms): {summary}")
        return summary
    except Exception as e:
        print(f"[1/6] Runner Egress FAILED: {type(e).__name__}: {e}")
        return "unknown"


def check_dns() -> str | None:
    t0 = time.perf_counter()
    try:
        infos = socket.getaddrinfo(TARGET_HOST, 443, proto=socket.IPPROTO_TCP)
        ips = sorted({info[4][0] for info in infos})
        ms = int((time.perf_counter() - t0) * 1000)
        print(f"[2/6] DNS Lookup ({ms} ms): {TARGET_HOST} -> {', '.join(ips)}")
        return ips[0] if ips else None
    except Exception as e:
        ms = int((time.perf_counter() - t0) * 1000)
        print(f"[2/6] DNS Lookup FAILED ({ms} ms): {type(e).__name__}: {e}")
        return None


def check_tcp(ip: str) -> bool:
    t0 = time.perf_counter()
    try:
        with socket.create_connection((ip, 443), timeout=10):
            ms = int((time.perf_counter() - t0) * 1000)
            print(f"[3/6] TCP Connect {ip}:443 ({ms} ms): OK")
            return True
    except Exception as e:
        ms = int((time.perf_counter() - t0) * 1000)
        print(f"[3/6] TCP Connect {ip}:443 FAILED ({ms} ms): {type(e).__name__}: {e}")
        return False


def check_tls() -> bool:
    t0 = time.perf_counter()
    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((TARGET_HOST, 443), timeout=10) as raw:
            with ctx.wrap_socket(raw, server_hostname=TARGET_HOST) as tls:
                ms = int((time.perf_counter() - t0) * 1000)
                print(
                    f"[4/6] TLS Handshake ({ms} ms): OK "
                    f"({tls.version()}, cipher={tls.cipher()[0]})"
                )
                return True
    except Exception as e:
        ms = int((time.perf_counter() - t0) * 1000)
        print(f"[4/6] TLS Handshake FAILED ({ms} ms): {type(e).__name__}: {e}")
        return False


def check_http() -> str:
    t0 = time.perf_counter()
    req = urllib.request.Request(TARGET_URL, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read(512).decode("utf-8", errors="replace")
            ms = int((time.perf_counter() - t0) * 1000)
            server = resp.headers.get("Server", "-")
            print(f"[5/6] HTTP GET {resp.geturl()} ({ms} ms): HTTP {resp.status} (Server: {server})")
            print(f"      Body preview: {body[:160].replace(chr(10), ' ')!r}")
            return f"HTTP {resp.status} ({ms} ms)"
    except urllib.error.HTTPError as e:
        ms = int((time.perf_counter() - t0) * 1000)
        body = e.read(300).decode("utf-8", errors="replace")
        print(f"[5/6] HTTP GET ERROR ({ms} ms): HTTP {e.code} {e.reason}")
        print(f"      Body preview: {body[:160].replace(chr(10), ' ')!r}")
        return f"HTTP {e.code} ({ms} ms)"
    except Exception as e:
        ms = int((time.perf_counter() - t0) * 1000)
        print(f"[5/6] HTTP GET FAILED ({ms} ms): {type(e).__name__}: {e}")
        return f"FAIL: {type(e).__name__}"


async def check_playwright() -> str:
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("[6/6] Playwright skipped (not installed in this environment).")
        return "Skipped"

    t0 = time.perf_counter()
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(user_agent=UA, ignore_https_errors=True)
        page = await context.new_page()

        failed_reqs = []
        page.on("requestfailed", lambda req: failed_reqs.append(f"{req.url} ({req.failure})"))

        try:
            await page.goto(TARGET_URL, wait_until="domcontentloaded", timeout=20000)
            dom_ms = int((time.perf_counter() - t0) * 1000)
            title = await page.title()
            inputs = await page.locator("input").count()
            print(
                f"[6/6] Playwright domcontentloaded ({dom_ms} ms): OK | "
                f"URL={page.url} | Title={title!r} | inputs={inputs}"
            )
        except Exception as e:
            dom_ms = int((time.perf_counter() - t0) * 1000)
            print(f"[6/6] Playwright domcontentloaded FAILED ({dom_ms} ms): {type(e).__name__}: {e}")
            await browser.close()
            return f"DOM FAIL ({dom_ms} ms)"

        try:
            t_idle = time.perf_counter()
            await page.wait_for_load_state("networkidle", timeout=15000)
            idle_ms = int((time.perf_counter() - t_idle) * 1000)
            print(f"      Playwright networkidle (+{idle_ms} ms): OK")
            res = f"OK (DOM {dom_ms}ms, idle +{idle_ms}ms, inputs={inputs})"
        except Exception as e:
            print(f"      Playwright networkidle TIMED OUT after 15000 ms: {type(e).__name__}")
            res = f"DOM OK ({dom_ms}ms), networkidle TIMEOUT"

        if failed_reqs:
            print(f"      Failed sub-requests ({len(failed_reqs)}): {failed_reqs[:3]}")
        await browser.close()
        return res


async def main() -> None:
    print(f"=== Connection Diagnosis for {TARGET_URL} ===")
    egress = check_runner_egress()
    ip = check_dns()
    if not ip:
        send_telegram_report(f"🩺 <b>Inspekta Diagnosis</b>\n❌ DNS failed for <code>{TARGET_HOST}</code>")
        return

    tcp_ok = check_tcp(ip)
    if not tcp_ok:
        send_telegram_report(
            f"🩺 <b>Inspekta Diagnosis</b>\n"
            f"🌐 Runner: <code>{egress}</code>\n"
            f"❌ <b>TCP :443 Blocked/Dropped</b> to <code>{ip}</code> (Firewall/Geo-block)"
        )
        return

    tls_ok = check_tls()
    http_res = check_http() if tls_ok else "Skipped"
    pw_res = await check_playwright() if tls_ok else "Skipped"

    send_telegram_report(
        f"🩺 <b>Inspekta Connection Diagnosis</b>\n"
        f"🌐 <b>Runner:</b> <code>{egress}</code>\n"
        f"🔌 <b>TCP/TLS:</b> {'✅ OK' if tls_ok else '❌ TLS Failed'}\n"
        f"🌍 <b>HTTP:</b> <code>{http_res}</code>\n"
        f"🧭 <b>Playwright:</b> <code>{pw_res}</code>"
    )


if __name__ == "__main__":
    asyncio.run(main())
