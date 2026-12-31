"""Group-report engine for Tabchi.

Posts bot events (top-ups, purchases, account changes, DB backups) into a
single REPORT GROUP using FORUM TOPICS, one topic per category. Read-only from
the chain's perspective; needs only the bot token (already owned by the app).

Config: data/report_config.json
    {
      "chat_id": -1001234567890,     # the report group (must be a forum)
      "topics": {"deposit": 12, "purchase": 13, "account": 14, "backup": 15},
      "enabled": true
    }

Topics are created automatically on first use (create_forum_topic) and their
ids cached in config so they survive restarts. If the group isn't a forum or
the bot isn't admin, the send fails soft (logs a warning, never crashes the
bot) and reports back why so the admin can fix it.
"""
import html
import json
try:
    import db as _db
except Exception:
    _db = None
import logging
import os
import asyncio

CFG_FILE = os.path.join("data", "report_config.json")

# topic key -> (Persian title, emoji) shown as the forum topic
TOPICS = {
    "deposit": ("شارژ و واریز موجودی", "💰"),
    "purchase": ("خرید اشتراک", "🛒"),
    "account": ("افزودن اکانت", "📱"),
    "backup": ("بکاپ دیتابیس", "🗄"),
    "users": ("ورود کاربران", "👤"),
}

DEFAULTS = {"chat_id": None, "topics": {}, "enabled": False}

# one creator at a time: two concurrent reports (e.g. a deposit + a backup job)
# must never both see "topic missing" and create duplicates
_topic_lock = asyncio.Lock()


def _now_ts():
    import time
    return int(time.time())


def load_config():
    cfg = dict(DEFAULTS)
    try:
        if _db is not None:
            cfg.update(_db.load(CFG_FILE, {}) or {})
        elif os.path.exists(CFG_FILE):
            with open(CFG_FILE, encoding="utf-8") as f:
                cfg.update(json.load(f) or {})
    except Exception as e:
        logging.warning("[REPORT] cfg load failed: %s" % e)
    cfg.setdefault("topics", {})
    return cfg


def save_config(cfg):
    os.makedirs("data", exist_ok=True)
    if _db is not None:
        _db.save(CFG_FILE, cfg)
        return
    tmp = CFG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CFG_FILE)


def set_group(chat_id):
    cfg = load_config()
    cfg["chat_id"] = int(chat_id)
    cfg["enabled"] = True
    cfg["topics"] = {}  # force re-resolve topics for the new group
    save_config(cfg)
    return cfg


def clear_group():
    cfg = load_config()
    cfg["chat_id"] = None
    cfg["enabled"] = False
    cfg["topics"] = {}
    save_config(cfg)
    return cfg


def is_enabled():
    cfg = load_config()
    return bool(cfg.get("enabled")) and bool(cfg.get("chat_id"))


async def ensure_topic(bot, cfg, key):
    """Async. Return (topic_id, error_or_None). Creates the topic if missing.

    Dedup strategy (Bot API cannot list forum topics): the created topic id is
    persisted to config IMMEDIATELY, and the whole check→create→save is
    serialised under _topic_lock, so concurrent reports never create the same
    topic twice. A config with the id present is the single source of truth.
    """
    async with _topic_lock:
        # re-read inside the lock: another coroutine may have just created it
        fresh = load_config()
        cfg.update({k: v for k, v in fresh.items() if k == "topics"})
        topics = cfg.setdefault("topics", {})
        if key in topics and topics[key]:
            return int(topics[key]), None
        if key not in TOPICS:
            return None, "کلید تاپیک نامعتبر: %s" % key
        title, emoji = TOPICS[key]
        name = "%s %s" % (emoji, title)
        try:
            t = await bot.create_forum_topic(chat_id=int(cfg["chat_id"]), name=name[:128])
            topics[key] = t.message_thread_id
            save_config(cfg)  # persist BEFORE returning: never lose the id
            logging.info("[REPORT] topic created: %s -> %s" % (key, t.message_thread_id))
            return int(t.message_thread_id), None
        except Exception as e:
            return None, _classify_error(e)


async def ensure_all_topics(bot):
    """Create every missing topic. Returns list of (key, topic_id_or_None, error_or_None)."""
    cfg = load_config()
    if not cfg.get("chat_id"):
        return [(k, None, "گروه گزارشات تنظیم نشده است.") for k in TOPICS]
    out = []
    for key in TOPICS:
        tid, err = await ensure_topic(bot, cfg, key)
        out.append((key, tid, err))
    return out


def _classify_error(e):
    m = str(e).lower()
    if "not in the chat" in m or "chat not found" in m or "unauthorized" in m or "forbidden" in m:
        return "ربات در گروه گزارشات نیست یا در آن ادمین نیست."
    if "forum" in m:
        return "گروه گزارشات باید یک گروه با تاپیک (Forum) باشد."
    return str(e)


def _stamp():
    from datetime import datetime
    import pytz
    tehran = pytz.timezone("Asia/Tehran")
    return datetime.now(tehran).strftime("%Y-%m-%d %H:%M")


def _clip(text, n=3800):
    text = text or ""
    if len(text) <= n:
        return text
    return text[:n - 20] + "\n… (بیش از حد طولانی)"


async def send_report(bot, key, text, html_ok=True):
    """Post `text` into the report group under topic `key`.

    Returns (ok, message). Never raises. If the report group isn't configured
    the message is '(not configured)'.
    """
    if not is_enabled():
        return False, "گروه گزارشات تنظیم نشده است."
    if key not in TOPICS:
        return False, "کلید تاپیک نامعتبر: %s" % key
    cfg = load_config()
    topic_id, err = await ensure_topic(bot, cfg, key)
    if err:
        logging.warning("[REPORT] topic %s failed: %s" % (key, err))
        return False, err
    body = _clip(text)
    title, emoji = TOPICS[key]
    header = "<b>%s</b>\n🕐 %s\n\n" % (html.escape(title) if html_ok else title, _stamp())
    payload = header + body
    try:
        await bot.send_message(
            chat_id=int(cfg["chat_id"]),
            text=payload,
            message_thread_id=topic_id,
            parse_mode="HTML" if html_ok else None,
            disable_web_page_preview=True,
        )
        return True, "ok"
    except Exception as e:
        logging.warning("[REPORT] send failed topic=%s: %s" % (key, e))
        return False, _classify_error(e)


async def send_report_file(bot, key, file_path, caption):
    """Send a file (e.g. a DB backup) into the report group under topic key."""
    if not is_enabled():
        return False, "گروه گزارشات تنظیم نشده است."
    if key not in TOPICS:
        return False, "کلید تاپیک نامعتبر: %s" % key
    cfg = load_config()
    topic_id, err = await ensure_topic(bot, cfg, key)
    if err:
        return False, err
    try:
        with open(file_path, "rb") as fh:
            await bot.send_document(
                chat_id=int(cfg["chat_id"]),
                document=fh,
                message_thread_id=topic_id,
                caption=(caption or "")[:1024],
            )
        return True, "ok"
    except Exception as e:
        logging.warning("[REPORT] send_file failed: %s" % e)
        return False, _classify_error(e)


def status_text():
    cfg = load_config()
    if not cfg.get("chat_id"):
        return "تنظیم نشده"
    topics = cfg.get("topics") or {}
    n = len([t for t in topics.values() if t])
    return "فعال · %d تاپیک" % n
