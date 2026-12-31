"""TON deposit engine for Tabchi bot.

Read-only on-chain watcher + live rate conversion. Needs only the PUBLIC
main address. No private key, no seed.

Flow: user sends TON to TON_ADDRESS with comment "TP-<telegram_id>".
A job polls Toncenter, matches the comment, converts TON -> Toman at the live
rate, and credits the balance exactly once per tx hash.

Anything unmatched (no comment, bad price feed, below minimum) is routed to a
review list and never silently credited.
"""
import base64
import json
try:
    import db as _db
except Exception:
    _db = None
import os
import re
import time
import urllib.parse
import urllib.request

# ---------------------------------------------------------------- constants
STATE_FILE = os.path.join("data", "ton_deposits.json")
CFG_FILE = os.path.join("data", "ton_config.json")
RATES_CACHE = os.path.join("data", "ton_rates.json")

TONCENTER = "https://toncenter.com/api/v3/transactions"
COINGECKO = ("https://api.coingecko.com/api/v3/simple/price"
             "?ids=the-open-network&vs_currencies=usd")
TGJU = "https://call1.tgju.org/ajax.json"

COMMENT_RE = re.compile(r"^\s*TP-(\d{3,15})\s*$")
NANO = 1_000_000_000
RATE_TTL = 600  # seconds

DEFAULTS = {
    "address": "",
    "min_ton": 0.1,
    "enabled": True,
    "usd_to_toman": 0,      # 0 = use live tgju rate
    "max_credit_toman": 50_000_000,  # sanity cap per single deposit
    "toncenter_api_key": "",
}


# ---------------------------------------------------------------- helpers
def _get_json(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "tabchi-ton/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def load_cfg():
    cfg = dict(DEFAULTS)
    try:
        if _db is not None:
            cfg.update(_db.load(CFG_FILE, {}) or {})
        elif os.path.exists(CFG_FILE):
            with open(CFG_FILE, encoding="utf-8") as f:
                cfg.update(json.load(f) or {})
    except Exception:
        pass
    return cfg


def save_cfg(cfg):
    os.makedirs("data", exist_ok=True)
    if _db is not None:
        _db.save(CFG_FILE, cfg)
        return
    tmp = CFG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, CFG_FILE)


def _num(txt):
    """Parse '2,828,900' -> 2828900.0"""
    if txt is None:
        return None
    try:
        return float(str(txt).replace(",", "").strip())
    except Exception:
        return None


def get_rates(force=False):
    """Return (ton_usd, usd_toman) or (None, None). Cached in RATES_CACHE."""
    now = int(time.time())
    cache = {}
    try:
        if _db is not None:
            cache = _db.load(RATES_CACHE, {}) or {}
        elif os.path.exists(RATES_CACHE):
            with open(RATES_CACHE, encoding="utf-8") as f:
                cache = json.load(f) or {}
    except Exception:
        cache = {}
    if not force and cache.get("ts") and now - int(cache["ts"]) < RATE_TTL:
        return cache.get("ton_usd"), cache.get("usd_toman")

    ton_usd = usd_toman = None
    try:
        d = _get_json(COINGECKO)
        ton_usd = float(d["the-open-network"]["usd"])
    except Exception:
        ton_usd = cache.get("ton_usd")
    try:
        cfg = load_cfg()
        if int(cfg.get("usd_to_toman") or 0) > 0:
            usd_toman = float(cfg["usd_to_toman"])
        else:
            d = _get_json(TGJU)
            cur = d.get("current", {})
            rial = _num(cur.get("price_dollar_rl", {}).get("p"))
            if rial:
                usd_toman = rial / 10.0  # rial -> toman
    except Exception:
        usd_toman = cache.get("usd_toman")

    if usd_toman is None:
        usd_toman = cache.get("usd_toman")
    try:
        os.makedirs("data", exist_ok=True)
        if _db is not None:
            _db.save(RATES_CACHE, {"ts": now, "ton_usd": ton_usd, "usd_toman": usd_toman})
        else:
            with open(RATES_CACHE, "w", encoding="utf-8") as f:
                json.dump({"ts": now, "ton_usd": ton_usd, "usd_toman": usd_toman}, f)
    except Exception:
        pass
    return ton_usd, usd_toman


def ton_to_toman(ton_amount):
    """Convert TON -> int toman, or None if a rate is unavailable."""
    ton_usd, usd_toman = get_rates()
    if not ton_usd or not usd_toman:
        return None
    return int(round(float(ton_amount) * ton_usd * usd_toman))


# ---------------------------------------------------------------- chain
def fetch_incoming(address, limit=50, api_key=None):
    q = {"account": address, "limit": str(limit), "sort": "desc"}
    if api_key:
        q["api_key"] = api_key
    url = TONCENTER + "?" + urllib.parse.urlencode(q)
    return _get_json(url).get("transactions", [])


def extract_comment(in_msg):
    mc = (in_msg or {}).get("message_content") or {}
    decoded = mc.get("decoded") or {}
    if decoded.get("type") == "text_comment" and decoded.get("comment") is not None:
        return decoded["comment"]
    body = mc.get("body")
    if body:
        try:
            raw = base64.b64decode(body)
            if len(raw) >= 4 and raw[:4] == b"\x00\x00\x00\x00":
                return raw[4:].decode("utf-8", "replace")
        except Exception:
            return None
    return None


def classify(tx):
    in_msg = tx.get("in_msg") or {}
    if not in_msg.get("source"):
        return "skip", "no source (external/system)"
    desc = tx.get("description") or {}
    cp = desc.get("compute_ph") or {}
    # A plain (non-contract) TON address — "no_state" — has no code to run,
    # so Toncenter marks compute_ph.skipped=true and aborted=true even though
    # the transfer DID settle into the account balance. Only treat an aborted
    # tx as failed when a contract was present and actually failed, or when
    # funds were bounced back out (out_msgs present).
    no_state = cp.get("reason") == "no_state"
    if cp.get("skipped") and not no_state:
        return "skip", "compute failed"
    if cp.get("success") is False:
        return "skip", "compute failed"
    if desc.get("aborted"):
        out_msgs = desc.get("out_msgs") or []
        if not no_state or out_msgs:
            return "skip", "aborted"
    value = int(in_msg.get("value") or 0)
    if value <= 0:
        return "skip", "zero value"
    comment = extract_comment(in_msg)
    base = {"hash": tx.get("hash"), "lt": tx.get("lt"), "utime": tx.get("now"),
            "from": in_msg.get("source"), "ton": value / NANO, "comment": comment}
    m = COMMENT_RE.match(comment or "")
    if not m:
        return "review", dict(base, reason="no/unknown comment")
    base["user_id"] = int(m.group(1))
    return "credit", base


def process(txs, state, min_ton):
    """Update state in place. Returns (credits, reviews)."""
    seen = state.setdefault("seen", {})
    credits, reviews = [], []
    for tx in txs:
        h = tx.get("hash")
        if not h or h in seen:
            continue
        kind, info = classify(tx)
        if kind == "skip":
            seen[h] = {"status": "skipped", "why": info}
            continue
        if kind == "review":
            seen[h] = {"status": "review", "why": info["reason"]}
            reviews.append(info)
            continue
        if info["ton"] < min_ton:
            seen[h] = {"status": "below_min", "ton": info["ton"], "user_id": info["user_id"]}
            reviews.append(dict(info, reason="below minimum %s TON" % min_ton))
            continue
        seen[h] = {"status": "pending_credit", "user_id": info["user_id"], "ton": info["ton"]}
        credits.append(info)
    state["updated_at"] = int(time.time())
    return credits, reviews


def load_state(path=STATE_FILE):
    try:
        if _db is not None:
            return _db.load(path, {}) or {"seen": {}}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f) or {"seen": {}}
    except Exception:
        pass
    return {"seen": {}}


def save_state(state, path=STATE_FILE):
    os.makedirs("data", exist_ok=True)
    if _db is not None:
        _db.save(path, state)
        return
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def user_comment(user_id):
    return "TP-%s" % user_id
