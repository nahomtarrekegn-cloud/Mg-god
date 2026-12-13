# ============================================================
# 𝐌𝐆 𝐆𝐎𝐃 — HI2 EMAIL CHECKER BOT
# Premium Edition | SQLite | Async Workers | Watch System
# ============================================================

import re
import os
import io
import json
import time
import random
import shutil
import string
import sqlite3
import zipfile
import threading
import datetime
import requests
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED

OWNER_NAME = "𝐌𝐆 𝐆𝐎𝐃"
OWNER_USERNAME = "MG_GOD_X"
BRAND = "𝐌𝐆 𝐆𝐎𝐃"

USAGE = f"""🤖 {BRAND} Email Checker Bot — Commands

/start — Start bot & show menu
/check — Send emails to check (.txt file or paste lines)
/last — Show last job full results
/stats — Your stats dashboard
/history — Last 10 jobs table
/claimed — Your claimed emails
/export — Export your results as CSV
/retry_failed — Re-check failed emails from last job
/recheck_taken — Re-check taken emails (asks confirm)
/search <email> — Search an email in your history
/generate <count> — Generate & check random usernames (max 50)
/watch <email> — Watch email, auto-claim when free (max 5)
/unwatch <email> — Remove a watch
/mywatches — List your watches
/insights — Pattern insights from your history
/analytics — Analytics dashboard
/help — Show this help

Admin: /stats, /broadcast, /health, /clearcache, /approve, /ban, /abuse, /backup
"""

# ================= CONFIG =================
BOT_TOKEN = "9113798994:AAEPlKRDcr-uBIYCXFzNDfgHSq30n9mSBp0"          # <-- apna bot token yahan daalo
ADMIN_IDS = 7112212121     # <-- apna Telegram ID yahan daalo (e.g. [123456789])

WORKERS_START = 6
WORKERS_MIN = 1
MAX_RETRIES = 2
RETRY_DELAY = 2
CAPTCHA_RETRIES = 3
PROGRESS_INTERVAL = 2.0
LARGE_LIST_THRESHOLD = 200
DB_PATH = "mggod_bot_state.db"
LOG_PATH = "mggod.log"
RECAPTCHA_SITE_KEY = "6LfEUPkgAAAAAKTgbMoewQkWBEQhO2VPL4QviKct"
CREATE_URL = "https://hi2.in/api/custom"
DAILY_LIMIT = 500
MAX_WATCHES_PER_USER = 5
WATCH_INTERVAL_SEC = 1800
ALLOWLIST_ENABLED = False

API = f"https://api.telegram.org/bot{BOT_TOKEN}"
LAST_UPDATE_ID = 0
START_TIME = time.time()
STOP_EVENT = threading.Event()
DB_LOCK = threading.Lock()
LOG_LOCK = threading.Lock()
JOB_LOCK = threading.Lock()
LAST_ERROR = {"t": 0, "msg": ""}
JOB_QUEUE = []
CURRENT_JOB = [None]
JOBS_MEM = {}
USER_STATE = {}
JOB_SUBMIT_TIMES = {}

DB = sqlite3.connect(DB_PATH, check_same_thread=False)
DB.row_factory = sqlite3.Row


def db_exec(sql, params=(), fetch=False):
    with DB_LOCK:
        cur = DB.execute(sql, params)
        if fetch:
            return cur.fetchall()
        DB.commit()
        return cur.lastrowid


def init_db():
    db_exec("CREATE TABLE IF NOT EXISTS jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, status TEXT, total INTEGER, done INTEGER, created_at REAL, finished_at REAL)")
    db_exec("CREATE TABLE IF NOT EXISTS results (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER, email TEXT, status TEXT, reason TEXT, checked_at REAL)")
    db_exec("CREATE TABLE IF NOT EXISTS claimed (email TEXT PRIMARY KEY, chat_id INTEGER, claimed_at REAL, verified INTEGER DEFAULT 0)")
    db_exec("CREATE TABLE IF NOT EXISTS users (chat_id INTEGER PRIMARY KEY, username TEXT, first_seen REAL, total_jobs INTEGER DEFAULT 0, total_checks INTEGER DEFAULT 0)")
    db_exec("CREATE TABLE IF NOT EXISTS usage (chat_id INTEGER, date TEXT, checks_done INTEGER DEFAULT 0, PRIMARY KEY (chat_id, date))")
    db_exec("CREATE TABLE IF NOT EXISTS abuse (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, event TEXT, created_at REAL)")
    db_exec("CREATE TABLE IF NOT EXISTS watches (chat_id INTEGER, email TEXT, added_at REAL, last_checked REAL, next_check REAL, PRIMARY KEY (chat_id, email))")
    db_exec("CREATE TABLE IF NOT EXISTS allowed (chat_id INTEGER PRIMARY KEY, added_at REAL)")
    db_exec("CREATE TABLE IF NOT EXISTS banned (chat_id INTEGER PRIMARY KEY, banned_until REAL, created_at REAL)")


def log(msg):
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] [{BRAND}] {msg}"
    print(line)
    with LOG_LOCK:
        try:
            if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 5 * 1024 * 1024:
                if os.path.exists(LOG_PATH + ".old"):
                    os.remove(LOG_PATH + ".old")
                os.rename(LOG_PATH, LOG_PATH + ".old")
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass


def set_error(msg):
    LAST_ERROR["t"] = time.time()
    LAST_ERROR["msg"] = str(msg)[:200]
    # ================= TELEGRAM HELPERS =================

def tg_call(method, **params):
    for attempt in range(3):
        try:
            r = requests.post(f"{API}/{method}", data=params, timeout=60)
            data = r.json()
        except Exception:
            if attempt == 2:
                return None
            time.sleep(2)
            continue
        if data.get("error_code") == 429 and data.get("parameters", {}).get("retry_after"):
            time.sleep(data["parameters"]["retry_after"] + 1)
            continue
        if data.get("ok"):
            return data.get("result")
        return None
    return None


def send_message(chat_id, text, keyboard=None, parse_mode="HTML"):
    if len(text) > 4000:
        text = text[:4000] + "\n... (truncated)"
    params = {"chat_id": chat_id, "text": text}
    if keyboard:
        params["reply_markup"] = json.dumps(keyboard)
    if parse_mode:
        params["parse_mode"] = parse_mode
    res = tg_call("sendMessage", **params)
    if isinstance(res, dict):
        return res.get("message_id")
    return None


def edit_message(chat_id, message_id, text, keyboard=None, parse_mode="HTML"):
    if len(text) > 4000:
        text = text[:4000] + "\n... (truncated)"
    params = {"chat_id": chat_id, "message_id": message_id, "text": text}
    if keyboard:
        params["reply_markup"] = json.dumps(keyboard)
    if parse_mode:
        params["parse_mode"] = parse_mode
    return tg_call("editMessageText", **params)


def answer_callback(cb_id, text=""):
    tg_call("answerCallbackQuery", callback_query_id=cb_id, text=text[:200])


def delete_message(chat_id, message_id):
    tg_call("deleteMessage", chat_id=chat_id, message_id=message_id)


def send_document(chat_id, filename, content_bytes, caption=None):
    try:
        data = {"chat_id": chat_id}
        if caption:
            data["caption"] = caption
        requests.post(f"{API}/sendDocument", data=data, files={"document": (filename, content_bytes)}, timeout=60)
    except Exception:
        pass


def get_updates():
    global LAST_UPDATE_ID
    try:
        r = requests.get(f"{API}/getUpdates", params={"offset": LAST_UPDATE_ID + 1, "timeout": 30}, timeout=40)
        return r.json().get("result", [])
    except Exception:
        return []


def download_file(file_id):
    try:
        r = requests.get(f"{API}/getFile", params={"file_id": file_id}, timeout=30)
        file_path = r.json()["result"]["file_path"]
        file_url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file_path}"
        return requests.get(file_url, timeout=60).content.decode("utf-8", errors="ignore")
    except Exception:
        return None


def set_commands():
    desc = {
        "check": "Send email list to check",
        "last": "Last job results",
        "stats": "Your stats",
        "history": "Last 10 jobs",
        "claimed": "Your claimed emails",
        "export": "Export CSV",
        "watch": "Watch an email",
        "unwatch": "Remove watch",
        "mywatches": "Your watches",
        "search": "Search an email",
        "generate": "Generate usernames",
        "insights": "Pattern insights",
        "help": "Show help",
    }
    cmds = [{"command": c, "description": d} for c, d in desc.items()]
    tg_call("setMyCommands", commands=json.dumps(cmds))


# ================= SESSION / CAPTCHA / CHECK =================

def make_session():
    s = requests.Session()
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://hi2.in/",
        "Origin": "https://hi2.in",
    })
    try:
        s.get("https://hi2.in/", timeout=8)
    except Exception:
        pass
    return s


def solve_recaptcha(session):
    try:
        anchor_url = (
            f"https://www.google.com/recaptcha/api2/anchor?ar=1&k={RECAPTCHA_SITE_KEY}"
            f"&co=aHR0cHM6Ly9oaTIuaW46NDQz&hl=en&size=invisible"
        )
        r = session.get(anchor_url, timeout=10)
        token = r.text.split('recaptcha-token" value="')[1].split('"')[0]
        payload = {
            "v": "XrIDux0s7SoNe6_IHkjGC92W",
            "reason": "q",
            "c": token,
            "k": RECAPTCHA_SITE_KEY,
            "co": "aHR0cHM6Ly9oaTIuaW46NDQz",
            "hl": "en",
            "size": "invisible",
        }
        r2 = session.post("https://www.google.com/recaptcha/enterprise/reload", data=payload, timeout=10)
        return r2.text.split('resp","')[1].split('"')[0]
    except Exception:
        return None


def classify(resp):
    code = resp.status_code
    try:
        body = (resp.text or "").lower()
    except Exception:
        body = ""
    if code == 200:
        try:
            data = resp.json()
        except Exception:
            if any(w in body for w in ("taken", "exists", "already", "used")):
                return "taken", "exists_text"
            if "invalid" in body or "format" in body:
                return "invalid", "invalid_text"
            return "taken", "no_json_200"
        if data.get("email") and data.get("hash"):
            return "available", "created"
        return "taken", "exists"
    if code == 429 or "rate" in body:
        return "rate_limited", f"http_{code}"
    if code in (403, 503):
        return "blocked", f"http_{code}"
    if any(w in body for w in ("taken", "exists", "already", "used")):
        return "taken", f"http_{code}"
    if "invalid" in body or "format" in body:
        return "invalid", f"http_{code}"
    return "unknown", f"http_{code}"


def check_email(prefix):
    last_reason = "network"
    for _attempt in range(MAX_RETRIES + 1):
        session = make_session()
        captcha = None
        for _c in range(CAPTCHA_RETRIES):
            captcha = solve_recaptcha(session)
            if captcha:
                break
            session = make_session()
            time.sleep(1)
        if not captcha:
            last_reason = "captcha"
            time.sleep(RETRY_DELAY)
            continue
        try:
            resp = session.post(
                CREATE_URL,
                data={"domain": "@hi2.in", "prefix": prefix, "recaptcha": captcha},
                timeout=15,
            )
        except Exception:
            last_reason = "network"
            time.sleep(RETRY_DELAY)
            continue
        status, reason = classify(resp)
        if status in ("available", "taken", "invalid"):
            return prefix, status, reason
        last_reason = reason
        time.sleep(RETRY_DELAY)
    return prefix, "failed", last_reason


def parse_prefixes(text):
    result, seen, skipped = [], set(), 0
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.search(r"([A-Za-z0-9._%+\-]+)@hi2\.in", line, re.IGNORECASE)
        if m:
            prefix = m.group(1).lower()
        elif re.fullmatch(r"[A-Za-z0-9._%+\-]+", line):
            prefix = line.lower()
        else:
            skipped += 1
            continue
        if prefix not in seen:
            seen.add(prefix)
            result.append(prefix)
    return result, skipped


def norm_email(text):
    text = text.strip().lower()
    m = re.search(r"([A-Za-z0-9._%+\-]+)@hi2\.in", text)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9._%+\-]+", text):
        return text
    return None


def today_str():
    return time.strftime("%Y-%m-%d", time.gmtime())


def is_claimed(email):
    rows = db_exec("SELECT email FROM claimed WHERE email=?", (email,), fetch=True)
    return len(rows) > 0


def claim_email(email, chat_id):
    db_exec("INSERT OR IGNORE INTO claimed (email, chat_id, claimed_at, verified) VALUES (?,?,?,0)", (email, chat_id, time.time()))


def record_usage(chat_id):
    db_exec("INSERT INTO usage (chat_id, date, checks_done) VALUES (?,?,1) ON CONFLICT(chat_id, date) DO UPDATE SET checks_done = checks_done + 1", (chat_id, today_str()))


def today_checks(chat_id):
    rows = db_exec("SELECT checks_done FROM usage WHERE chat_id=? AND date=?", (chat_id, today_str()), fetch=True)
    return rows[0]["checks_done"] if rows else 0


def daily_ok(chat_id):
    if chat_id in ADMIN_IDS:
        return True
    return today_checks(chat_id) < DAILY_LIMIT


def touch_user(chat_id, username=""):
    db_exec("INSERT INTO users (chat_id, username, first_seen, total_jobs, total_checks) VALUES (?,?,?,0,0) ON CONFLICT(chat_id) DO NOTHING", (chat_id, username, time.time()))


def is_banned(chat_id):
    if chat_id in ADMIN_IDS:
        return False
    rows = db_exec("SELECT banned_until FROM banned WHERE chat_id=?", (chat_id,), fetch=True)
    if not rows:
        return False
    if rows[0]["banned_until"] > time.time():
        return True
    db_exec("DELETE FROM banned WHERE chat_id=?", (chat_id,))
    return False


def is_allowed(chat_id):
    if chat_id in ADMIN_IDS:
        return True
    rows = db_exec("SELECT chat_id FROM allowed WHERE chat_id=?", (chat_id,), fetch=True)
    return len(rows) > 0


def human(n):
    return f"{int(n):,}"


def human_delta(sec):
    sec = int(sec)
    if sec < 60:
        return f"{sec}s ago"
    if sec < 3600:
        return f"{sec // 60}m ago"
    if sec < 86400:
        return f"{sec // 3600}h ago"
    return f"{sec // 86400}d ago"


def progress_text(job):
    total = len(job["prefixes"])
    done = job["done"]
    pct = int(done / total * 100) if total else 100
    filled = int(done / total * 20) if total else 20
    bar = "█" * filled + "░" * (20 - filled)
    elapsed = time.time() - job["start_time"]
    speed = done / elapsed if elapsed > 0 else 0
    lines = [f"🔍 <b>{BRAND} — Checking emails...</b>", f"{bar} {pct}%", f"📊 {done}/{total} done  ⚡ {speed:.1f}/s"]
    if done < total:
        if speed > 0:
            lines.append(f"⏱ ETA: {int((total - done) / speed)}s remaining")
        else:
            lines.append("⏱ ETA: calculating...")
    lines.append(f"✅ Available: {len(job['available'])}")
    lines.append(f"❌ Taken: {len(job['taken'])}")
    lines.append(f"⚠️ Failed: {len(job['failed'])}")
    return "\n".join(lines)


def progress_keyboard(job):
    return {"inline_keyboard": [[{"text": "⏸ Pause", "callback_data": f"pause_{job['id']}"}, {"text": "🛑 Cancel", "callback_data": f"cancel_{job['id']}"}]]}


def paused_keyboard(job):
    return {"inline_keyboard": [[{"text": "▶️ Resume", "callback_data": f"resume_{job['id']}"}, {"text": "🛑 Cancel", "callback_data": f"cancel_{job['id']}"}]]}


def paused_text(job):
    return ("⏸ <b>Job paused</b>\n"
            f"📊 {job['done']}/{len(job['prefixes'])}\n"
            f"✅ Available: {len(job['available'])}\n"
            f"❌ Taken: {len(job['taken'])}\n"
            f"⚠️ Failed: {len(job['failed'])}")


def browser_view(job, page, filt):
    failed_emails = [e for e, _r in job["failed"]]
    counts = {
        "all": job["done"],
        "available": len(job["available"]),
        "taken": len(job["taken"]),
        "failed": len(job["failed"]),
        "claimed": len(job["claimed"]),
    }
    if filt == "available":
        items = list(job["available"])
    elif filt == "taken":
        items = list(job["taken"])
    elif filt == "failed":
        items = failed_emails
    elif filt == "claimed":
        items = list(job["claimed"])
    else:
        items = list(job["available"]) + list(job["taken"]) + failed_emails + list(job["claimed"])
    pages = max(1, (len(items) + 19) // 20)
    page = max(1, min(page, pages))
    chunk = items[(page - 1) * 20: page * 20]
    status_icon = {"completed": "✅", "cancelled": "🛑", "interrupted": "⚠️"}
    header = (f"📋 <b>{BRAND} RESULTS — Job #{job['id']}</b> {status_icon.get(job.get('status', ''), '')}\n"
              f"✅ {len(job['available'])}  ❌ {len(job['taken'])}  ⚠️ {len(job['failed'])}  🔵 {len(job['claimed'])}\n"
              f"⏱ Done in {job.get('elapsed', 0):.1f}s")
    body = "\n".join(chunk) if chunk else "(no items)"
    text = f"{header}\n━━━━━━━━━━━━\n<code>{body}</code>\n\nPage {page}/{pages}"
    filter_row = []
    for key, label in (("all", "All"), ("available", "✅ Avail"), ("taken", "❌ Taken"), ("failed", "⚠️ Fail"), ("claimed", "🔵 Claimed")):
        mark = "● " if filt == key else ""
        filter_row.append({"text": f"{mark}{label} ({counts[key]})", "callback_data": f"page_{job['id']}_{page}_{key}"})
    nav = []
    if page > 1:
        nav.append({"text": "◀ Prev", "callback_data": f"page_{job['id']}_{page - 1}_{filt}"})
    nav.append({"text": f"Page {page}/{pages}", "callback_data": "noop"})
    if page < pages:
        nav.append({"text": "Next ▶", "callback_data": f"page_{job['id']}_{page + 1}_{filt}"})
    kb = {"inline_keyboard": [
        filter_row,
        nav,
        [{"text": "📋 Copy Available", "callback_data": f"copy_avail_{job['id']}"}, {"text": "📄 TXT Available", "callback_data": f"txt_avail_{job['id']}"}],
        [{"text": "📋 Copy Taken", "callback_data": f"copy_taken_{job['id']}"}, {"text": "📄 CSV All Results", "callback_data": f"csv_all_{job['id']}"}],
        [{"text": "🔄 Check Again", "callback_data": f"again_{job['id']}"}, {"text": "📊 Job Stats", "callback_data": f"jobstats_{job['id']}"}],
        [{"text": "📥 Download All ZIP", "callback_data": f"zip_all_{job['id']}"}, {"text": "🗑 Delete", "callback_data": f"del_{job['id']}"}],
    ]}
    return text, kb


def render_browser(job, page, filt, edit=False):
    text, kb = browser_view(job, page, filt)
    if edit and job.get("message_id"):
        edit_message(job["chat_id"], job["message_id"], text, keyboard=kb)
    else:
        mid = send_message(job["chat_id"], text, keyboard=kb)
        if mid:
            job["message_id"] = mid


def create_job(chat_id, prefixes, source="list"):
    job_id = db_exec("INSERT INTO jobs (chat_id, status, total, done, created_at) VALUES (?,?,?,?,?)", (chat_id, "queued", len(prefixes), 0, time.time()))
    job = {
        "id": job_id, "chat_id": chat_id, "prefixes": list(prefixes), "status": "queued",
        "source": source, "workers": WORKERS_START, "paused": False, "cancelled": False,
        "message_id": None, "available": [], "taken": [], "failed": [], "claimed": [],
        "done": 0, "start_time": None, "elapsed": 0.0, "rate_window": deque(maxlen=10),
    }
    JOBS_MEM[job_id] = job
    return job


def submit_job(chat_id, prefixes, source="list"):
    now = time.time()
    times = [t for t in JOB_SUBMIT_TIMES.get(chat_id, []) if now - t < 60]
    times.append(now)
    JOB_SUBMIT_TIMES[chat_id] = times
    if len(times) >= 5 and chat_id not in ADMIN_IDS:
        db_exec("INSERT INTO banned (chat_id, banned_until, created_at) VALUES (?,?,?) ON CONFLICT(chat_id) DO UPDATE SET banned_until=?", (chat_id, now + 300, now, now + 300))
        db_exec("INSERT INTO abuse (chat_id, event, created_at) VALUES (?,?,?)", (chat_id, "5+ jobs in 1 min, temp ban 5m", now))
        log(f"abuse temp-ban chat_id={chat_id}")
        send_message(chat_id, "⚠️ <b>Too many requests.</b> Try again in 5 minutes.")
        return
    if not daily_ok(chat_id):
        send_message(chat_id, f"📊 <b>Daily limit reached ({DAILY_LIMIT}/{DAILY_LIMIT}).</b> Resets at midnight UTC.")
        return
    job = create_job(chat_id, prefixes, source)
    with JOB_LOCK:
        JOB_QUEUE.append(job)
        cur = CURRENT_JOB[0]
        pos = len(JOB_QUEUE) if cur else 0
    if pos == 0:
        send_message(chat_id, f"🚀 <b>Job #{job['id']} queued — starting...</b>")
    else:
        send_message(chat_id, f"📥 Aapki list queue me hai (position #{pos}). Aapko notify karenge.\nJob #{job['id']} · {len(prefixes)} emails")
    log(f"job {job['id']} queued by {chat_id} ({len(prefixes)} items, source={source})")
    return job
    # ================= JOB RUNNER =================

def run_job(job):
    job["status"] = "running"
    db_exec("UPDATE jobs SET status='running' WHERE id=?", (job["id"],))
    chat_id = job["chat_id"]
    total = len(job["prefixes"])
    mid = send_message(chat_id, f"🔍 <b>{BRAND} — Job starting...</b>", keyboard=progress_keyboard(job))
    if mid:
        job["message_id"] = mid
    job["start_time"] = time.time()
    last_edit = 0
    captcha_streak = 0
    reduced2 = False
    paused60 = False
    executor = ThreadPoolExecutor(max_workers=WORKERS_START)
    pending = set()
    submitted = 0
    try:
        while submitted < total or pending:
            while job["paused"] and not job["cancelled"]:
                if job.get("message_id"):
                    edit_message(chat_id, job["message_id"], paused_text(job), keyboard=paused_keyboard(job))
                time.sleep(1)
            if job["cancelled"]:
                for f in pending:
                    f.cancel()
                break
            if not daily_ok(chat_id):
                send_message(chat_id, f"📊 <b>Daily limit reached ({DAILY_LIMIT}/{DAILY_LIMIT}).</b> Resets at midnight UTC.")
                log(f"job {job['id']}: daily limit hit, cancelling")
                job["cancelled"] = True
                for f in pending:
                    f.cancel()
                break
            while submitted < total and len(pending) < job["workers"] * 2 and not job["paused"] and not job["cancelled"]:
                prefix = job["prefixes"][submitted]
                submitted += 1
                email = prefix + "@hi2.in"
                if is_claimed(email):
                    job["claimed"].append(email)
                    job["done"] += 1
                    continue
                pending.add(executor.submit(check_email, prefix))
            if not pending:
                continue
            done_futs, pending = wait(pending, timeout=0.5, return_when=FIRST_COMPLETED)
            for fut in done_futs:
                try:
                    prefix, status, reason = fut.result()
                except Exception as e:
                    set_error(str(e))
                    prefix, status, reason = "?", "failed", "exception"
                email = prefix + "@hi2.in" if prefix != "?" else "unknown"
                job["done"] += 1
                record_usage(chat_id)
                db_exec("INSERT INTO results (job_id, email, status, reason, checked_at) VALUES (?,?,?,?,?)", (job["id"], email, status, reason, time.time()))
                db_exec("UPDATE users SET total_checks = total_checks + 1 WHERE chat_id=?", (chat_id,))
                if status == "available":
                    job["available"].append(email)
                    claim_email(email, chat_id)
                    captcha_streak = 0
                    job["rate_window"].append(0)
                elif status == "taken":
                    job["taken"].append(email)
                    captcha_streak = 0
                    job["rate_window"].append(0)
                elif status == "invalid":
                    job["failed"].append((email, "invalid"))
                    captcha_streak = 0
                    job["rate_window"].append(0)
                else:
                    job["failed"].append((email, reason))
                    if reason == "captcha":
                        captcha_streak += 1
                    else:
                        captcha_streak = 0
                    if status in ("rate_limited", "blocked"):
                        job["rate_window"].append(1)
                    else:
                        job["rate_window"].append(0)
                if captcha_streak == 5:
                    send_message(chat_id, "⚠️ <b>Captcha service struggling...</b>\n⏸ Pausing 30s, then resuming.")
                    log(f"job {job['id']}: 5 consecutive captcha fails, pause 30s")
                    time.sleep(30)
                elif captcha_streak >= 10:
                    send_message(chat_id, "🛑 <b>Job aborted:</b> captcha service may be down. Please try again later.")
                    log(f"job {job['id']}: aborted, captcha down")
                    job["cancelled"] = True
                    for f in pending:
                        f.cancel()
                    break
                hits = sum(job["rate_window"])
                if len(job["rate_window"]) >= 10 and hits >= 5 and not paused60:
                    paused60 = True
                    job["workers"] = WORKERS_MIN
                    send_message(chat_id, "⚠️ <b>Heavy rate limiting detected!</b>\n⏸ Pausing 60s, then continuing with 1 worker.")
                    log(f"job {job['id']}: heavy rate limit, pause 60s, workers=1")
                    time.sleep(60)
                elif len(job["rate_window"]) >= 10 and hits >= 3 and not reduced2 and not paused60:
                    reduced2 = True
                    job["workers"] = 2
                    send_message(chat_id, "⚠️ <b>Rate limits detected.</b> Reducing speed to 2 workers.")
                    log(f"job {job['id']}: rate limit, workers=2")
            now = time.time()
            if (now - last_edit >= PROGRESS_INTERVAL or job["done"] == total) and job.get("message_id"):
                last_edit = now
                edit_message(chat_id, job["message_id"], progress_text(job), keyboard=progress_keyboard(job))
    except Exception as e:
        set_error(str(e))
        log(f"job {job['id']} error: {e}")
    job["elapsed"] = time.time() - job["start_time"]
    try:
        executor.shutdown(wait=False)
    except Exception:
        pass
    job["status"] = "cancelled" if job["cancelled"] else "completed"
    db_exec("UPDATE jobs SET status=?, done=?, finished_at=? WHERE id=?", (job["status"], job["done"], time.time(), job["id"]))
    db_exec("UPDATE users SET total_jobs = total_jobs + 1 WHERE chat_id=?", (chat_id,))
    log(f"job {job['id']} {job['status']}: done={job['done']}/{total} avail={len(job['available'])} taken={len(job['taken'])} failed={len(job['failed'])} in {job['elapsed']:.1f}s")
    render_browser(job, 1, "all", edit=True)
    if job["status"] == "completed" and job["available"]:
        for email in job["available"]:
            t = threading.Timer(300, verify_claim, args=(chat_id, email))
            t.daemon = True
            t.start()
    if job.get("source") == "recheck_taken" and job["taken"]:
        threading.Thread(target=suggest_similar, args=(chat_id, job["taken"]), daemon=True).start()


def verify_claim(chat_id, email):
    if STOP_EVENT.is_set():
        return
    prefix = email.split("@")[0]
    try:
        _p, status, _r = check_email(prefix)
    except Exception:
        return
    if status == "available":
        send_message(chat_id, f"⚠️ <b>Verification failed:</b> <code>{email}</code> could not be verified. It may not be registered.")
        log("verify failed for one claimed email")
    else:
        db_exec("UPDATE claimed SET verified=1 WHERE email=?", (email,))


def suggest_similar(chat_id, taken_emails):
    suggestions = []
    for email in taken_emails[:8]:
        prefix = email.split("@")[0]
        for variant in (prefix + "1", prefix + "_", prefix + "x", "x" + prefix):
            if len(variant) > 30:
                continue
            try:
                _p, status, _r = check_email(variant)
            except Exception:
                continue
            if status == "available":
                suggestions.append(variant + "@hi2.in")
                claim_email(variant + "@hi2.in", chat_id)
            time.sleep(1)
    if suggestions:
        send_message(chat_id, "💡 <b>Similar available usernames:</b>\n<code>" + "\n".join(suggestions[:20]) + "</code>")
    else:
        send_message(chat_id, "💡 No close available matches found for taken names.")


def queue_worker():
    while not STOP_EVENT.is_set():
        job = None
        with JOB_LOCK:
            if CURRENT_JOB[0] is None and JOB_QUEUE:
                job = JOB_QUEUE.pop(0)
                CURRENT_JOB[0] = job
        if job:
            try:
                run_job(job)
            except Exception as e:
                set_error(str(e))
                log(f"job {job['id']} crash: {e}")
            with JOB_LOCK:
                CURRENT_JOB[0] = None
            with JOB_LOCK:
                for i, item in enumerate(JOB_QUEUE[:3]):
                    send_message(item["chat_id"], f"📥 Queue update: aapki position #{i + 1} hai.")
        else:
            STOP_EVENT.wait(1)


def load_job(job_id):
    rows = db_exec("SELECT * FROM jobs WHERE id=?", (job_id,), fetch=True)
    if not rows:
        return None
    row = rows[0]
    if job_id in JOBS_MEM:
        job = JOBS_MEM[job_id]
        job["status"] = row["status"]
        return job
    job = {
        "id": job_id, "chat_id": row["chat_id"], "status": row["status"],
        "available": [], "taken": [], "failed": [], "claimed": [],
        "done": row["done"], "message_id": None, "source": "list",
        "elapsed": (row["finished_at"] or time.time()) - row["created_at"], "prefixes": [],
    }
    for r in db_exec("SELECT * FROM results WHERE job_id=? ORDER BY id", (job_id,), fetch=True):
        if r["status"] == "available":
            job["available"].append(r["email"])
        elif r["status"] == "taken":
            job["taken"].append(r["email"])
        else:
            job["failed"].append((r["email"], r["reason"]))
    JOBS_MEM[job_id] = job
    return job


def process_list(chat_id, text):
    prefixes, skipped = parse_prefixes(text)
    if skipped:
        send_message(chat_id, f"⚠️ <b>{skipped}</b> invalid line(s) skipped.")
    if not prefixes:
        send_message(chat_id, "❌ No valid hi2.in emails found.\nFormat: <code>name@hi2.in</code> or just <code>name</code> (one per line).")
        return
    if len(prefixes) > LARGE_LIST_THRESHOLD:
        est = len(prefixes) / 2.0 / 60
        USER_STATE[chat_id] = {"pending": prefixes, "kind": "biglist"}
        send_message(
            chat_id,
            f"📋 <b>{BRAND} — {len(prefixes)} emails detected.</b> This will take ~{est:.0f} min. Continue?",
            keyboard={"inline_keyboard": [[{"text": "✅ Yes", "callback_data": "biglist_yes"}, {"text": "❌ Cancel", "callback_data": "biglist_no"}]]},
        )
        return
    submit_job(chat_id, prefixes)


def handle_document(chat_id, doc):
    fname = doc.get("file_name", "")
    if not fname.lower().endswith(".txt"):
        send_message(chat_id, "❌ Please send a .txt file.")
        return
    content = download_file(doc["file_id"])
    if content is None:
        send_message(chat_id, "❌ Could not download the file.")
        return
    process_list(chat_id, content)


# ================= USER COMMANDS =================

def cmd_start(chat_id, arg, username):
    set_commands()
    kb = {"inline_keyboard": [[{"text": "📖 Examples", "callback_data": "examples"}, {"text": "📊 My Stats", "callback_data": "mystats"}, {"text": "⚙️ Help", "callback_data": "helpbtn"}]]}
    send_message(
        chat_id,
        f"🤖 <b>{BRAND} Email Checker Bot</b>\n\n"
        "📌 <b>How to use:</b>\n"
        "• Send a <code>.txt</code> file with emails\n"
        "• Or paste emails directly (one per line)\n"
        "• Format: <code>name@hi2.in</code> or just <code>name</code>\n\n"
        "✨ <b>Features:</b>\n"
        "• ⚡ Parallel checking with live progress + ETA\n"
        "• ✅ / ❌ / ⚠️ accurate results (errors never marked taken)\n"
        "• 🔵 Auto-claim available emails\n"
        "• 📄 TXT / CSV / ZIP exports\n"
        "• 👀 Watch emails, get notified when free\n"
        "• 📊 Stats, insights & history\n\n"
        f"👑 Owner: @{OWNER_USERNAME}\n"
        "Use /help for full command list.",
        keyboard=kb,
    )


def cmd_check(chat_id, arg, username):
    send_message(chat_id, f"📩 <b>{BRAND}</b> — Send a .txt file or paste emails (one per line).\nExample: <code>pmdpd@hi2.in</code>")


def build_stats_text(chat_id):
    row = db_exec("SELECT COUNT(*) AS c, SUM(CASE WHEN status='available' THEN 1 ELSE 0 END) AS a, SUM(CASE WHEN status='taken' THEN 1 ELSE 0 END) AS t, SUM(CASE WHEN status NOT IN ('available','taken') THEN 1 ELSE 0 END) AS f FROM results WHERE job_id IN (SELECT id FROM jobs WHERE chat_id=?)", (chat_id,), fetch=True)[0]
    total = row["c"] or 0
    avail = row["a"] or 0
    taken = row["t"] or 0
    failed = row["f"] or 0
    pct = lambda x: (x / total * 100) if total else 0
    today = today_checks(chat_id)
    d = datetime.datetime.utcnow().date()
    week_start = (d - datetime.timedelta(days=d.weekday())).isoformat()
    week = db_exec("SELECT SUM(checks_done) AS s FROM usage WHERE chat_id=? AND date>=?", (chat_id, week_start), fetch=True)[0]["s"] or 0
    speeds = db_exec("SELECT done, (finished_at - created_at) AS dur FROM jobs WHERE chat_id=? AND done>0 AND finished_at IS NOT NULL AND finished_at>created_at", (chat_id,), fetch=True)
    if speeds:
        done_sum = sum(r["done"] for r in speeds)
        dur_sum = sum(r["dur"] for r in speeds)
        avg_speed = done_sum / dur_sum if dur_sum > 0 else 0
    else:
        avg_speed = 0
    success = (avail + taken) / total * 100 if total else 0
    remaining = max(0, DAILY_LIMIT - today) if chat_id not in ADMIN_IDS else "∞"
    return (
        f"📊 <b>{BRAND} — YOUR STATS</b>\n"
        "━━━━━━━━━━━━━━\n"
        f"Total checks: {human(total)}\n"
        f"Available: {human(avail)} ({pct(avail):.1f}%)\n"
        f"Taken: {human(taken)} ({pct(taken):.1f}%)\n"
        f"Failed: {human(failed)} ({pct(failed):.1f}%)\n"
        "━━━━━━━━━━━━━━\n"
        f"Today: {human(today)} checks\n"
        f"This week: {human(week)} checks\n"
        f"Avg speed: {avg_speed:.1f}/s\n"
        f"Success rate: {success:.1f}%\n"
        f"Remaining today: {remaining}"
    )


def cmd_stats(chat_id, arg, username):
    kb = {"inline_keyboard": [[{"text": "📈 Detailed Breakdown", "callback_data": "breakdown"}]]}
    send_message(chat_id, build_stats_text(chat_id), keyboard=kb)


def cmd_analytics(chat_id, arg, username):
    if chat_id in ADMIN_IDS:
        row = db_exec("SELECT COUNT(*) AS c, COUNT(DISTINCT chat_id) AS u FROM jobs", (), fetch=True)[0]
        res = db_exec("SELECT COUNT(*) AS c FROM results", (), fetch=True)[0]["c"]
        send_message(
            chat_id,
            f"📈 <b>{BRAND} GLOBAL ANALYTICS</b>\n"
            "━━━━━━━━━━━━━━\n"
            f"Total jobs: {human(row['c'])}\n"
            f"Total users: {human(row['u'])}\n"
            f"Total checks: {human(res)}\n"
            f"Queue now: {len(JOB_QUEUE)}\n"
            f"Active: {'1' if CURRENT_JOB[0] else '0'}",
        )
    else:
        cmd_stats(chat_id, arg, username)


def breakdown_text(chat_id):
    rows = db_exec("SELECT date, checks_done FROM usage WHERE chat_id=? ORDER BY date DESC LIMIT 7", (chat_id,), fetch=True)
    lines = [f"📈 <b>{BRAND} — PER-DAY BREAKDOWN</b>", "━━━━━━━━━━━━━━"]
    for r in rows:
        lines.append(f"{r['date']}: {human(r['checks_done'])} checks")
    if len(lines) == 2:
        lines.append("No data yet.")
    return "\n".join(lines)


def cmd_last(chat_id, arg, username):
    rows = db_exec("SELECT id FROM jobs WHERE chat_id=? ORDER BY id DESC LIMIT 1", (chat_id,), fetch=True)
    if not rows:
        send_message(chat_id, "📭 No jobs yet. Send a list to check!")
        return
    job = load_job(rows[0]["id"])
    render_browser(job, 1, "all")


def cmd_history(chat_id, arg, username):
    rows = db_exec("SELECT * FROM jobs WHERE chat_id=? ORDER BY id DESC LIMIT 10", (chat_id,), fetch=True)
    if not rows:
        send_message(chat_id, "📭 No jobs yet.")
        return
    lines = [f"📜 <b>{BRAND} — YOUR LAST 10 JOBS</b>", "━━━━━━━━━━━━━━", "#ID | Date | Total | ✅ | ❌ | ⚠️ | Status"]
    kb_rows = []
    for r in rows:
        stats = db_exec("SELECT SUM(CASE WHEN status='available' THEN 1 ELSE 0 END) AS a, SUM(CASE WHEN status='taken' THEN 1 ELSE 0 END) AS t, SUM(CASE WHEN status NOT IN ('available','taken') THEN 1 ELSE 0 END) AS f FROM results WHERE job_id=?", (r["id"],), fetch=True)[0]
        date = time.strftime("%Y-%m-%d", time.localtime(r["created_at"]))
        a, t, f = stats["a"] or 0, stats["t"] or 0, stats["f"] or 0
        lines.append(f"#{r['id']} | {date} | {r['total']} | {a} | {t} | {f} | {r['status']}")
        kb_rows.append([{"text": f"📋 Job #{r['id']} · {r['total']} · ✅{a} ❌{t} ⚠️{f}", "callback_data": f"openjob_{r['id']}"}])
    send_message(chat_id, "\n".join(lines), keyboard={"inline_keyboard": kb_rows})
    # ================= REMAINING USER COMMANDS =================

def cmd_claimed(chat_id, arg, username):
    rows = db_exec("SELECT email, claimed_at FROM claimed WHERE chat_id=? ORDER BY claimed_at DESC", (chat_id,), fetch=True)
    if not rows:
        send_message(chat_id, "🔵 No claimed emails yet.")
        return
    emails = [r["email"] for r in rows]
    pages = (len(emails) + 19) // 20
    chunk = emails[:20]
    text = (f"🔵 <b>{BRAND} — YOUR CLAIMED EMAILS ({len(emails)})</b>\n<code>" + "\n".join(chunk) + "</code>"
            + (f"\n\nPage 1/{pages}" if pages > 1 else ""))
    kb = {"inline_keyboard": [
        [{"text": "📥 Download Claimed TXT", "callback_data": "claimed_txt"}],
        [{"text": "🗑 Clear My Claims", "callback_data": "clearclaims_go"}],
    ]}
    if pages > 1:
        kb["inline_keyboard"].insert(0, [{"text": "◀ Prev", "callback_data": "claimedpage_1"}, {"text": f"Page 1/{pages}", "callback_data": "noop"}, {"text": "Next ▶", "callback_data": "claimedpage_2"}])
    send_message(chat_id, text, keyboard=kb)


def cmd_export(chat_id, arg, username):
    rows = db_exec("SELECT r.checked_at, r.email, r.status, r.reason, r.job_id FROM results r JOIN jobs j ON r.job_id = j.id WHERE j.chat_id=? ORDER BY r.id", (chat_id,), fetch=True)
    if not rows:
        send_message(chat_id, "📭 No results to export.")
        return
    lines = ["timestamp,email,status,reason,job_id"]
    for r in rows:
        lines.append(f"{int(r['checked_at'])},{r['email']},{r['status']},{r['reason']},{r['job_id']}")
    send_document(chat_id, f"{BRAND.replace(' ', '_')}_results.csv", "\n".join(lines).encode("utf-8"), caption=f"📄 {BRAND} — your full export")


def last_job_id(chat_id):
    rows = db_exec("SELECT id FROM jobs WHERE chat_id=? ORDER BY id DESC LIMIT 1", (chat_id,), fetch=True)
    return rows[0]["id"] if rows else None


def cmd_retry_failed(chat_id, arg, username):
    jid = last_job_id(chat_id)
    if not jid:
        send_message(chat_id, "📭 No previous job.")
        return
    rows = db_exec("SELECT email FROM results WHERE job_id=? AND status NOT IN ('available','taken')", (jid,), fetch=True)
    if not rows:
        send_message(chat_id, "✅ No failed emails in last job.")
        return
    prefixes = [r["email"].split("@")[0] for r in rows]
    submit_job(chat_id, prefixes, source="retry_failed")


def cmd_recheck_taken(chat_id, arg, username):
    jid = last_job_id(chat_id)
    if not jid:
        send_message(chat_id, "📭 No previous job.")
        return
    rows = db_exec("SELECT email FROM results WHERE job_id=? AND status='taken'", (jid,), fetch=True)
    if not rows:
        send_message(chat_id, "✅ No taken emails in last job.")
        return
    prefixes = [r["email"].split("@")[0] for r in rows]
    USER_STATE[chat_id] = {"pending": prefixes, "kind": "recheck"}
    send_message(
        chat_id,
        f"🔄 <b>{BRAND}</b> — <b>{len(prefixes)} taken emails</b> will be re-checked.\n⚠️ This will consume checks. Continue?",
        keyboard={"inline_keyboard": [[{"text": "✅ Yes", "callback_data": "recheck_yes"}, {"text": "❌ No", "callback_data": "recheck_no"}]]},
    )


def cmd_search(chat_id, arg, username):
    prefix = norm_email(arg)
    if not prefix:
        send_message(chat_id, "❌ Usage: <code>/search name@hi2.in</code>")
        return
    email = prefix + "@hi2.in"
    rows = db_exec("SELECT r.job_id, r.status, r.checked_at FROM results r JOIN jobs j ON r.job_id=j.id WHERE j.chat_id=? AND r.email=? ORDER BY r.checked_at DESC LIMIT 5", (chat_id, email), fetch=True)
    claimed = is_claimed(email)
    lines = [f"🔎 <b>{BRAND} SEARCH: {email}</b>", "━━━━━━━━━━━━━━"]
    if claimed:
        crows = db_exec("SELECT claimed_at FROM claimed WHERE email=?", (email,), fetch=True)
        lines.append("🔵 Claimed by you on " + time.strftime("%Y-%m-%d %H:%M", time.localtime(crows[0]["claimed_at"])))
    if rows:
        for r in rows:
            icon = {"available": "✅", "taken": "❌"}.get(r["status"], "⚠️")
            lines.append(f"{icon} Job #{r['job_id']} · {r['status']} · {time.strftime('%Y-%m-%d %H:%M', time.localtime(r['checked_at']))}")
    else:
        lines.append("Never checked before." if not claimed else "")
    send_message(chat_id, "\n".join(lines))


def cmd_generate(chat_id, arg, username):
    try:
        count = int(arg.strip())
    except Exception:
        count = 10
    count = max(1, min(50, count))
    prefixes = []
    chars = string.ascii_lowercase + string.digits
    while len(prefixes) < count:
        n = random.randint(3, 10)
        p = "".join(random.choice(chars) for _ in range(n))
        if p not in prefixes:
            prefixes.append(p)
    send_message(chat_id, f"🎲 <b>{BRAND}</b> — Generated <b>{count}</b> random usernames — checking now...")
    submit_job(chat_id, prefixes, source="generate")


def cmd_watch(chat_id, arg, username):
    prefix = norm_email(arg)
    if not prefix:
        send_message(chat_id, "❌ Usage: <code>/watch name@hi2.in</code>")
        return
    email = prefix + "@hi2.in"
    count = db_exec("SELECT COUNT(*) AS c FROM watches WHERE chat_id=?", (chat_id,), fetch=True)[0]["c"]
    if count >= MAX_WATCHES_PER_USER:
        send_message(chat_id, f"⚠️ Max {MAX_WATCHES_PER_USER} watches allowed. Remove one with /unwatch.")
        return
    if is_claimed(email):
        send_message(chat_id, f"🔵 <code>{email}</code> is already claimed by you.")
        return
    db_exec("INSERT INTO watches (chat_id, email, added_at, last_checked, next_check) VALUES (?,?,?,?,?) ON CONFLICT(chat_id, email) DO UPDATE SET next_check=?", (chat_id, email, time.time(), 0, time.time() + 10, time.time() + 10))
    send_message(chat_id, f"👀 <b>{BRAND} — Watching:</b> <code>{email}</code>\n🔔 You'll be notified when it's available (auto-claim on).\nNext check: ~30s")


def cmd_unwatch(chat_id, arg, username):
    prefix = norm_email(arg)
    if not prefix:
        send_message(chat_id, "❌ Usage: <code>/unwatch name@hi2.in</code>")
        return
    email = prefix + "@hi2.in"
    cur = db_exec("DELETE FROM watches WHERE chat_id=? AND email=?", (chat_id, email))
    if cur:
        send_message(chat_id, f"✅ Removed watch: <code>{email}</code>")
    else:
        send_message(chat_id, f"📭 Not watching <code>{email}</code>.")


def cmd_mywatches(chat_id, arg, username):
    rows = db_exec("SELECT * FROM watches WHERE chat_id=? ORDER BY next_check", (chat_id,), fetch=True)
    if not rows:
        send_message(chat_id, "👀 No active watches.")
        return
    lines = [f"👀 <b>{BRAND} — YOUR WATCHES</b>", "━━━━━━━━━━━━━━"]
    for r in rows:
        nxt = r["next_check"] - time.time()
        lines.append(f"• <code>{r['email']}</code> — next check in {max(0, int(nxt))}s")
    send_message(chat_id, "\n".join(lines))


def cmd_insights(chat_id, arg, username):
    rows = db_exec("SELECT email, status, checked_at FROM results WHERE job_id IN (SELECT id FROM jobs WHERE chat_id=?)", (chat_id,), fetch=True)
    if len(rows) < 10:
        send_message(chat_id, "💡 Not enough data yet. Run more checks (10+ emails)!")
        return
    by_len = {}
    by_hour = {}
    taken_count = {}
    for r in rows:
        plen = len(r["email"]) - 7
        hour = time.strftime("%H", time.gmtime(r["checked_at"]))
        ok = 1 if r["status"] == "available" else 0
        by_len.setdefault(plen, [0, 0])
        by_len[plen][0] += ok
        by_len[plen][1] += 1
        by_hour.setdefault(hour, [0, 0])
        by_hour[hour][0] += ok
        by_hour[hour][1] += 1
        if r["status"] == "taken":
            taken_count[r["email"]] = taken_count.get(r["email"], 0) + 1
    best_len = max(by_len.items(), key=lambda kv: kv[1][0] / kv[1][1])
    best_hour = max(by_hour.items(), key=lambda kv: kv[1][0] / kv[1][1])
    top_taken = sorted(taken_count.items(), key=lambda kv: kv[1], reverse=True)[:5]
    speeds = db_exec("SELECT done, (finished_at - created_at) AS dur FROM jobs WHERE chat_id=? AND done>0 AND finished_at IS NOT NULL AND finished_at>created_at", (chat_id,), fetch=True)
    avg_resp = (sum(r["dur"] for r in speeds) / sum(r["done"] for r in speeds)) if speeds else 0
    lines = [f"💡 <b>{BRAND} — YOUR INSIGHTS</b>", "━━━━━━━━━━━━━━"]
    lines.append(f"📏 Best prefix length: <b>{best_len[0]} chars</b> ({best_len[1][0] / best_len[1][1] * 100:.1f}% available)")
    lines.append(f"🕐 Best hour (UTC): <b>{best_hour[0]}:00</b> ({best_hour[1][0] / best_hour[1][1] * 100:.1f}% available)")
    lines.append("🔥 Top taken prefixes:")
    for email, cnt in top_taken:
        lines.append(f"  • {email} (x{cnt})")
    lines.append(f"⏱ Avg response time: {avg_resp:.2f}s")
    send_message(chat_id, "\n".join(lines))


def cmd_help(chat_id, arg, username):
    send_message(chat_id, USAGE, parse_mode=None)


# ================= ADMIN COMMANDS =================

def cmd_health(chat_id, arg, username):
    up = time.time() - START_TIME
    days, rem = divmod(int(up), 86400)
    hours, rem2 = divmod(rem, 3600)
    mins = rem2 // 60
    mem = "N/A"
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS"):
                    mem = str(int(line.split()[1]) // 1024) + " MB"
    except Exception:
        pass
    try:
        t0 = time.time()
        requests.get("https://hi2.in/", timeout=5)
        ms = int((time.time() - t0) * 1000)
        reach = f"✅ ({ms} ms)"
    except Exception:
        reach = "❌ (unreachable)"
    last_err = human_delta(time.time() - LAST_ERROR["t"]) if LAST_ERROR["t"] else "none"
    jobs = db_exec("SELECT * FROM jobs ORDER BY id DESC LIMIT 5", (), fetch=True)
    lines = [f"🏥 <b>{BRAND} — BOT HEALTH</b>", "━━━━━━━━━━━━━━",
             f"Uptime: {days}d {hours}h {mins}m",
             f"Memory: {mem}",
             f"Active jobs: {'1' if CURRENT_JOB[0] else '0'}",
             f"Queue length: {len(JOB_QUEUE)}",
             f"Last error: {last_err}",
             f"hi2.in reachable: {reach}",
             "━━━━━━━━━━━━━━", "Recent jobs:"]
    for j in jobs:
        lines.append(f"#{j['id']} · chat {j['chat_id']} · {j['done']}/{j['total']} · {j['status']}")
    send_message(chat_id, "\n".join(lines))


def cmd_broadcast(chat_id, arg, username):
    if not arg.strip():
        send_message(chat_id, "❌ Usage: <code>/broadcast your message</code>")
        return
    rows = db_exec("SELECT chat_id FROM users", (), fetch=True)
    ok, fail = 0, 0
    for r in rows:
        mid = send_message(r["chat_id"], f"📢 <b>{BRAND} Broadcast:</b>\n" + arg.strip())
        if mid:
            ok += 1
        else:
            fail += 1
        time.sleep(0.05)
    send_message(chat_id, f"📢 Broadcast done. ✅ {ok} delivered, ❌ {fail} failed.")
    log(f"broadcast by {chat_id}: ok={ok} fail={fail}")


def cmd_clearcache(chat_id, arg, username):
    send_message(chat_id, "🗑 Clear in-memory caches & vacuum DB?", keyboard={"inline_keyboard": [[{"text": "✅ Confirm", "callback_data": "clearcache_yes"}, {"text": "❌ Cancel", "callback_data": "noop"}]]})


def cmd_approve(chat_id, arg, username):
    try:
        uid = int(arg.strip())
    except Exception:
        send_message(chat_id, "❌ Usage: <code>/approve 123456789</code>")
        return
    db_exec("INSERT OR IGNORE INTO allowed (chat_id, added_at) VALUES (?,?)", (uid, time.time()))
    send_message(chat_id, f"✅ Approved <code>{uid}</code>.")
    log(f"admin {chat_id} approved {uid}")


def cmd_ban(chat_id, arg, username):
    try:
        uid = int(arg.strip())
    except Exception:
        send_message(chat_id, "❌ Usage: <code>/ban 123456789</code>")
        return
    db_exec("DELETE FROM allowed WHERE chat_id=?", (uid,))
    db_exec("INSERT INTO banned (chat_id, banned_until, created_at) VALUES (?,?,?) ON CONFLICT(chat_id) DO UPDATE SET banned_until=?", (uid, time.time() + 10 * 365 * 86400, time.time(), time.time() + 10 * 365 * 86400))
    send_message(chat_id, f"🔨 Banned <code>{uid}</code>.")
    log(f"admin {chat_id} banned {uid}")


def cmd_abuse(chat_id, arg, username):
    rows = db_exec("SELECT * FROM abuse ORDER BY id DESC LIMIT 10", (), fetch=True)
    if not rows:
        send_message(chat_id, "✅ No abuse events recorded.")
        return
    lines = [f"🚨 <b>{BRAND} — RECENT ABUSE EVENTS</b>", "━━━━━━━━━━━━━━"]
    for r in rows:
        lines.append(f"• {time.strftime('%m-%d %H:%M', time.localtime(r['created_at']))} — chat {r['chat_id']} — {r['event']}")
    send_message(chat_id, "\n".join(lines))


def do_backup():
    name = f"{BRAND.replace(' ', '_')}_backup_" + time.strftime("%Y-%m-%d") + ".db"
    try:
        shutil.copyfile(DB_PATH, name)
    except Exception as e:
        set_error(str(e))
        log("backup failed: " + str(e))
        return name, False
    files = sorted(f for f in os.listdir(".") if f.endswith(".db") and "backup_" in f)
    for old in files[:-7]:
        try:
            os.remove(old)
        except Exception:
            pass
    log("backup created: " + name)
    return name, True


def cmd_backup(chat_id, arg, username):
    name, ok = do_backup()
    if ok:
        send_message(chat_id, f"💾 Backup created: <code>{name}</code>")
    else:
        send_message(chat_id, "❌ Backup failed. Check logs.")


def backup_loop():
    while not STOP_EVENT.wait(86400):
        do_backup()


def watch_loop():
    while not STOP_EVENT.is_set():
        try:
            rows = db_exec("SELECT * FROM watches WHERE next_check <= ?", (time.time(),), fetch=True)
            for r in rows:
                if STOP_EVENT.is_set():
                    break
                prefix = r["email"].split("@")[0]
                try:
                    _p, status, _reason = check_email(prefix)
                except Exception as e:
                    set_error(str(e))
                    db_exec("UPDATE watches SET last_checked=?, next_check=? WHERE chat_id=? AND email=?", (time.time(), time.time() + WATCH_INTERVAL_SEC, r["chat_id"], r["email"]))
                    continue
                if status == "available":
                    claim_email(r["email"], r["chat_id"])
                    db_exec("UPDATE claimed SET verified=1 WHERE email=?", (r["email"],))
                    send_message(r["chat_id"], f"🔔 <b>{BRAND} — Watch alert!</b>\n✅ <code>{r['email']}</code> is now AVAILABLE and has been <b>auto-claimed</b> for you!")
                    db_exec("DELETE FROM watches WHERE chat_id=? AND email=?", (r["chat_id"], r["email"]))
                    log(f"watch hit for an email (chat {r['chat_id']})")
                else:
                    db_exec("UPDATE watches SET last_checked=?, next_check=? WHERE chat_id=? AND email=?", (time.time(), time.time() + WATCH_INTERVAL_SEC, r["chat_id"], r["email"]))
                time.sleep(2)
        except Exception as e:
            set_error(str(e))
            log("watch loop error: " + str(e))
        STOP_EVENT.wait(30)


# ================= CALLBACK HANDLER =================

def get_job_for_callback(job_id, chat_id):
    job = load_job(job_id)
    if not job:
        return None
    if job["chat_id"] != chat_id and chat_id not in ADMIN_IDS:
        return None
    return job


def handle_callback(cb):
    chat_id = cb["message"]["chat"]["id"]
    message_id = cb["message"]["message_id"]
    data = cb.get("data", "")
    cb_id = cb["id"]
    parts = data.split("_")
    head = parts[0]

    if head == "noop":
        answer_callback(cb_id)
        return

    if data == "biglist_yes":
        st = USER_STATE.get(chat_id, {})
        prefixes = st.get("pending")
        USER_STATE.pop(chat_id, None)
        answer_callback(cb_id, "Starting...")
        if prefixes:
            submit_job(chat_id, prefixes)
        return
    if data == "biglist_no":
        USER_STATE.pop(chat_id, None)
        answer_callback(cb_id, "Cancelled")
        send_message(chat_id, "❌ Cancelled.")
        return
    if data == "recheck_yes":
        st = USER_STATE.get(chat_id, {})
        prefixes = st.get("pending")
        USER_STATE.pop(chat_id, None)
        answer_callback(cb_id, "Starting...")
        if prefixes:
            submit_job(chat_id, prefixes, source="recheck_taken")
        return
    if data == "recheck_no":
        USER_STATE.pop(chat_id, None)
        answer_callback(cb_id, "Cancelled")
        return
    if data == "breakdown":
        answer_callback(cb_id)
        send_message(chat_id, breakdown_text(chat_id))
        return
    if data == "examples":
        answer_callback(cb_id)
        send_message(chat_id, f"📝 <b>{BRAND} — Example input:</b>\n<code>pmdpd@hi2.in\nsjidk3@hi2.in\ntest123</code>\n\nSend as .txt file or paste directly.")
        return
    if data == "mystats":
        answer_callback(cb_id)
        cmd_stats(chat_id, "", "")
        return
    if data == "helpbtn":
        answer_callback(cb_id)
        send_message(chat_id, USAGE, parse_mode=None)
        return
    if data == "clearcache_yes":
        if chat_id not in ADMIN_IDS:
            answer_callback(cb_id, "Denied")
            return
        JOBS_MEM.clear()
        USER_STATE.clear()
        try:
            db_exec("VACUUM")
        except Exception:
            pass
        log(f"admin {chat_id} cleared cache")
        answer_callback(cb_id, "Cleared")
        send_message(chat_id, "🗑 Cache cleared, DB vacuumed.")
        return
    if data == "claimed_txt":
        rows = db_exec("SELECT email FROM claimed WHERE chat_id=? ORDER BY claimed_at DESC", (chat_id,), fetch=True)
        if not rows:
            answer_callback(cb_id, "No claims")
            return
        answer_callback(cb_id, "Sending...")
        send_document(chat_id, "claimed.txt", "\n".join(r["email"] for r in rows).encode("utf-8"))
        return
    if data == "clearclaims_go":
        db_exec("DELETE FROM claimed WHERE chat_id=?", (chat_id,))
        answer_callback(cb_id, "Claims cleared")
        send_message(chat_id, "🗑 Your claimed list cleared.")
        log(f"chat {chat_id} cleared claims")
        return
    if head == "claimedpage":
        page = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 1
        rows = db_exec("SELECT email FROM claimed WHERE chat_id=? ORDER BY claimed_at DESC", (chat_id,), fetch=True)
        emails = [r["email"] for r in rows]
        pages = max(1, (len(emails) + 19) // 20)
        page = max(1, min(page, pages))
        chunk = emails[(page - 1) * 20: page * 20]
        nav = []
        if page > 1:
            nav.append({"text": "◀ Prev", "callback_data": f"claimedpage_{page - 1}"})
        nav.append({"text": f"Page {page}/{pages}", "callback_data": "noop"})
        if page < pages:
            nav.append({"text": "Next ▶", "callback_data": f"claimedpage_{page + 1}"})
        edit_message(chat_id, message_id, f"🔵 <b>{BRAND} — YOUR CLAIMED EMAILS ({len(emails)})</b>\n<code>" + "\n".join(chunk) + f"</code>\n\nPage {page}/{pages}", keyboard={"inline_keyboard": [nav, [{"text": "📥 Download Claimed TXT", "callback_data": "claimed_txt"}], [{"text": "🗑 Clear My Claims", "callback_data": "clearclaims_go"}]]})
        answer_callback(cb_id)
        return

    job_id = None
    which = None
    if head in ("copy", "txt") and len(parts) >= 3 and parts[2].isdigit():
        which = parts[1]
        job_id = int(parts[2])
    elif len(parts) >= 2 and parts[1].isdigit():
        job_id = int(parts[1])

    if job_id is None:
        answer_callback(cb_id)
        return

    job = get_job_for_callback(job_id, chat_id)
    if not job:
        answer_callback(cb_id, "Not found / denied")
        return

    if head == "pause":
        if job.get("status") == "running":
            job["paused"] = True
            answer_callback(cb_id, "⏸ Paused")
        else:
            answer_callback(cb_id, "Not running")
        return
    if head == "resume":
        job["paused"] = False
        answer_callback(cb_id, "▶️ Resumed")
        return
    if head == "cancel":
        job["cancelled"] = True
        job["paused"] = False
        answer_callback(cb_id, "🛑 Cancelling...")
        return
    if head == "page":
        page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 1
        filt = parts[3] if len(parts) > 3 else "all"
        answer_callback(cb_id)
        text, kb = browser_view(job, page, filt)
        edit_message(chat_id, message_id, text, keyboard=kb)
        return
    if head == "openjob":
        answer_callback(cb_id)
        render_browser(job, 1, "all")
        return
    if head == "copy":
        items = job["available"] if which == "avail" else job["taken"]
        if not items:
            answer_callback(cb_id, "Empty")
            return
        answer_callback(cb_id, f"{len(items)} emails")
        send_message(chat_id, "<code>" + "\n".join(items) + "</code>")
        return
    if head == "txt":
        if which == "avail":
            items = job["available"]
            fname = "available.txt"
        else:
            items = job["taken"]
            fname = "taken.txt"
        if not items:
            answer_callback(cb_id, "Empty")
            return
        answer_callback(cb_id, "Sending...")
        send_document(chat_id, fname, "\n".join(items).encode("utf-8"))
        return
    if head == "csv":
        rows = db_exec("SELECT email, status, reason FROM results WHERE job_id=? ORDER BY id", (job_id,), fetch=True)
        if not rows:
            answer_callback(cb_id, "Empty")
            return
        lines = ["email,status,reason"]
        for r in rows:
            lines.append(f"{r['email']},{r['status']},{r['reason']}")
        answer_callback(cb_id, "Sending...")
        send_document(chat_id, f"job_{job_id}_all.csv", "\n".join(lines).encode("utf-8"))
        return
    if head == "zip":
        answer_callback(cb_id, "Packing...")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("available.txt", "\n".join(job["available"]) or "(none)")
            z.writestr("taken.txt", "\n".join(job["taken"]) or "(none)")
            z.writestr("failed.txt", "\n".join(e for e, _r in job["failed"]) or "(none)")
            z.writestr("claimed.txt", "\n".join(job["claimed"]) or "(none)")
        send_document(chat_id, f"job_{job_id}_results.zip", buf.getvalue())
        return
    if head == "again":
        if job.get("prefixes"):
            prefixes = list(job["prefixes"])
        else:
            rows = db_exec("SELECT email FROM results WHERE job_id=?", (job_id,), fetch=True)
            prefixes = [r["email"].split("@")[0] for r in rows]
        if not prefixes:
            answer_callback(cb_id, "Nothing to re-check")
            return
        answer_callback(cb_id, "Re-running...")
        submit_job(chat_id, prefixes, source="again")
        return
    if head == "jobstats":
        total = job.get("done", 0)
        avail = len(job["available"])
        taken = len(job["taken"])
        failed = len(job["failed"])
        pct = lambda x: (x / total * 100) if total else 0
        answer_callback(cb_id)
        send_message(
            chat_id,
            f"📊 <b>{BRAND} — JOB #{job_id} STATS</b>\n"
            "━━━━━━━━━━━━━━\n"
            f"Status: {job.get('status')}\n"
            f"Total checked: {total}\n"
            f"✅ Available: {avail} ({pct(avail):.1f}%)\n"
            f"❌ Taken: {taken} ({pct(taken):.1f}%)\n"
            f"⚠️ Failed: {failed} ({pct(failed):.1f}%)\n"
            f"🔵 Pre-claimed: {len(job['claimed'])}\n"
            f"⏱ Duration: {job.get('elapsed', 0):.1f}s\n"
            f"⚡ Speed: {(total / job['elapsed'] if job.get('elapsed') else 0):.1f}/s",
        )
        return
    if head == "del":
        answer_callback(cb_id, "Deleted")
        delete_message(chat_id, message_id)
        db_exec("DELETE FROM results WHERE job_id=?", (job_id,))
        db_exec("DELETE FROM jobs WHERE id=?", (job_id,))
        JOBS_MEM.pop(job_id, None)
        log(f"job {job_id} deleted by {chat_id}")
        return
    if head == "resumejob":
        rows = db_exec("SELECT email FROM results WHERE job_id=?", (job_id,), fetch=True)
        prefixes = [r["email"].split("@")[0] for r in rows]
        db_exec("UPDATE jobs SET status='discarded' WHERE id=? AND status='interrupted'", (job_id,))
        answer_callback(cb_id, "Resuming...")
        if prefixes:
            submit_job(chat_id, prefixes, source="resume")
        else:
            send_message(chat_id, "⚠️ Nothing to resume (no emails stored for this job).")
        return
    if head == "discardjob":
        db_exec("UPDATE jobs SET status='discarded' WHERE id=? AND status='interrupted'", (job_id,))
        answer_callback(cb_id, "Discarded")
        send_message(chat_id, f"🗑 Job #{job_id} discarded.")
        return
    answer_callback(cb_id)


# ================= DISPATCHER =================

COMMANDS = {
    "/start": cmd_start,
    "/check": cmd_check,
    "/help": cmd_help,
    "/last": cmd_last,
    "/stats": cmd_stats,
    "/analytics": cmd_analytics,
    "/history": cmd_history,
    "/claimed": cmd_claimed,
    "/export": cmd_export,
    "/retry_failed": cmd_retry_failed,
    "/recheck_taken": cmd_recheck_taken,
    "/search": cmd_search,
    "/generate": cmd_generate,
    "/watch": cmd_watch,
    "/unwatch": cmd_unwatch,
    "/mywatches": cmd_mywatches,
    "/insights": cmd_insights,
}

ADMIN_COMMANDS = {
    "/stats": cmd_stats,
    "/health": cmd_health,
    "/broadcast": cmd_broadcast,
    "/clearcache": cmd_clearcache,
    "/approve": cmd_approve,
    "/ban": cmd_ban,
    "/abuse": cmd_abuse,
    "/backup": cmd_backup,
}


def dispatch_command(cmd, chat_id, arg, username):
    if cmd in ADMIN_COMMANDS and chat_id in ADMIN_IDS:
        ADMIN_COMMANDS[cmd](chat_id, arg, username)
        return
    if cmd in COMMANDS:
        COMMANDS[cmd](chat_id, arg, username)
        return
    if cmd in ADMIN_COMMANDS:
        send_message(chat_id, "🚫 Admin only.")
        return
    send_message(chat_id, "❓ Unknown command. Use /help.")


def handle_update(upd):
    if "callback_query" in upd:
        try:
            handle_callback(upd["callback_query"])
        except Exception as e:
            set_error(str(e))
            log("callback error: " + str(e))
        return
    msg = upd.get("message") or upd.get("edited_message")
    if not msg:
        return
    chat_id = msg["chat"]["id"]
    user = msg.get("from") or {}
    username = user.get("username") or ""
    touch_user(chat_id, username)
    if is_banned(chat_id):
        send_message(chat_id, "⚠️ <b>Too many requests.</b> Try again in 5 minutes.")
        return
    if ALLOWLIST_ENABLED and not is_allowed(chat_id):
        log(f"denied access to {chat_id}")
        send_message(chat_id, "🚫 <b>Access denied.</b> Contact admin.")
        return
    if "document" in msg:
        handle_document(chat_id, msg["document"])
        return
    text = msg.get("text") or msg.get("caption") or ""
    if not text:
        return
    if text.startswith("/"):
        parts = text.split(None, 1)
        cmd = parts[0].split("@")[0].lower()
        arg = parts[1] if len(parts) > 1 else ""
        dispatch_command(cmd, chat_id, arg, username)
    else:
        process_list(chat_id, text)


def offer_resumes():
    rows = db_exec("SELECT * FROM jobs WHERE status='interrupted' ORDER BY id LIMIT 5", (), fetch=True)
    for r in rows:
        send_message(
            r["chat_id"],
            f"🔁 <b>{BRAND} — Job #{r['id']}</b> was interrupted (bot restarted). Resume?",
            keyboard={"inline_keyboard": [[{"text": "▶️ Resume", "callback_data": f"resumejob_{r['id']}"}, {"text": "🗑 Discard", "callback_data": f"discardjob_{r['id']}"}]]},
        )


def graceful_shutdown():
    log("shutting down...")
    STOP_EVENT.set()
    with JOB_LOCK:
        cur = CURRENT_JOB[0]
        if cur:
            send_message(cur["chat_id"], f"🔄 <b>{BRAND}</b> — Bot restarting, jobs will resume...")
    db_exec("UPDATE jobs SET status='interrupted' WHERE status IN ('running','paused','queued')")
    try:
        DB.close()
    except Exception:
        pass
    os._exit(0)


def main():
    global LAST_UPDATE_ID
    if not BOT_TOKEN:
        print("ERROR: BOT_TOKEN khali hai. Apna bot token daalo.")
        return
    if not ADMIN_IDS:
        print("ERROR: ADMIN_IDS khali hai. Apna Telegram ID daalo.")
        return
    init_db()
    db_exec("UPDATE jobs SET status='interrupted' WHERE status IN ('running','paused','queued')")
    threading.Thread(target=queue_worker, daemon=True).start()
    threading.Thread(target=watch_loop, daemon=True).start()
    threading.Thread(target=backup_loop, daemon=True).start()
    offer_resumes()
    log(f"{BRAND} — bot started, polling...")
    print("======================================")
    print(f" {BRAND} — HI2 EMAIL CHECKER BOT")
    print(" Premium edition starting...")
    print("======================================")
    while True:
        try:
            updates = get_updates()
            for upd in updates:
                LAST_UPDATE_ID = upd["update_id"]
                handle_update(upd)
        except KeyboardInterrupt:
            graceful_shutdown()
        except Exception as e:
            set_error(str(e))
            log("main loop error: " + str(e))
            time.sleep(3)
        time.sleep(0.5)


if __name__ == "__main__":
    main()