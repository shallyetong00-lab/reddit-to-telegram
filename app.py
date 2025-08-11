import os, time, json, hashlib, logging, socket, re, html, calendar, requests
from logging.handlers import TimedRotatingFileHandler
from datetime import datetime
import feedparser
from apprise import Apprise

# === CONFIG VIA ENV VARS ===
BOT_TOKEN = os.getenv("8008512835:AAGqlauXvvfztfeT9Jre8SHQ85ECAHrtINs", "").strip()
CHAT_ID   = os.getenv("1075386327", "").strip()

if not BOT_TOKEN or not CHAT_ID:
    raise SystemExit("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID env vars.")

TGRAM_URL = f"tgram://{BOT_TOKEN}/{CHAT_ID}"

# Polling cadence (seconds)
POLL_SECONDS = int(os.getenv("POLL_SECONDS", "60"))

# Startup catch-up window (minutes)
STARTUP_MIN_AGE_MIN = int(os.getenv("STARTUP_MIN_AGE_MIN", "1"))
STARTUP_MAX_AGE_MIN = int(os.getenv("STARTUP_MAX_AGE_MIN", "60"))

STATE_FILE = os.getenv("STATE_FILE", "seen_state.json")

# Feeds
DEFAULT_FEEDS = [
    "https://www.reddit.com/r/onlinejobsforall/new/.rss",
    "https://www.reddit.com/r/jobs4bitcoins/new/.rss",
    "https://www.reddit.com/r/hiring/new/.rss",
    "https://www.reddit.com/r/forhire/new/.rss",
    "https://www.reddit.com/r/slavelabour/new/.rss",
    "https://www.reddit.com/r/freelance_forhire/new/.rss",
    "https://www.reddit.com/r/remoteworks/new/.rss",
    "https://www.reddit.com/r/easymoney/new/.rss",
    "https://www.reddit.com/r/jobbit/new/.rss",
    "https://www.reddit.com/r/remoteworkers/new/.rss",
    "https://www.reddit.com/r/onlineincomehustle/new/.rss",
    "https://www.reddit.com/r/videoeditor_forhire/new/.rss",
    "https://www.reddit.com/r/remoteworking/new/.rss",
    "https://www.reddit.com/r/ofchattersclub/new/.rss",
    "https://www.reddit.com/r/lookingforjob/new/.rss",
    "https://www.reddit.com/r/employment/new/.rss",
]
FEEDS = [f.strip() for f in os.getenv("FEEDS", "").split(",") if f.strip()] or DEFAULT_FEEDS

# Skip titles matching any of these patterns (case-insensitive)
EXCLUDE_PATTERNS = [
    r"\bfor\s*hire\b",
    r"\bforhire\b",
    r"\[?\s*for\s*hire\s*\]?",
    r"\bavailable\s*for\s*hire\b",
]
EXCLUDE_REGEXES = [re.compile(p, re.IGNORECASE) for p in EXCLUDE_PATTERNS]

def is_excluded(title: str) -> bool:
    t = title or ""
    return any(rx.search(t) for rx in EXCLUDE_REGEXES)

# ===== Logging =====
LOG_DIR = os.getenv("LOG_DIR", "logs")
os.makedirs(LOG_DIR, exist_ok=True)
LOG_BASE = os.path.join(LOG_DIR, "notifications.log")

logger = logging.getLogger("rss2telegram")
logger.setLevel(logging.INFO)

file_handler = TimedRotatingFileHandler(LOG_BASE, when="midnight", backupCount=14, encoding="utf-8", utc=False)
stream_handler = logging.StreamHandler()

fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
file_handler.setFormatter(fmt)
stream_handler.setFormatter(fmt)

logger.addHandler(file_handler)
logger.addHandler(stream_handler)

# ===== State =====
def load_state():
    if not os.path.exists(STATE_FILE):
        return {"seen": [], "bootstrapped": False}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"seen": [], "bootstrapped": False}

def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f)

def post_key(entry):
    base = (entry.get("id") or entry.get("link") or entry.get("title","")) + (entry.get("published",""))
    return hashlib.sha1(base.encode("utf-8", "ignore")).hexdigest()

# ===== Body extraction =====
TAG_RE = re.compile(r"<[^>]+>")
WS_RE  = re.compile(r"\s+")

def extract_body(entry):
    body_html = ""
    if entry.get("content") and isinstance(entry.content, list) and entry.content:
        body_html = entry.content[0].get("value", "") or ""
    elif "summary" in entry:
        body_html = entry.get("summary", "")
    text = html.unescape(TAG_RE.sub(" ", body_html))
    text = WS_RE.sub(" ", text).strip()
    return text

def format_message(sub_title, title, body, link):
    header = f"New post: {sub_title}\n"
    max_total = 3900
    link_line = f"\n{link}".strip()
    room_for_title_and_body = max_total - len(header) - len(link_line) - 2
    title = (title or "").strip()
    body = (body or "").strip()
    combined = f"{title}\n\n{body}" if body else title
    if len(combined) > room_for_title_and_body:
        combined = combined[:room_for_title_and_body - 1].rstrip() + "…"
    return header + combined + "\n" + link_line

# ===== Time helpers =====
def entry_age_minutes(entry):
    ts_struct = entry.get("published_parsed") or entry.get("updated_parsed")
    if not ts_struct:
        return None
    entry_epoch = calendar.timegm(ts_struct)
    now_epoch = time.time()
    return (now_epoch - entry_epoch) / 60.0

# ===== Telegram Bot API helpers =====
TG_API = f"https://api.telegram.org/bot{BOT_TOKEN}"
last_update_id = None
last_cycle_time = None

def send_tg_message(text):
    try:
        requests.post(f"{TG_API}/sendMessage", json={"chat_id": CHAT_ID, "text": text})
    except Exception as e:
        logger.error(f"Failed to send TG message: {e}")

def check_tg_commands():
    global last_update_id
    try:
        resp = requests.get(f"{TG_API}/getUpdates", params={"offset": last_update_id+1 if last_update_id else None, "timeout": 0})
        data = resp.json()
        if not data.get("ok"):
            return
        for upd in data.get("result", []):
            last_update_id = upd["update_id"]
            msg = upd.get("message", {})
            text = (msg.get("text") or "").strip().lower()
            if text == "/status":
                status_msg = f"✅ Running\nLast cycle: {last_cycle_time or 'No cycle yet'}"
                send_tg_message(status_msg)
    except Exception as e:
        logger.error(f"Error checking TG commands: {e}")

# ===== Startup catch-up =====
def startup_catch_up(ap: Apprise, seen: set) -> int:
    sent = 0
    for url in FEEDS:
        feed = feedparser.parse(url)
        for e in reversed(feed.entries):
            key = post_key(e)
            if key in seen:
                continue
            age = entry_age_minutes(e)
            if age is None:
                continue
            if age < STARTUP_MIN_AGE_MIN or age > STARTUP_MAX_AGE_MIN:
                continue
            title = e.get("title", "(no title)")
            if is_excluded(title):
                logger.info(f"[Startup catch-up] Skipped excluded: {title}")
                seen.add(key); continue
            link = e.get("link", "")
            sub  = feed.feed.get("title", url)
            body = extract_body(e)
            message = format_message(sub_title=sub, title=title, body=body, link=link)
            ok = ap.notify(title="", body=message)
            if ok:
                logger.info(f"[Startup catch-up] Sent → {sub} | {title} | {link}")
            else:
                logger.warning(f"[Startup catch-up] Notify failed → {sub} | {title} | {link}")
            seen.add(key); sent += 1
    return sent

def main():
    global last_cycle_time
    ap = Apprise(); ap.add(TGRAM_URL)

    state = load_state()
    seen = set(state.get("seen", []))
    bootstrapped = bool(state.get("bootstrapped", False))

    hostname = socket.gethostname()
    start_msg = (
        f"Script started on {hostname}. Feeds: {len(FEEDS)} | Interval: {POLL_SECONDS}s | "
        f"Bootstrapped: {bootstrapped} | Catch-up: {STARTUP_MIN_AGE_MIN}-{STARTUP_MAX_AGE_MIN} min"
    )
    logger.info("=== Script started === " + start_msg)
    send_tg_message("Reddit → Telegram: Started\n" + start_msg)

    sent = startup_catch_up(ap, seen)
    if sent == 0:
        logger.info("[Startup catch-up] No posts within window.")

    if not bootstrapped:
        added = 0
        for url in FEEDS:
            feed = feedparser.parse(url)
            for e in feed.entries:
                seen.add(post_key(e)); added += 1
        state = {"seen": sorted(seen), "bootstrapped": True}
        save_state(state)
        logger.info(f"Bootstrapped state with {added} items; no notifications sent (beyond catch-up).")

    # Main loop
    while True:
        try:
            sent_count = 0
            for url in FEEDS:
                feed = feedparser.parse(url)
                for e in reversed(feed.entries):
                    key = post_key(e)
                    if key in seen:
                        continue
                    title = e.get("title", "(no title)")
                    if is_excluded(title):
                        logger.info(f"Skipped excluded post: {title}")
                        seen.add(key); continue
                    link = e.get("link", "")
                    sub  = feed.feed.get("title", url)
                    body = extract_body(e)
                    message = format_message(sub_title=sub, title=title, body=body, link=link)
                    ok = ap.notify(title="", body=message)
                    if ok:
                        logger.info(f"Sent → {sub} | {title} | {link}")
                    else:
                        logger.warning(f"Notify failed → {sub} | {title} | {link}")
                    seen.add(key); sent_count += 1

            last_cycle_time = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")

            if sent_count == 0:
                logger.info("No new posts this cycle.")

            state = {"seen": sorted(seen), "bootstrapped": True}
            save_state(state)

            # Check for /status command
            check_tg_commands()

        except Exception as ex:
            logger.exception(f"Loop error: {ex}")
        time.sleep(POLL_SECONDS)

if __name__ == "__main__":
    main()
