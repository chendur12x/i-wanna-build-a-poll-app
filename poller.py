#!/usr/bin/env python3
"""
ARRAKIS RADAR - Dune 3 IMAX Ticket Tracker & Poller (Python 3 Mission-Critical Edition)
Zero external dependencies - Uses Python standard library only!

Mission-Critical Surveillance Rules:
1. Basera Mall Alone: Monitored unconditionally for all shows/dates.
2. Other Theatres: 16th shows alone (newly added shows only).
3. Persistent Deduplication across executions.
"""

import os
import sys
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(line_buffering=True)
import json
import re
import time
import urllib.request
import urllib.error
from datetime import datetime
from botasaurus.request import request, Request
from botasaurus.browser import browser, Driver

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache")
STATE_FILE = os.path.join(CACHE_DIR, "seen_shows.json")
STEP_SUMMARY_FILE = os.getenv("GITHUB_STEP_SUMMARY", "")

CONFIG = {
    "MOVIE_KEYWORD": os.getenv("MOVIE_KEYWORD", "dune").strip().lower(),
    "CITY": os.getenv("CITY", "chennai").strip().lower(),
    "FORMAT_REQUIRED": os.getenv("FORMAT_REQUIRED", "IMAX").strip().upper(),
    "PRIMARY_CINEMA": os.getenv("PRIMARY_CINEMA", "basera").strip().lower(),
    "SECONDARY_CINEMA_DATE": os.getenv("SECONDARY_CINEMA_DATE", "16").strip(),
    "POLL_INTERVAL_SECONDS": int(os.getenv("POLL_INTERVAL_SECONDS", "60")),
    "TIMEOUT": 12,
    "MAX_RETRIES": 3,

    "TELEGRAM_BOT_TOKEN": os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
    "TELEGRAM_CHAT_ID": os.getenv("TELEGRAM_CHAT_ID", "").strip(),
    "DISCORD_WEBHOOK_URL": os.getenv("DISCORD_WEBHOOK_URL", "").strip(),
    "NTFY_TOPIC": os.getenv("NTFY_TOPIC", "chendur12-dune-radar").strip(),
    "SEND_HEARTBEAT": os.getenv("SEND_HEARTBEAT", "true").lower() != "false",
    "BMS_COOKIE": os.getenv("BMS_COOKIE", "").strip(),
    "PROXY_URL": os.getenv("PROXY_URL", "").strip(),
    "CLOAKBROWSER_LICENSE_KEY": os.getenv("CLOAKBROWSER_LICENSE_KEY", "").strip(),
    
    # Phone Call: Twilio Voice Call
    "TWILIO_ACCOUNT_SID": os.getenv("TWILIO_ACCOUNT_SID", "").strip(),
    "TWILIO_AUTH_TOKEN": os.getenv("TWILIO_AUTH_TOKEN", "").strip(),
    "TWILIO_FROM_NUMBER": os.getenv("TWILIO_FROM_NUMBER", "").strip(),
    "TO_PHONE_NUMBER": os.getenv("TO_PHONE_NUMBER", "").strip(),

    # Phone Call: CallMeBot Telegram Voice Call (Free)
    "CALLMEBOT_TELEGRAM_USER": os.getenv("CALLMEBOT_TELEGRAM_USER", "").strip()
}

config_json = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
if os.path.exists(config_json):
    try:
        with open(config_json, "r", encoding="utf-8") as f:
            CONFIG.update(json.load(f))
    except Exception as e:
        print(f"[Config] Error reading config.json: {e}")

def load_state():
    try:
        if os.path.exists(STATE_FILE):
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                keys = data.get("seenKeys", [])
                print(f"[State] Loaded {len(keys)} show keys from {STATE_FILE}")
                return set(keys)
    except Exception as e:
        print(f"[State] Warning reading state cache: {e}")
    return set()

def save_state(keys_set):
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump({
                "lastUpdated": datetime.now().isoformat(),
                "count": len(keys_set),
                "seenKeys": sorted(list(keys_set))
            }, f, indent=2)
        print(f"[State] Persisted {len(keys_set)} show keys to {STATE_FILE}")
    except Exception as e:
        print(f"[State] Error saving state: {e}")

NOTIFIED_KEYS = load_state()

def evaluate_show_eligibility(cinema_name, show_date, venue_details="", extra_context=None):
    if extra_context is None:
        extra_context = {}
    cinema_text = f"{cinema_name} {venue_details}".lower()
    date_str = str(show_date or "").strip().lower()

    # ONLY Rule: Desired Rows A-G (Elite Tier ₹508.34) at Palazzo or Luxe on the 16th (Checked every sweep)
    is_palazzo_or_luxe = any(k in cinema_text for k in ["palazzo", "luxe", "palz", "inlu"])
    is_16th = bool(re.search(r'(?:^|\D)16(?:th)?(?:\D|$)|-16\b|16-|\b16\b', date_str, re.I))
    is_rows_ag_open = bool(
        extra_context.get("is_rows_a_g_open") or
        re.search(r'(?:rows?[-_\s]*[a-g]\b|elite|₹?508(?:\.34)?)', f"{venue_details} {extra_context.get('raw_seats', '')}", re.I)
    )

    if is_palazzo_or_luxe and is_16th and is_rows_ag_open:
        return {
            "eligible": True,
            "ruleType": "ROWS_A_TO_G_RELEASE",
            "priority": "ULTRA_CRITICAL",
            "badge": f"💺 ROWS A–G RELEASED ({cinema_name})",
            "cinema": cinema_name,
            "date": show_date or "16th",
            "rows": extra_context.get("rows", "Desired Rows A–G (Elite Tier ₹508.34)")
        }

    return {
        "eligible": False,
        "ruleType": "FILTERED_OUT",
        "priority": "NONE",
        "badge": "IGNORED",
        "cinema": cinema_name,
        "date": show_date
    }

@request(output=None, create_error_logs=False)
def _botasaurus_get(req: Request, data):
    kwargs = {
        "headers": data.get("headers") or {},
        "timeout": data.get("timeout", CONFIG["TIMEOUT"]),
    }
    if data.get("proxy"):
        kwargs["proxies"] = {"http": data["proxy"], "https": data["proxy"]}
    resp = req.get(data["url"], **kwargs)
    return resp.status_code, resp.text


_IS_LINUX = sys.platform.startswith("linux")


@browser(
    enable_xvfb_virtual_display=_IS_LINUX,
    block_images=True,
    tiny_profile=True,
    profile="arrakis_radar",
    create_error_logs=False,
    output=None,
)
def _botasaurus_browser_get(driver: Driver, data):
    driver.google_get(data["url"], bypass_cloudflare=True)
    html = driver.page_html or ""
    status = 200 if len(html) > 10000 else 403
    return status, html


def fetch_url(url, headers=None, retries=0):
    default_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9"
    }
    if headers:
        default_headers.update(headers)
    try:
        status, text = _botasaurus_get({
            "url": url,
            "headers": default_headers,
            "timeout": CONFIG["TIMEOUT"],
            "proxy": CONFIG.get("PROXY_URL") or None,
        })
        if status == 403:
            print(f"[Botasaurus] HTTP 403 on @request for {url}, falling back to headless @browser...")
            status, text = _botasaurus_browser_get({"url": url})
        return status, text or ""
    except Exception as e:
        if retries < CONFIG["MAX_RETRIES"]:
            time.sleep((retries + 1) * 1.0)
            return fetch_url(url, headers=headers, retries=retries + 1)
        return 0, str(e)

def post_json(url, json_data, headers=None):
    req_headers = {"Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    payload = json.dumps(json_data).encode("utf-8") if isinstance(json_data, (dict, list)) else json_data.encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=CONFIG["TIMEOUT"]) as resp:
            return resp.status
    except Exception as e:
        print(f"[Alert] POST error to {url}: {e}")
        return 0

def send_telegram(ticket):
    token = CONFIG["TELEGRAM_BOT_TOKEN"]
    chat_id = CONFIG["TELEGRAM_CHAT_ID"]
    if not token or not chat_id:
        return
    is_last_rows = ticket.get("ruleType") == "LAST_5_ROWS_LATE_RELEASE"
    is_basera = ticket.get("ruleType") == "BASERA_MALL_EXCLUSIVE"
    
    if is_last_rows:
        header = f"🚨💺 *LAST 5 ROWS TICKETS OPENED: {ticket.get('cinema', '').upper()} (16TH SHOW)!* 🚨"
    elif is_basera:
        header = "🚨 *BASERA MALL EXCLUSIVE: DUNE 3 TICKETS!* 🚨"
    else:
        header = "🚨 *16TH SHOW ADDED: OTHER THEATRE TICKETS!* 🚨"

    text = (
        f"{header}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🎬 *Movie:* {ticket['title']}\n"
        f"🎯 *Filter Match:* {ticket.get('badge')}\n"
        f"🏛️ *Cinema:* {ticket.get('cinema')}\n"
        f"📅 *Show Date:* {ticket.get('showDate')}\n"
        + (f"💺 *Monitored Rows:* {ticket['rows']}\n" if ticket.get('rows') else "") +
        f"🎞️ *Format:* {ticket.get('format', 'IMAX Laser')}\n"
        f"📍 *Platform:* {ticket.get('platform')}\n"
        f"🎟️ *Status:* *{ticket.get('status')}*\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🔗 [CLICK TO BOOK IMMEDIATELY]({ticket['url']})\n"
        f"⚡ Arrakis Radar Watcher • {datetime.now().strftime('%H:%M:%S')}"
    )
    post_json(f"https://api.telegram.org/bot{token}/sendMessage", {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "Markdown",
        "disable_web_page_preview": False
    })
    print(f"[Alert/Telegram] Sent notification to chat {chat_id}")

def send_discord(ticket):
    webhook = CONFIG["DISCORD_WEBHOOK_URL"]
    if not webhook:
        return
    is_last_rows = ticket.get("ruleType") == "LAST_5_ROWS_LATE_RELEASE"
    is_basera = ticket.get("ruleType") == "BASERA_MALL_EXCLUSIVE"

    if is_last_rows:
        headline = f"🚨💺 @everyone **LAST 5 ROWS TICKETS JUST OPENED AT {ticket.get('cinema', '').upper()} (16TH SHOW)!** 🎟️"
        color = 0xff0055
    elif is_basera:
        headline = "🚨 @everyone **BASERA MALL TICKETS LIVE! BOOK NOW!** 🏛️"
        color = 0xe5a93c
    else:
        headline = "🚨 @everyone **NEW 16TH SHOW DETECTED AT OTHER THEATRE!** 📅"
        color = 0x06b6d4

    payload = {
        "content": headline,
        "embeds": [{
            "title": f"🔥 {ticket['title']} — {ticket.get('cinema')}",
            "url": ticket["url"],
            "description": f"⚡ **Filter Match:** `{ticket.get('badge')}`\nBooking live now on **{ticket['platform']}**!",
            "color": color,
            "fields": [
                {"name": "🏛️ Cinema", "value": ticket.get("cinema", "Basera Mall"), "inline": True},
                {"name": "📅 Show Date", "value": ticket.get("showDate", "Open"), "inline": True},
                {"name": "🎞️ Format", "value": ticket.get("format", "IMAX Laser"), "inline": True},
                {"name": "🎟️ Status", "value": f"🟢 **{ticket['status']}**", "inline": True}
            ],
            "footer": {"text": f"Arrakis Radar • {datetime.now().strftime('%H:%M:%S')}"}
        }]
    }
    post_json(webhook, payload)
    print(f"[Alert/Discord] Webhook notification dispatched!")

def send_ntfy(ticket):
    topic = CONFIG["NTFY_TOPIC"].replace("https://ntfy.sh/", "").strip()
    if not topic:
        return
    is_rows_ag = ticket.get("ruleType") in ["ROWS_A_TO_G_RELEASE", "LAST_5_ROWS_LATE_RELEASE"]
    is_basera = ticket.get("ruleType") == "BASERA_MALL_EXCLUSIVE"

    if is_rows_ag:
        raw_title = f"ROWS A-G OPENED: {ticket.get('cinema', 'PALAZZO/LUXE')} (16TH)!"
        tags = "seat,rotating_light,fire,star"
    elif is_basera:
        raw_title = "BASERA MALL DUNE 3 TICKETS LIVE!"
        tags = "rotating_light,star,ticket,fire"
    else:
        raw_title = f"16TH SHOW ADDED: {ticket.get('cinema', 'CHENNAI')}!"
        tags = "calendar,ticket,movie_camera"

    clean_title = re.sub(r'[^\x00-\x7F]', '', raw_title).strip()
    headers = {
        "Title": clean_title,
        "Priority": "urgent",
        "Tags": tags,
        "Click": ticket["url"]
    }
    body = f"{ticket.get('badge')}: {ticket['title']} ({ticket.get('format', 'IMAX')}). Tap to book!"
    post_json(f"https://ntfy.sh/{topic}", body, headers=headers)
    print(f"[Alert/Ntfy] Push sent to topic '{topic}'!")

def send_ntfy_heartbeat(matches_count=0):
    if not CONFIG.get("SEND_HEARTBEAT"):
        return
    topic = CONFIG["NTFY_TOPIC"].replace("https://ntfy.sh/", "").strip()
    if not topic:
        return
    now_str = datetime.now().strftime("%H:%M")
    runner = "GitHub Actions Cloud" if os.getenv("GITHUB_ACTIONS") else "Local Python Daemon"
    title = f"Arrakis Radar: Heartbeat OK ({now_str} IST)"
    clean_title = re.sub(r'[^\x00-\x7F]', '', title).strip()
    body = (
        f"[{runner}] Active sweep at {now_str} IST. Matches detected: {matches_count}. Radar operational."
        if matches_count > 0
        else f"[{runner}] 5-min sweep at {now_str} IST. Standing by. Monitored: Basera Mall (all dates), 16th shows, Rows A-G (Palazzo & Luxe)."
    )
    headers = {
        "Title": clean_title,
        "Priority": "low",
        "Tags": "satellite,white_check_mark,clock",
        "Click": "https://chendur12x.github.io/i-wanna-build-a-poll-app/"
    }
    try:
        post_json(f"https://ntfy.sh/{topic}", body, headers=headers)
        print(f"[Heartbeat/Ntfy] Low-priority heartbeat dispatched to ntfy.sh/{topic}!")
    except Exception as e:
        print(f"[Heartbeat/Ntfy] Failed to dispatch heartbeat: {e}")

def send_voice_call(ticket):
    is_rows_ag = ticket.get("ruleType") in ["ROWS_A_TO_G_RELEASE", "LAST_5_ROWS_LATE_RELEASE"]
    is_basera = ticket.get("ruleType") == "BASERA_MALL_EXCLUSIVE"

    if is_rows_ag:
        msg = f"Urgent seat alert! Desired rows A to G tickets have just opened up at {ticket.get('cinema', 'cinema')} for the 16th show! Open app and book immediately!"
    elif is_basera:
        msg = "Urgent ticket alert! Dune 3 tickets are now live at Basera Mall Chennai. Check notifications and book immediately!"
    else:
        msg = f"Urgent ticket alert! A new 16th show has just been added at {ticket.get('cinema', 'Chennai multiplex')}. Check notifications to book now!"

    # 1. Twilio Voice Call
    sid = CONFIG["TWILIO_ACCOUNT_SID"]
    token = CONFIG["TWILIO_AUTH_TOKEN"]
    from_num = CONFIG["TWILIO_FROM_NUMBER"]
    to_num = CONFIG["TO_PHONE_NUMBER"]

    if sid and token and from_num and to_num:
        print(f"[Call/Twilio] 📞 Initiating phone call to {to_num}...")
        import base64
        import urllib.parse
        auth_str = base64.b64encode(f"{sid}:{token}".encode("utf-8")).decode("utf-8")
        headers = {
            "Authorization": f"Basic {auth_str}",
            "Content-Type": "application/x-www-form-urlencoded"
        }
        import html as html_lib
        safe_msg = html_lib.escape(msg)
        data = urllib.parse.urlencode({
            "To": to_num,
            "From": from_num,
            "Twiml": f'<Response><Pause length="1"/><Say voice="alice" language="en-IN">{safe_msg}</Say></Response>'
        }).encode("utf-8")
        url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls.json"
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                print(f"[Call/Twilio] Phone call placed! Status: {resp.status}")
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")
            print(f"[Call/Twilio] Phone call failed: HTTP {e.code} {e.reason} - {err_body}")
        except Exception as e:
            print(f"[Call/Twilio] Phone call failed: {e}")
    else:
        print("[Call/Twilio] Skipping voice call (Twilio credentials/numbers not configured).")

def dispatch_alerts(ticket):
    key = f"{ticket['platform']}_{ticket['title']}_{ticket.get('cinema', '')}_{ticket.get('showDate', '')}".lower()
    key = re.sub(r'[^a-z0-9_]', '_', key)
    if key in NOTIFIED_KEYS:
        print(f"[Deduplication] Already notified for '{key}', skipping duplicate.")
        return False

    NOTIFIED_KEYS.add(key)
    save_state(NOTIFIED_KEYS)

    print(f"\n🚨🚨🚨 [TICKETS DETECTED: {ticket.get('badge')}] 🚨🚨🚨")
    print(json.dumps(ticket, indent=2))
    send_telegram(ticket)
    send_discord(ticket)
    send_ntfy(ticket)
    send_voice_call(ticket)
    return True

def _district_node_fetch(method, url, payload=None, headers=None):
    """Fallback using Node.js https.request (matches poller.js Run #35 transport)."""
    import shutil
    import subprocess
    if not shutil.which("node"):
        return 0, ""
    req_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }
    if headers:
        req_headers.update(headers)
    body_str = json.dumps(payload) if payload is not None else ""
    if payload is not None:
        req_headers.setdefault("Content-Type", "application/json")
        req_headers["Content-Length"] = str(len(body_str.encode("utf-8")))
    js_code = (
        "const https=require('https');const u=new URL(process.argv[1]);"
        "const h=JSON.parse(process.argv[2]);const m=process.argv[3];const b=process.argv[4];"
        "const r=https.request({hostname:u.hostname,path:u.pathname+u.search,method:m,headers:h,timeout:12000},"
        "res=>{if(res.statusCode>=300&&res.statusCode<400&&res.headers.location){"
        "console.log(JSON.stringify({status:res.statusCode,loc:res.headers.location,data:''}));return;}"
        "let d='';res.on('data',c=>d+=c);res.on('end',()=>console.log(JSON.stringify({status:res.statusCode,data:d})));});"
        "r.on('error',e=>console.log(JSON.stringify({status:0,data:e.message})));"
        "r.on('timeout',()=>{r.destroy();console.log(JSON.stringify({status:0,data:'timeout'}));});"
        "if(b)r.write(b);r.end();"
    )
    try:
        proc = subprocess.run(
            ["node", "-e", js_code, url, json.dumps(req_headers), method, body_str],
            capture_output=True, text=True, timeout=CONFIG["TIMEOUT"] + 5
        )
        if proc.returncode == 0 and proc.stdout.strip():
            res = json.loads(proc.stdout.strip())
            if res.get("loc") and res["status"] in (301, 302, 303, 307, 308):
                loc = res["loc"]
                if not loc.startswith("http"):
                    from urllib.parse import urljoin
                    loc = urljoin(url, loc)
                return _district_node_fetch(method, loc, payload, headers)
            return int(res.get("status", 0)), res.get("data", "")
    except Exception:
        pass
    return 0, ""


def _district_http(method, url, payload=None, headers=None):
    """HTTP helper for District: tries urllib, then @request, then Node https.request on 403."""
    req_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }
    if headers:
        req_headers.update(headers)
    data_bytes = None
    if payload is not None:
        req_headers.setdefault("Content-Type", "application/json")
        data_bytes = json.dumps(payload).encode("utf-8")

    status, text = 0, ""
    try:
        req = urllib.request.Request(url, data=data_bytes, headers=req_headers, method=method)
        with urllib.request.urlopen(req, timeout=CONFIG["TIMEOUT"]) as resp:
            status = resp.status
            text = resp.read().decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as e:
        status = e.code
    except Exception:
        status = 0

    if status == 403 or status == 0:
        if method == "GET":
            try:
                b_status, b_text = _botasaurus_get({
                    "url": url,
                    "headers": req_headers,
                    "timeout": CONFIG["TIMEOUT"],
                    "proxy": CONFIG.get("PROXY_URL") or None,
                })
                if b_status == 200:
                    return b_status, b_text or ""
                status = b_status or status
            except Exception:
                pass
        if status in (403, 0):
            n_status, n_text = _district_node_fetch(method, url, payload, req_headers)
            if n_status:
                return n_status, n_text

    return status, text


def _get_district_guest_token(device_id):
    try:
        status, text = _district_http(
            "POST",
            "https://www.district.in/gw/auth/skip_login",
            payload={},
            headers={
                "x-device-id": device_id,
                "Origin": "https://www.district.in",
                "Referer": "https://www.district.in/",
            },
        )
        if status == 200 and text:
            return json.loads(text).get("token", {}).get("guest_token", "")
    except Exception as e:
        print(f"[District] Guest token warning: {e}")
    return ""


def _check_district_rows_ag(cinema_id, session_id, guest_token, device_id):
    try:
        status, text = _district_http(
            "POST",
            "https://www.district.in/gw/consumer/movies/v1/select-seat",
            payload={"cinemaId": int(cinema_id), "sessionId": str(session_id)},
            headers={
                "x-guest-token": guest_token,
                "x-access-token": guest_token,
                "x-device-id": device_id,
                "x-app-type": "ed_web",
                "Origin": "https://www.district.in",
                "Referer": "https://www.district.in/",
            },
        )
        if status != 200 or not text:
            return []
        data = json.loads(text)
        areas = data.get("seatLayout", {}).get("colAreas", {}).get("objArea", [])
        desired_rows = {"A", "B", "C", "D", "E", "F", "G"}
        open_seats = []
        for area in areas:
            for row in area.get("objRow", []) or []:
                row_id = str(row.get("PhyRowId", "")).strip().upper()
                if row_id not in desired_rows:
                    continue
                for seat in row.get("objSeat", []) or []:
                    if str(seat.get("SeatStatus")) == "0":
                        seat_num = seat.get("displaySeatNumber") or seat.get("seatNumber") or ""
                        open_seats.append(f"{row_id}{seat_num}")
        return open_seats
    except Exception as e:
        print(f"[District] Seat map check error (sid={session_id}): {e}")
        return []


def _cloakbrowser_district_session(movie_url, device_id):
    """Fetch District movie page & seat maps using CloakBrowser (C++ patched stealth Chromium)."""
    license_key = CONFIG.get("CLOAKBROWSER_LICENSE_KEY") or os.getenv("CLOAKBROWSER_LICENSE_KEY", "").strip()
    key_file = os.path.expanduser("~/.cloakbrowser/license.key")
    if not license_key and not os.path.exists(key_file):
        print("[District/CloakBrowser] Skipping — CLOAKBROWSER_LICENSE_KEY not set (get free key at https://cloakbrowser.dev/free).")
        return None

    try:
        from cloakbrowser import launch as cloak_launch
    except ImportError:
        print("[District/CloakBrowser] cloakbrowser package not installed.")
        return None

    proxy = CONFIG.get("PROXY_URL") or None
    browser = None
    try:
        browser = cloak_launch(
            headless=True if _IS_LINUX and not os.getenv("DISPLAY") else False,
            proxy=proxy,
            geoip=bool(proxy),
            humanize=True,
            license_key=license_key or None,
        )
        page = browser.new_page()
        resp = page.goto(movie_url, wait_until="domcontentloaded", timeout=30000)
        http_status = resp.status if resp else 0
        page.wait_for_timeout(2000)
        html = page.content() or ""
        t_m = re.search(r'<title[^>]*>(.*?)</title>', html, re.S | re.I)
        title = re.sub(r'\s+', ' ', t_m.group(1)).strip()[:60] if t_m else "none"
        print(f"[District/CloakBrowser] goto -> status={http_status} len={len(html)} title='{title}'")

        if http_status != 200 or "__NEXT_DATA__" not in html:
            return {"status": http_status or 403, "html": "", "seat_maps": {}}

        seat_maps = {}
        m_next = re.search(r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', html, re.S)
        if m_next:
            parsed_next = json.loads(m_next.group(1))
            movies_state = parsed_next.get("props", {}).get("pageProps", {}).get("initialState", {}).get("movies", {})
            sess_obj = next(iter((movies_state.get("movieSessions") or {}).values()), None)
            if sess_obj and sess_obj.get("searchDate") == "2026-12-16":
                page_data = sess_obj.get("pageData") or {}
                cinemas = (page_data.get("nearbyCinemas") or []) + (page_data.get("farCinemas") or [])
                target_cinemas = [
                    c for c in cinemas
                    if re.search(r'palazzo|nexus vijaya|luxe|phoenix market city|jazz cinemas', c.get("cinemaInfo", {}).get("name", ""), re.I)
                ]
                sessions_to_check = []
                for c in target_cinemas:
                    for s in c.get("sessions") or []:
                        total_avail = sum((a.get("sAvail") or 0) for a in (s.get("areas") or []))
                        if total_avail > 0 and s.get("cid") and s.get("sid"):
                            sessions_to_check.append({"cid": int(s["cid"]), "sid": str(s["sid"])})

                if sessions_to_check:
                    seat_maps = page.evaluate("""async ({ deviceId, sessions }) => {
                        const out = {};
                        let guestToken = '';
                        try {
                            const r1 = await fetch('/gw/auth/skip_login', {
                                method: 'POST',
                                headers: { 'Content-Type': 'application/json', 'x-device-id': deviceId },
                                body: '{}'
                            });
                            if (r1.ok) {
                                const d1 = await r1.json();
                                guestToken = (d1.token && d1.token.guest_token) || '';
                            }
                        } catch (e) {}
                        if (!guestToken) return out;
                        const desired = new Set(['A','B','C','D','E','F','G']);
                        for (const s of sessions) {
                            try {
                                const r2 = await fetch('/gw/consumer/movies/v1/select-seat', {
                                    method: 'POST',
                                    headers: {
                                        'Content-Type': 'application/json',
                                        'x-guest-token': guestToken,
                                        'x-access-token': guestToken,
                                        'x-device-id': deviceId,
                                        'x-app-type': 'ed_web'
                                    },
                                    body: JSON.stringify({ cinemaId: s.cid, sessionId: s.sid })
                                });
                                if (!r2.ok) continue;
                                const d2 = await r2.json();
                                const areas = (d2.seatLayout && d2.seatLayout.colAreas && d2.seatLayout.colAreas.objArea) || [];
                                const openSeats = [];
                                for (const area of areas) {
                                    for (const row of (area.objRow || [])) {
                                        const rowId = String(row.PhyRowId || '').trim().toUpperCase();
                                        if (!desired.has(rowId)) continue;
                                        for (const seat of (row.objSeat || [])) {
                                            if (String(seat.SeatStatus) === '0') {
                                                openSeats.push(rowId + (seat.displaySeatNumber || seat.seatNumber || ''));
                                            }
                                        }
                                    }
                                }
                                out[s.sid] = openSeats;
                            } catch (e) {}
                        }
                        return out;
                    }""", {"deviceId": device_id, "sessions": sessions_to_check}) or {}

        return {"status": 200, "html": html, "seat_maps": seat_maps}
    except Exception as e:
        print(f"[District/CloakBrowser] Error: {e}")
        return {"status": 0, "html": "", "seat_maps": {}}
    finally:
        if browser:
            try:
                browser.close()
            except Exception:
                pass


@browser(
    enable_xvfb_virtual_display=_IS_LINUX,
    block_images=False,
    tiny_profile=True,
    profile="arrakis_district",
    create_error_logs=False,
    output=None,
)
def _botasaurus_district_session(driver: Driver, data):
    """Try multiple Botasaurus browser methods for District and log what works."""
    movie_url = data["movie_url"]
    device_id = data["device_id"]

    def _has_data(h):
        return bool(h and "__NEXT_DATA__" in h and len(h) > 10000)

    def _diag(label, h, code=None):
        t_m = re.search(r'<title[^>]*>(.*?)</title>', h or "", re.S | re.I)
        title = re.sub(r'\s+', ' ', t_m.group(1)).strip()[:60] if t_m else "none"
        print(f"[District/Botasaurus] {label} -> status={code} len={len(h or '')} title='{title}'")

    html = ""
    status = 403

    # Method 1: google_get with bypass_cloudflare=True
    try:
        driver.google_get(movie_url, bypass_cloudflare=True)
        driver.sleep(2)
        h1 = driver.page_html or ""
        _diag("M1 google_get", h1, 200 if _has_data(h1) else 403)
        if _has_data(h1):
            html, status = h1, 200
    except Exception as e:
        print(f"[District/Botasaurus] M1 error: {e}")

    # Method 2: driver.requests.get inside solved browser session
    if status != 200:
        try:
            driver.short_random_sleep()
            r2 = driver.requests.get(movie_url)
            h2 = r2.text or ""
            _diag("M2 requests.get", h2, r2.status_code)
            if r2.status_code == 200 and _has_data(h2):
                html, status = h2, 200
        except Exception as e:
            print(f"[District/Botasaurus] M2 error: {e}")

    # Method 3: direct driver.get + detect_and_bypass_cloudflare
    if status != 200:
        try:
            driver.get(movie_url, bypass_cloudflare=True)
            driver.sleep(2)
            try:
                driver.detect_and_bypass_cloudflare()
            except Exception:
                pass
            h3 = driver.page_html or ""
            _diag("M3 direct get+bypass", h3, 200 if _has_data(h3) else 403)
            if _has_data(h3):
                html, status = h3, 200
        except Exception as e:
            print(f"[District/Botasaurus] M3 error: {e}")

    # Method 4: human_mode + homepage first -> get_via_this_page / in-page fetch
    if status != 200:
        try:
            driver.enable_human_mode()
            driver.get("https://www.district.in/movies/chennai", bypass_cloudflare=True)
            driver.sleep(2)
            h_home = driver.page_html or ""
            _diag("M4a home", h_home, 200 if len(h_home) > 10000 else 403)
            driver.get_via_this_page(movie_url)
            driver.sleep(2)
            h4 = driver.page_html or ""
            _diag("M4b get_via_this_page", h4, 200 if _has_data(h4) else 403)
            if _has_data(h4):
                html, status = h4, 200
            else:
                h5 = driver.run_js(f"""
                    return (async () => {{
                        try {{
                            const r = await fetch({json.dumps(movie_url)});
                            return r.status + ':::' + await r.text();
                        }} catch (e) {{ return '0:::'; }}
                    }})();
                """) or "0:::"
                f_code, f_body = h5.split(":::", 1) if ":::" in h5 else ("0", "")
                _diag("M5 in-page fetch", f_body, f_code)
                if f_code == "200" and _has_data(f_body):
                    html, status = f_body, 200
        except Exception as e:
            print(f"[District/Botasaurus] M4/M5 error: {e}")

    if status != 200 or "__NEXT_DATA__" not in html:
        return {"status": status, "html": "", "seat_maps": {}}

    # Extract sessions needing seat-map checks so we can fetch them inside Chrome's context
    seat_maps = {}
    m_next = re.search(r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', html, re.S)
    if m_next:
        try:
            parsed_next = json.loads(m_next.group(1))
            movies_state = parsed_next.get("props", {}).get("pageProps", {}).get("initialState", {}).get("movies", {})
            sess_obj = next(iter((movies_state.get("movieSessions") or {}).values()), None)
            if sess_obj and sess_obj.get("searchDate") == "2026-12-16":
                page_data = sess_obj.get("pageData") or {}
                cinemas = (page_data.get("nearbyCinemas") or []) + (page_data.get("farCinemas") or [])
                target_cinemas = [
                    c for c in cinemas
                    if re.search(r'palazzo|nexus vijaya|luxe|phoenix market city|jazz cinemas', c.get("cinemaInfo", {}).get("name", ""), re.I)
                ]
                sessions_to_check = []
                for c in target_cinemas:
                    for s in c.get("sessions") or []:
                        total_avail = sum((a.get("sAvail") or 0) for a in (s.get("areas") or []))
                        if total_avail > 0 and s.get("cid") and s.get("sid"):
                            sessions_to_check.append({"cid": int(s["cid"]), "sid": str(s["sid"])})

                if sessions_to_check:
                    seat_maps = driver.run_js(f"""
                        return (async () => {{
                            const deviceId = {json.dumps(device_id)};
                            const sessions = {json.dumps(sessions_to_check)};
                            const out = {{}};
                            let guestToken = '';
                            try {{
                                const r1 = await fetch('/gw/auth/skip_login', {{
                                    method: 'POST',
                                    headers: {{ 'Content-Type': 'application/json', 'x-device-id': deviceId }},
                                    body: '{{}}'
                                }});
                                if (r1.ok) {{
                                    const d1 = await r1.json();
                                    guestToken = (d1.token && d1.token.guest_token) || '';
                                }}
                            }} catch (e) {{}}
                            if (!guestToken) return out;
                            const desired = new Set(['A','B','C','D','E','F','G']);
                            for (const s of sessions) {{
                                try {{
                                    const r2 = await fetch('/gw/consumer/movies/v1/select-seat', {{
                                        method: 'POST',
                                        headers: {{
                                            'Content-Type': 'application/json',
                                            'x-guest-token': guestToken,
                                            'x-access-token': guestToken,
                                            'x-device-id': deviceId,
                                            'x-app-type': 'ed_web'
                                        }},
                                        body: JSON.stringify({{ cinemaId: s.cid, sessionId: s.sid }})
                                    }});
                                    if (!r2.ok) continue;
                                    const d2 = await r2.json();
                                    const areas = (d2.seatLayout && d2.seatLayout.colAreas && d2.seatLayout.colAreas.objArea) || [];
                                    const openSeats = [];
                                    for (const area of areas) {{
                                        for (const row of (area.objRow || [])) {{
                                            const rowId = String(row.PhyRowId || '').trim().toUpperCase();
                                            if (!desired.has(rowId)) continue;
                                            for (const seat of (row.objSeat || [])) {{
                                                if (String(seat.SeatStatus) === '0') {{
                                                    openSeats.push(rowId + (seat.displaySeatNumber || seat.seatNumber || ''));
                                                }}
                                            }}
                                        }}
                                    }}
                                    out[s.sid] = openSeats;
                                }} catch (e) {{}}
                            }}
                            return out;
                        }})();
                    """) or {}
        except Exception:
            pass

    return {"status": status, "html": html, "seat_maps": seat_maps}


def poll_district():
    log_prefix = "[District]"
    start = time.time()
    city = CONFIG["CITY"]
    keyword = CONFIG["MOVIE_KEYWORD"]

    explore_urls = [
        f"https://www.district.in/movies/{city}",
        "https://www.district.in/movies/"
    ]
    html = ""
    for u in explore_urls:
        status, content = _district_http("GET", u)
        if status == 200 and len(content) > 500:
            html = content
            break

    movie_slugs = list(set(re.findall(r'/movies/([a-zA-Z0-9\-]+(?:-MV[0-9]+)?)', html))) if html else []
    matched = [s for s in movie_slugs if keyword in s.lower() and f"-in-{city}" in s.lower()]
    if not matched and keyword == "dune" and city == "chennai":
        matched = ["dune-part-three-movie-tickets-in-chennai-MV207332"]

    elapsed = int((time.time() - start) * 1000)
    print(f"{log_prefix} Catalog scanned: {len(movie_slugs)} titles | Matched '{keyword}' in {city}: {len(matched)} ({elapsed}ms)")

    discoveries = []
    import random
    import string
    device_id = "arrakis-radar-" + "".join(random.choices(string.ascii_lowercase + string.digits, k=8))
    guest_token = ""

    for slug in matched:
        movie_url = f"https://www.district.in/movies/{slug}?fromdate=2026-12-16"
        browser_seat_maps = None
        status, m_html = _district_http("GET", movie_url)
        if status != 200 or not m_html:
            print(f"{log_prefix} HTTP {status} on @request for {movie_url}, trying CloakBrowser...")
            c_res = _cloakbrowser_district_session(movie_url, device_id)
            if c_res and c_res.get("status") == 200 and c_res.get("html"):
                status = 200
                m_html = c_res["html"]
                browser_seat_maps = c_res.get("seat_maps") or {}
            else:
                print(f"{log_prefix} Switching to @browser session...")
                try:
                    b_res = _botasaurus_district_session({"movie_url": movie_url, "device_id": device_id})
                    status = b_res.get("status", 0)
                    m_html = b_res.get("html", "")
                    browser_seat_maps = b_res.get("seat_maps") or {}
                except Exception as e:
                    print(f"{log_prefix} @browser session error: {e}")
                    status, m_html = 0, ""

        if status != 200 or not m_html:
            print(f"{log_prefix} Could not fetch {movie_url} (HTTP {status}).")
            continue

        title = re.sub(r'-movie-tickets.*$', '', slug).replace("-", " ").upper()
        m_next = re.search(r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', m_html, re.S)
        if not m_next:
            idx = m_html.find("__NEXT_DATA__")
            if idx == -1:
                continue
            s_idx = m_html.find(">", idx) + 1
            e_idx = m_html.find("</script>", s_idx)
            raw_next = m_html[s_idx:e_idx]
        else:
            raw_next = m_next.group(1)

        try:
            parsed_next = json.loads(raw_next)
        except Exception:
            continue

        movies_state = parsed_next.get("props", {}).get("pageProps", {}).get("initialState", {}).get("movies", {})
        sessions_map = movies_state.get("movieSessions") or {}
        if not sessions_map:
            continue
        sess_obj = next(iter(sessions_map.values()), None)
        if not sess_obj or sess_obj.get("searchDate") != "2026-12-16":
            print(f"{log_prefix} No 2026-12-16 sessions listed yet for {title}.")
            continue

        page_data = sess_obj.get("pageData") or {}
        cinemas = (page_data.get("nearbyCinemas") or []) + (page_data.get("farCinemas") or [])
        target_cinemas = [
            c for c in cinemas
            if re.search(r'palazzo|nexus vijaya|luxe|phoenix market city|jazz cinemas', c.get("cinemaInfo", {}).get("name", ""), re.I)
        ]
        print(f"{log_prefix} Found {len(target_cinemas)} target cinemas (Palazzo/Luxe) on 2026-12-16.")

        for cinema in target_cinemas:
            c_name = cinema.get("cinemaInfo", {}).get("name") or "Palazzo / Luxe IMAX"
            for session in cinema.get("sessions") or []:
                total_avail = sum((a.get("sAvail") or 0) for a in (session.get("areas") or []))
                show_time_raw = session.get("showTime") or ""
                show_time_str = show_time_raw.split("T")[1] if "T" in show_time_raw else show_time_raw

                if total_avail == 0:
                    print(f"{log_prefix} {c_name} ({show_time_str}): 0 seats available. Skipping seat-map call.")
                    continue

                if browser_seat_maps is not None:
                    open_seats_ag = browser_seat_maps.get(str(session.get("sid")), [])
                else:
                    if not guest_token:
                        guest_token = _get_district_guest_token(device_id)

                    open_seats_ag = (
                        _check_district_rows_ag(session.get("cid"), session.get("sid"), guest_token, device_id)
                        if guest_token else []
                    )
                seat_preview = ", ".join(open_seats_ag) if open_seats_ag else "none"
                print(f"{log_prefix} {c_name} ({show_time_str}): Total avail={total_avail} | Rows A–G open={len(open_seats_ag)} [{seat_preview}]")

                if open_seats_ag:
                    eval_res = evaluate_show_eligibility(
                        c_name,
                        "2026-12-16",
                        f"Palazzo & Luxe Rows {seat_preview}",
                        {
                            "is_rows_a_g_open": True,
                            "rows": f"Rows A–G Open: {seat_preview}",
                        },
                    )
                    if eval_res["eligible"]:
                        item = {
                            "title": title,
                            "platform": "District (Zomato)",
                            "url": movie_url,
                            "city": city,
                            "cinema": c_name,
                            "showDate": "2026-12-16",
                            "showTime": show_time_str,
                            "rows": eval_res.get("rows"),
                            "format": "IMAX Laser (1.90:1)",
                            "status": f"ROWS A–G OPEN ({len(open_seats_ag)} SEATS): {seat_preview}",
                            "ruleType": eval_res["ruleType"],
                            "badge": eval_res["badge"],
                        }
                        discoveries.append(item)
                        dispatch_alerts(item)

    return discoveries

def _extract_bms_show_stats(html, keyword, format_req="IMAX"):
    """Parse window.__INITIAL_STATE__ from BookMyShow venue page and return show/ticket counts."""
    m = re.search(r'window\.__INITIAL_STATE__\s*=\s*(\{.*?\});?\s*</script>', html, re.S)
    if not m:
        return None
    try:
        state = json.loads(m.group(1))
    except Exception:
        return None

    queries = state.get("venueShowtimesFunctionalApi", {}).get("queries", {})
    show_dates = []
    events = []
    for qk, qv in queries.items():
        if "getShowtimesByVenue" in qk:
            data = qv.get("data") or {}
            show_dates = data.get("ShowDatesArray") or []
            sdt = data.get("showDetailsTransformed") or {}
            events = sdt.get("Event") or []
            break

    total_shows = 0
    available_shows = 0
    available_seats = 0
    desired_shows = 0
    desired_seats = 0
    matched_items = []

    for ev in events:
        ev_title = ev.get("EventTitle", "")
        for ce in ev.get("ChildEvents") or []:
            ce_name = ce.get("EventName", "") or ev_title
            ev_dim = ce.get("EventDimension", "")
            full_name = f"{ev_title} {ce_name} {ev_dim}"
            is_movie_match = keyword in full_name.lower()
            is_format_match = not format_req or format_req.lower() in full_name.lower()

            for st in ce.get("ShowTimes") or []:
                total_shows += 1
                st_avail = str(st.get("AvailStatus", "0"))
                cats = st.get("Categories") or []
                show_has_avail = st_avail in ("1", "2") or any(str(c.get("AvailStatus", "0")) in ("1", "2") for c in cats)

                if show_has_avail:
                    available_shows += 1

                show_seats = 0
                has_elite_avail = False
                for c in cats:
                    c_avail = str(c.get("AvailStatus", "0"))
                    try:
                        c_seats = int(c.get("BestAvailableSeats") or 0)
                    except (TypeError, ValueError):
                        c_seats = 0
                    if c_avail in ("1", "2"):
                        show_seats += c_seats
                        desc = f"{c.get('PriceDesc', '')} {c.get('CurPrice', '')}".lower()
                        if "elite" in desc or "508.34" in desc:
                            has_elite_avail = True

                available_seats += show_seats

                date_code = str(st.get("ShowDateCode", ""))
                is_16th = date_code.endswith("16")
                attrs = str(st.get("Attributes", ""))
                is_desired_format = is_format_match or (format_req.lower() in attrs.lower())

                if is_movie_match and is_desired_format and is_16th and show_has_avail and has_elite_avail:
                    desired_shows += 1
                    desired_seats += show_seats
                    matched_items.append({
                        "event": ce_name,
                        "eventCode": ce.get("EventCode", ""),
                        "sessionId": str(st.get("SessionId", "")),
                        "showTime": st.get("ShowTime", ""),
                        "dateCode": date_code,
                        "seats": show_seats,
                    })

    return {
        "show_dates": show_dates,
        "total_events": len(events),
        "total_shows": total_shows,
        "available_shows": available_shows,
        "available_seats": available_seats,
        "desired_shows": desired_shows,
        "desired_seats": desired_seats,
        "matched_items": matched_items,
    }


def _check_rows_ag_on_seatmap(driver: Driver, event_code, venue_code, session_id, date_code):
    """Open BMS seat-layout page and count available seats in Rows A-G from canvas draw calls."""
    if not (event_code and venue_code and session_id and date_code):
        return None
    seat_url = f"https://in.bookmyshow.com/movies/chen/seat-layout/{event_code}/{venue_code}/{session_id}/{date_code}"
    driver.get(seat_url)
    time.sleep(2)
    driver.run_js("""
        window.__bmsItems = [];
        if (!CanvasRenderingContext2D.prototype.__bmsHooked) {
            CanvasRenderingContext2D.prototype.__bmsHooked = true;
            const origFillText = CanvasRenderingContext2D.prototype.fillText;
            CanvasRenderingContext2D.prototype.fillText = function(text, x, y) {
                const tr = this.getTransform();
                window.__bmsItems.push({
                    t: String(text).trim(),
                    x: Math.round(tr.e + x),
                    y: Math.round(tr.f + y),
                    fs: this.fillStyle
                });
                return origFillText.apply(this, arguments);
            };
        }
        const els = Array.from(document.querySelectorAll('button, div, span, a'));
        const btn = els.find(el => el.textContent && el.textContent.trim() === 'Select Seats' && el.children.length === 0);
        if (btn) btn.click();
    """)
    time.sleep(3)
    res = driver.run_js("""
        const items = window.__bmsItems || [];
        const rowLabels = [];
        for (const i of items) {
            if (i.fs === '#000000' && i.x < 40 && /^[A-Z]$/.test(i.t)) {
                if (!rowLabels.find(r => r.t === i.t && Math.abs(r.y - i.y) < 5)) {
                    rowLabels.push(i);
                }
            }
        }
        const availDigits = items.filter(i => i.fs === '#666666' && /^\\d+$/.test(i.t));
        const rowsAG = new Set(['A', 'B', 'C', 'D', 'E', 'F', 'G']);
        const agSeats = new Set();
        const allSeats = new Set();
        const agRowsFound = new Set();

        for (const s of availDigits) {
            let bestRow = null, bestDist = 9999;
            for (const r of rowLabels) {
                const d = Math.abs(s.y - r.y);
                if (d < bestDist) { bestDist = d; bestRow = r.t; }
            }
            const seatBucket = `${bestRow || 'OTHER'}_${Math.round(s.y / 15)}_${Math.round(s.x / 20)}`;
            allSeats.add(seatBucket);
            if (bestRow && bestDist < 15 && rowsAG.has(bestRow)) {
                agSeats.add(seatBucket);
                agRowsFound.add(bestRow);
            }
        }
        return {
            agCount: agSeats.size,
            totalAvailCount: allSeats.size,
            agRows: Array.from(agRowsFound).sort(),
            rowsDetected: rowLabels.length
        };
    """)
    return res


@browser(
    enable_xvfb_virtual_display=_IS_LINUX,
    block_images=True,
    tiny_profile=True,
    profile="arrakis_radar",
    create_error_logs=False,
    output=None,
)
def _botasaurus_bms_session(driver: Driver, data):
    """Fetch all BMS venue URLs and any *16 date tabs using headful Chrome + browser fetch API."""
    keyword = data["keyword"]
    format_req = data["format_req"]
    results = []
    first = True

    for tgt in data["targets"]:
        if first:
            driver.google_get(tgt["url"], bypass_cloudflare=True)
            html = driver.page_html or ""
            status = 200 if len(html) > 10000 else 403
            if status == 403:
                driver.short_random_sleep()
                resp = driver.requests.get(tgt["url"])
                status = resp.status_code
                html = resp.text or ""
            first = False
        else:
            driver.short_random_sleep()
            resp = driver.requests.get(tgt["url"])
            status = resp.status_code
            html = resp.text or ""

        stats = _extract_bms_show_stats(html, keyword, format_req) if status == 200 else None
        date_results = []

        if stats:
            for d in stats["show_dates"]:
                dc = str(d.get("DateCode", ""))
                if dc.endswith("16") and not d.get("isDisabled"):
                    driver.short_random_sleep()
                    d_resp = driver.requests.get(f"{tgt['url']}/{dc}")
                    d_status = d_resp.status_code
                    d_html = d_resp.text or ""
                    d_stats = _extract_bms_show_stats(d_html, keyword, format_req) if d_status == 200 else None
                    if d_stats and d_stats["matched_items"]:
                        venue_code = tgt["url"].rstrip("/").split("/")[-1]
                        verified_items = []
                        for item in d_stats["matched_items"]:
                            sm = _check_rows_ag_on_seatmap(
                                driver,
                                item.get("eventCode"),
                                venue_code,
                                item.get("sessionId"),
                                item.get("dateCode"),
                            )
                            if sm:
                                print(
                                    f"[BookMyShow/SeatMap] {venue_code} {item['showTime']} -> "
                                    f"Rows A-G available: {sm['agCount']} {sm['agRows']} | "
                                    f"Total available on map: {sm['totalAvailCount']}"
                                )
                                if sm["agCount"] > 0:
                                    item["seats"] = sm["agCount"]
                                    item["agRows"] = sm["agRows"]
                                    verified_items.append(item)
                        d_stats["matched_items"] = verified_items
                        d_stats["desired_shows"] = len(verified_items)
                        d_stats["desired_seats"] = sum(i["seats"] for i in verified_items)
                    date_results.append({
                        "date_code": dc,
                        "status": d_status,
                        "len": len(d_html),
                        "stats": d_stats,
                    })

        results.append({
            "target": tgt,
            "status": status,
            "len": len(html),
            "stats": stats,
            "date_results": date_results,
        })

    return results


def _process_bms_stats(tgt, status, html_len, stats, keyword, city, discoveries, label=""):
    log_prefix = "[BookMyShow]"
    suffix = f" [{label}]" if label else ""
    if stats:
        print(
            f"{log_prefix} {tgt['name']}{suffix} -> HTTP {status} | "
            f"Events: {stats['total_events']} | "
            f"Tickets/Shows Available: {stats['available_shows']}/{stats['total_shows']} "
            f"(Seats: {stats['available_seats']}) | "
            f"Desired ({keyword}/16th/Elite): {stats['desired_shows']} shows ({stats['desired_seats']} seats)"
        )
        for match in stats["matched_items"]:
            eval_res = evaluate_show_eligibility(tgt["cinema"], "16th Show", "Palazzo & Luxe 16th Rows A-G Radar", {
                "is_rows_a_g_open": True,
                "rows": "Desired Rows A–G (Elite Tier ₹508.34)"
            })
            if eval_res["eligible"]:
                item = {
                    "title": match["event"].upper(),
                    "platform": "BookMyShow",
                    "url": tgt["url"],
                    "city": city,
                    "cinema": tgt["cinema"],
                    "showDate": f"16th Show ({match['showTime']})",
                    "rows": eval_res.get("rows"),
                    "format": "IMAX Laser (1.90:1)",
                    "status": "DESIRED ROWS A–G TICKETS OPENED!",
                    "ruleType": eval_res["ruleType"],
                    "badge": eval_res["badge"]
                }
                discoveries.append(item)
                dispatch_alerts(item)
    else:
        print(f"{log_prefix} {tgt['name']}{suffix} -> HTTP {status} ({html_len} bytes)")


def poll_bms():
    log_prefix = "[BookMyShow]"
    city = CONFIG["CITY"]
    keyword = CONFIG["MOVIE_KEYWORD"]
    format_req = CONFIG["FORMAT_REQUIRED"]
    headers = {"Referer": "https://in.bookmyshow.com/", "x-bms-app": "web"}
    if CONFIG["BMS_COOKIE"]:
        headers["Cookie"] = CONFIG["BMS_COOKIE"]

    targets = [
        {"name": "PVR INOX Palazzo IMAX (PVPZ)", "url": "https://in.bookmyshow.com/cinemas/chen/pvr-palazzo-the-nexus-vijaya-mall/buytickets/PVPZ", "cinema": "PVR INOX Palazzo IMAX (Nexus Vijaya)"},
        {"name": "INOX LUXE Phoenix Market City (INPR)", "url": "https://in.bookmyshow.com/cinemas/chen/inox-luxe-phoenix-market-city-velachery/buytickets/INPR", "cinema": "PVR INOX Luxe IMAX (Phoenix Marketcity)"}
    ]

    discoveries = []
    # Probe first target with fast @request; if blocked (403), run all targets in one shared @browser session
    probe_status, probe_html = _botasaurus_get({
        "url": targets[0]["url"],
        "headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            **headers,
        },
        "timeout": CONFIG["TIMEOUT"],
        "proxy": CONFIG.get("PROXY_URL") or None,
    })

    if probe_status == 403:
        print(f"{log_prefix} HTTP 403 on @request, switching to single shared @browser session for all venues...")
        session_results = _botasaurus_bms_session({
            "targets": targets,
            "keyword": keyword,
            "format_req": format_req,
        })
        for res in session_results:
            _process_bms_stats(res["target"], res["status"], res["len"], res["stats"], keyword, city, discoveries)
            for dr in res["date_results"]:
                _process_bms_stats(res["target"], dr["status"], dr["len"], dr["stats"], keyword, city, discoveries, label=dr["date_code"])
        return discoveries

    # Fast @request path (when not blocked)
    for idx, tgt in enumerate(targets):
        status, html = (probe_status, probe_html) if idx == 0 else fetch_url(tgt["url"], headers=headers)
        if status != 200:
            print(f"{log_prefix} {tgt['name']} -> HTTP {status} ({len(html)} bytes)")
            continue
        stats = _extract_bms_show_stats(html, keyword, format_req)
        _process_bms_stats(tgt, status, len(html), stats, keyword, city, discoveries)
        if stats:
            for d in stats["show_dates"]:
                dc = str(d.get("DateCode", ""))
                if dc.endswith("16") and not d.get("isDisabled"):
                    d_status, d_html = fetch_url(f"{tgt['url']}/{dc}", headers=headers)
                    d_stats = _extract_bms_show_stats(d_html, keyword, format_req) if d_status == 200 else None
                    _process_bms_stats(tgt, d_status, len(d_html), d_stats, keyword, city, discoveries, label=dc)

    return discoveries

def run_sweep():
    print(f"\n========================================================")
    print(f"[Arrakis Radar] Rows A–G Sweep Started at {datetime.now().strftime('%H:%M:%S')}")
    print(f"Rule: ONLY Desired Rows A–G (Elite ₹508.34) at Palazzo & Luxe on 16th (Checked every sweep)")
    print(f"Active Persisted State Keys: {len(NOTIFIED_KEYS)}")
    print(f"========================================================")

    res_district = poll_district()
    res_bms = poll_bms()
    all_res = res_district + res_bms
    if not all_res:
        print("[Arrakis Radar] No open seats in Desired Rows A–G yet. Standing by...")

    send_ntfy_heartbeat(len(all_res))
    return all_res

def test_alert():
    print("[Test] Sending simulated test alert for Desired Rows A–G...")
    mock_rows_ag = {
        "title": "DUNE 3: MESSIAH (CHENNAI IMAX LASER)",
        "platform": "BookMyShow & District [ROWS A-G RADAR]",
        "url": "https://in.bookmyshow.com/cinemas/che/pvr-palazzo-the-nexus-vijaya-mall-vadapalani-chennai/buytickets/PALZ/",
        "city": CONFIG["CITY"],
        "cinema": "PVR INOX Palazzo IMAX (Nexus Vijaya Vadapalani)",
        "showDate": "December 16th",
        "rows": "Desired Rows A–G (Elite ₹508.34 - Top/Back Rows)",
        "format": "IMAX Laser (1.90:1)",
        "status": "DESIRED ROWS A–G (ELITE SEATS) UNLOCKED ONLINE!",
        "ruleType": "ROWS_A_TO_G_RELEASE",
        "badge": "💺 ROWS A–G RELEASED (Palazzo IMAX - 16th)"
    }
    dispatch_alerts(mock_rows_ag)
    print("[Test] Completed simulated Rows A–G test alert.")

if __name__ == "__main__":
    loop_arg = next((a for a in sys.argv if a.startswith("--loop-minutes=")), None)
    if "--test-alert" in sys.argv:
        test_alert()
    elif "--once" in sys.argv:
        run_sweep()
        print("[Arrakis Radar] Single sweep completed.")
    elif loop_arg:
        loop_minutes = int(loop_arg.split("=", 1)[1])
        end_time = time.time() + loop_minutes * 60
        print(f"[Arrakis Radar] Starting {loop_minutes}-minute polling loop (interval: {CONFIG['POLL_INTERVAL_SECONDS']}s)...")
        while time.time() < end_time:
            run_sweep()
            remaining = end_time - time.time()
            if remaining <= 0:
                break
            time.sleep(min(CONFIG["POLL_INTERVAL_SECONDS"], remaining))
        print("[Arrakis Radar] Polling loop duration completed.")
    else:
        print(f"[Arrakis Radar] Starting background poller loop every {CONFIG['POLL_INTERVAL_SECONDS']}s...")
        while True:
            run_sweep()
            time.sleep(CONFIG["POLL_INTERVAL_SECONDS"])
