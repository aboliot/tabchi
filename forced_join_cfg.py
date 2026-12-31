"""Global forced-join channel config for Tabchi.

Set by the admin in the panel. This is an EXTRA required channel (besides each
group's own guard channel) that all managed accounts must join before sending.
Stored in data/forced_join.json. Read-only consumers read via get_channel().

    {"channel": "@my_channel", "enabled": true}
"""
import json
try:
    import db as _db
except Exception:
    _db = None
import logging
import os

CFG_FILE = os.path.join("data", "forced_join.json")
DEFAULTS = {"channel": "", "enabled": True}


def load():
    cfg = dict(DEFAULTS)
    try:
        if _db is not None:
            cfg.update(_db.load(CFG_FILE, {}) or {})
        elif os.path.exists(CFG_FILE):
            with open(CFG_FILE, encoding="utf-8") as f:
                cfg.update(json.load(f) or {})
    except Exception as e:
        logging.warning("[FJOIN] cfg load failed: %s" % e)
    return cfg


def save(cfg):
    os.makedirs("data", exist_ok=True)
    if _db is not None:
        _db.save(CFG_FILE, cfg)
        return
    tmp = CFG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CFG_FILE)


def set_channel(channel):
    channel = (channel or "").strip()
    cfg = load()
    cfg["channel"] = channel
    save(cfg)
    return cfg


def set_enabled(enabled):
    cfg = load()
    cfg["enabled"] = bool(enabled)
    save(cfg)
    return cfg


def get_channel():
    cfg = load()
    if not cfg.get("enabled", True):
        return ""
    return (cfg.get("channel") or "").strip()


def normalize_target(text):
    """Accept @username, t.me/<name>, https://t.me/<name>[/<id>], or a numeric id.

    Returns the normalised target string, or "" when the input is not a valid
    channel reference (menu labels, free text, emoji-only strings, etc.).
    """
    text = (text or "").strip()
    if not text:
        return ""
    for pre in ("https://t.me/", "http://t.me/", "t.me/"):
        if text.lower().startswith(pre):
            text = text[len(pre):]
            break
    text = text.strip("/").strip()
    # numeric id (optionally -100 marked)
    if text.lstrip("-").isdigit():
        return text
    if text.startswith("@"):
        text = text[1:]
    # Telegram usernames: 4-32 chars, letters/digits/underscore, cannot start with a digit
    import re as _re
    if _re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", text):
        return "@" + text
    # t.me/joinchat or + invite hashes are valid references too
    if text.startswith(("joinchat/", "+")) and len(text) > 10:
        return "https://t.me/" + text
    return ""

def status_text():
    cfg = load()
    if not cfg.get("enabled", True):
        return "⛔️ خاموش"
    ch = (cfg.get("channel") or "").strip()
    if not ch:
        return "✅ روشن — کانالی تنظیم نشده"
    return "✅ روشن — %s" % ch
