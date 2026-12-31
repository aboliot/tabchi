"""Shared storage for card-to-card deposit settings.

Single source of truth for data/card_config.json so both the bot runtime
(Tapchi.py) and the admin panel read/write the same shape.
"""
import json
try:
    import db as _db
except Exception:
    _db = None
import os

_BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(_BASE, "data")
CARD_CFG_FILE = os.path.join(DATA_DIR, "card_config.json")
CARD_REQ_FILE = os.path.join(DATA_DIR, "card_requests.json")

DEFAULTS = {
    "card_number": "",
    "card_holder": "",
    "bank": "",
    "min_amount": 50000,
    "max_amount": 50000000,
    "enabled": True,
}

_FA = {"\u06f0": "0", "\u06f1": "1", "\u06f2": "2", "\u06f3": "3", "\u06f4": "4",
       "\u06f5": "5", "\u06f6": "6", "\u06f7": "7", "\u06f8": "8", "\u06f9": "9",
       "\u0660": "0", "\u0661": "1", "\u0662": "2", "\u0663": "3", "\u0664": "4",
       "\u0665": "5", "\u0666": "6", "\u0667": "7", "\u0668": "8", "\u0669": "9"}


def fa_to_en_digits(s):
    return "".join(_FA.get(ch, ch) for ch in str(s))


def only_digits(s):
    return "".join(ch for ch in fa_to_en_digits(s) if ch.isdigit())


def load_config():
    cfg = dict(DEFAULTS)
    try:
        if _db is not None:
            cfg.update(_db.load(CARD_CFG_FILE, {}) or {})
        elif os.path.exists(CARD_CFG_FILE):
            with open(CARD_CFG_FILE, encoding="utf-8") as f:
                cfg.update(json.load(f) or {})
    except Exception:
        pass
    return cfg


def save_config(cfg):
    os.makedirs(DATA_DIR, exist_ok=True)
    if _db is not None:
        _db.save(CARD_CFG_FILE, cfg)
        return
    tmp = CARD_CFG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CARD_CFG_FILE)


def load_requests():
    try:
        if _db is not None:
            return _db.load(CARD_REQ_FILE, {}) or {}
        if os.path.exists(CARD_REQ_FILE):
            with open(CARD_REQ_FILE, encoding="utf-8") as f:
                return json.load(f) or {}
    except Exception:
        pass
    return {}


def save_requests(reqs):
    os.makedirs(DATA_DIR, exist_ok=True)
    if _db is not None:
        _db.save(CARD_REQ_FILE, reqs)
        return
    tmp = CARD_REQ_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(reqs, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CARD_REQ_FILE)


def group_card(num):
    d = only_digits(num)
    return " ".join(d[i:i + 4] for i in range(0, len(d), 4)) if d else "-"
