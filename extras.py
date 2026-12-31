# -*- coding: utf-8 -*-
"""
extras.py — cross-cutting features for the tabchi bot (loaded optionally from Tapchi.py).

Everything here is defensive: every public function swallows its own errors so a bug in
an "extra" can never take the main bot down. State lives in the shared kv store via db.py.

Features
  audit()            admin change log (ring buffer, kv "admin_audit.json") + "[AUDIT]" log line
  health_check()     data-health guard: compare counts with the last snapshot, warn the admin
  error_ref()        short reference code shown to users and logged with the traceback
  render_vars()      {تاریخ} {ساعت} {نام_کاربر} {نام_تصادفی} placeholders for scheduled texts
  referral           /start=ref_<uid> deep-links, kv "referrals.json", reward on first purchase
                     an invite is only COUNTED once the invitee is a member of the forced-join
                     channel (admin panel -> "📱 جوین اجباری"); until then it stays "pending"
  orders_text()      user-facing order/payment history
  export_settings()  admin-only JSON export of every kv store (import is manual, on purpose)
  admin_ids()        multi-admin list (kv "admin_ids.json"); the primary ADMIN_ID is always included
"""
import json
import logging
import os
import random
import re
import secrets
import threading
from datetime import datetime

_lock = threading.RLock()

# Injected by Tapchi.py right after import (set_runtime). All optional.
_db = None
DATA_DIR = "data"
ADMIN_ID = 0
TEHRAN = None


def set_runtime(db, data_dir, admin_id):
    global _db, DATA_DIR, ADMIN_ID
    _db = db
    DATA_DIR = data_dir or "data"
    ADMIN_ID = int(admin_id or 0)
    try:
        import pytz
        global TEHRAN
        TEHRAN = pytz.timezone("Asia/Tehran")
    except Exception:
        TEHRAN = None


# Reward callbacks are injected by Tapchi.py (add_balance / notify) so extras never imports the bot module.
_REWARD = {"add_balance": None, "notify": None}


def set_reward_hooks(add_balance=None, notify=None):
    if add_balance:
        _REWARD["add_balance"] = add_balance
    if notify:
        _REWARD["notify"] = notify


def _add_balance(uid, amount):
    fn = _REWARD["add_balance"]
    if fn:
        fn(uid, amount)


def _notify(uid, text):
    fn = _REWARD["notify"]
    if fn is None:
        return
    try:
        import asyncio
        coro = fn(uid, text)
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(coro)
        except RuntimeError:
            asyncio.run(coro)
    except Exception as e:
        logging.warning("[EXTRAS] notify failed: %s" % e)


def _now():
    try:
        return datetime.now(TEHRAN) if TEHRAN else datetime.now()
    except Exception:
        return datetime.now()


def _load(key, default):
    try:
        if _db is not None:
            return _db.load(key, default)
        p = os.path.join(DATA_DIR, key.replace("/", os.sep))
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f)
    except Exception as e:
        logging.warning("[EXTRAS] load %s failed: %s" % (key, e))
    return default


def _save(key, data):
    try:
        if _db is not None:
            return _db.save(key, data)
        p = os.path.join(DATA_DIR, key.replace("/", os.sep))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        logging.warning("[EXTRAS] save %s failed: %s" % (key, e))
        return False


# --------------------------------------------------------------------------- audit
AUDIT_KEY = "admin_audit.json"
AUDIT_MAX = 500
# admin_log() messages that describe a *change* (not a read). Used by admin_panel.audit_from_log().
# Lines that describe a *change* (not a read/heartbeat). Heartbeat/status lines are excluded by name
# so the periodic "Memory usage update" (every 30s) never floods the audit ring.
_AUDIT_IGNORE = re.compile(r"memory usage|حافظه\s*:|CPU|دیسک|uptime|زمان اجرا|panel accessed|ping|heartbeat", re.I)
_CHANGE_WORDS = re.compile(
    r"\b(set( to)?|updated?|saved?|deleted?|removed?|enabled|disabled|added|changed|cleared|granted|revoked|"
    r"imported|exported)\b|"
    r"(تنظیم شد|ذخیره شد|حذف شد|فعال شد|غیرفعال شد|افزوده شد|تغییر کرد|پاک شد|ویرایش شد|وارد شد)", re.I)


def audit(action, old=None, new=None, who=None, note=""):
    """Append one change record. Never raises. Returns the record or None."""
    try:
        with _lock:
            rows = _load(AUDIT_KEY, [])
            if not isinstance(rows, list):
                rows = []
            rec = {
                "at": _now().strftime("%Y-%m-%d %H:%M:%S"),
                "who": int(who) if who else ADMIN_ID,
                "action": str(action)[:80],
                "old": _short(old),
                "new": _short(new),
                "note": str(note)[:200],
            }
            rows.append(rec)
            if len(rows) > AUDIT_MAX:
                rows = rows[-AUDIT_MAX:]
            _save(AUDIT_KEY, rows)
        logging.info("[AUDIT] %s by %s: %s -> %s %s" % (rec["action"], rec["who"], rec["old"], rec["new"], rec["note"]))
        return rec
    except Exception as e:
        logging.warning("[AUDIT] write failed: %s" % e)
        return None


def _short(v):
    try:
        s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    except Exception:
        s = str(v)
    return (s or "")[:200]


def audit_from_log(message, who=None):
    """Called from admin_panel.admin_log(): turn a change-describing log line into an audit record."""
    try:
        msg = str(message or "")
        if not msg or _AUDIT_IGNORE.search(msg) or not _CHANGE_WORDS.search(msg):
            return None
        return audit("admin_log", new=msg[:200], who=who)
    except Exception:
        return None


def recent_audit(limit=20):
    try:
        rows = _load(AUDIT_KEY, [])
        return list(rows)[-limit:][::-1] if isinstance(rows, list) else []
    except Exception:
        return []


# --------------------------------------------------------------------------- health
HEALTH_KEY = "health_snapshot.json"
HEALTH_DROP_RATIO = 0.5   # alert when a non-zero count drops by more than this fraction
HEALTH_MIN_ABSOLUTE = 3   # ... and the absolute loss is at least this many


def _counts(user_subscriptions, accounts_store, balances):
    subs_users = len(user_subscriptions) if isinstance(user_subscriptions, dict) else 0
    accounts = 0
    if isinstance(accounts_store, dict):
        for v in accounts_store.values():
            accounts += len(v) if isinstance(v, list) else 1
    return {"subs_users": subs_users, "accounts": accounts, "balances": len(balances) if isinstance(balances, dict) else 0}


def health_check(user_subscriptions, accounts_store, balances, bot_username=""):
    """Compare current counts with the last snapshot. Returns a list of warning strings (empty = healthy)."""
    try:
        with _lock:
            cur = _counts(user_subscriptions, accounts_store, balances)
            prev = _load(HEALTH_KEY, {})
            if not isinstance(prev, dict):
                prev = {}
            warnings = []
            for k, v in cur.items():
                p = int(prev.get(k, 0) or 0)
                if p >= HEALTH_MIN_ABSOLUTE and v <= p * (1 - HEALTH_DROP_RATIO) and p - v >= HEALTH_MIN_ABSOLUTE:
                    warnings.append("%s: %d → %d" % (k, p, v))
            snap = dict(cur)
            snap["at"] = _now().strftime("%Y-%m-%d %H:%M:%S")
            if bot_username:
                snap["bot"] = bot_username
            _save(HEALTH_KEY, snap)
            if warnings:
                logging.warning("[HEALTH] data shrank since last start: %s" % "; ".join(warnings))
            return warnings
    except Exception as e:
        logging.warning("[HEALTH] check failed: %s" % e)
        return []


# --------------------------------------------------------------------------- error refs
def error_ref():
    """6-char uppercase reference code (no ambiguous glyphs)."""
    alphabet = "ACDEFHJKMNPRTUVWXY34679"
    return "".join(secrets.choice(alphabet) for _ in range(6))


# --------------------------------------------------------------------------- template variables
_FIRST_NAMES = ["آرمین", "سارا", "امیر", "نگار", "پارسا", "مهدی", "رها", "کیان", "الناز", "حسین",
                "مریم", "علی", "شیرین", "رضا", "فاطمه", "بهرام", "لیلا", "سامان", "درسا", "فرهاد"]
_VAR_RE = re.compile(r"\{([A-Za-z_\u0600-\u06FF]{2,20})\}")
_VAR_MAP = {
    "تاریخ": lambda d: d.strftime("%Y/%m/%d"),
    "date": lambda d: d.strftime("%Y-%m-%d"),
    "ساعت": lambda d: d.strftime("%H:%M"),
    "time": lambda d: d.strftime("%H:%M"),
    "سال": lambda d: d.strftime("%Y"),
    "year": lambda d: d.strftime("%Y"),
    "ماه": lambda d: str(d.month),
    "month": lambda d: str(d.month),
    "روز": lambda d: str(d.day),
    "day": lambda d: str(d.day),
    "نام_تصادفی": lambda d: random.choice(_FIRST_NAMES),
    "random_name": lambda d: random.choice(_FIRST_NAMES),
    "random": lambda d: str(random.randint(1000, 9999)),
}
def render_vars(text):
    """Replace {تاریخ} {ساعت} {نام_تصادفی} ... placeholders. Unknown placeholders are left untouched."""
    try:
        if not text or "{" not in text:
            return text
        d = _now()

        def _sub(m):
            fn = _VAR_MAP.get(m.group(1))
            return fn(d) if fn else m.group(0)

        return _VAR_RE.sub(_sub, text)
    except Exception:
        return text


def vars_help_text():
    return (
        "🔤 <b>متغیرهای مجاز در متن ارسالی</b>\n"
        "این عبارت‌ها هنگام ارسال، برای هر گروه/اکانت به‌صورت خودکار جایگزین می‌شوند:\n\n"
        "<code>{تاریخ}</code> — تاریخ امروز (YYYY/MM/DD)\n"
        "<code>{ساعت}</code> — ساعت ارسال (HH:MM)\n"
        "<code>{نام_تصادفی}</code> — یک اسم تصادفی در هر ارسال\n"
        "<code>{random}</code> — یک عدد ۴ رقمی تصادفی\n"
        "<code>{روز}</code> / <code>{ماه}</code> / <code>{سال}</code>\n\n"
        "هر عبارت دیگری داخل {} بدون تغییر می‌ماند."
    )


# --------------------------------------------------------------------------- referral
REF_KEY = "referrals.json"
REF_REWARD_BALANCE = 20_000      # tomans credited to the referrer on the invitee's first PAID order
REF_REWARD_ACCOUNT = 10_000      # credited to the referrer when the invitee adds a first managed account


def ref_link(bot_username, user_id):
    return "https://t.me/%s?start=ref_%d" % (bot_username, int(user_id)) if bot_username else ""


# ---- Referral gating: an invite only counts once the invitee has joined the forced-join channel ----
def _fj_channel():
    """The forced-join channel set by the admin (admin panel -> 📱 جوین اجباری); '' when disabled/unset."""
    try:
        import forced_join_cfg as FJ
        return (FJ.get_channel() or "").strip()
    except Exception:
        return ""


async def user_joined(bot, user_id):
    """True when no forced-join channel is set, or the user is a member of it.
    A failed lookup counts as joined (never lock users out because of a lookup error)."""
    try:
        ch = _fj_channel()
        if not ch:
            return True
        m = await bot.get_chat_member(ch, int(user_id))
        status = (getattr(m, "status", "") or "").lower()
        if status in ("member", "administrator", "creator"):
            return True
        if status == "restricted":
            return bool(getattr(m, "is_member", False))
        return False
    except Exception as e:
        logging.warning("[REF] membership lookup failed for %s: %s" % (user_id, e))
        return True


def register_referral(new_user_id, referrer_id, joined=None):
    """Store who invited whom. One record per invitee, no self-invite.

    joined=None  -> unknown; stored as pending until confirmed by confirm_referral().
    joined=True  -> counted now. joined=False -> pending.
    Returns True only when the invite is COUNTED (new confirmed record)."""
    try:
        new_user_id = int(new_user_id); referrer_id = int(referrer_id)
        if new_user_id == referrer_id:
            return False
        with _lock:
            rows = _load(REF_KEY, {})
            if not isinstance(rows, dict):
                rows = {}
            key = str(new_user_id)
            if key in rows:
                return False
            rows[key] = {"by": referrer_id, "at": _now().strftime("%Y-%m-%d %H:%M:%S"),
                         "rewarded_purchase": False, "rewarded_account": False,
                         "pending": joined is not True}
            _save(REF_KEY, rows)
        if joined is True:
            logging.info("[REF] %s invited by %s" % (new_user_id, referrer_id))
            return True
        logging.info("[REF] %s invited by %s (pending: not joined the forced-join channel)" % (new_user_id, referrer_id))
        return False
    except Exception as e:
        logging.warning("[REF] register failed: %s" % e)
        return False


def confirm_referral(user_id):
    """Mark the pending invite of `user_id` as counted. Returns the referrer id when it just got counted, else None."""
    try:
        with _lock:
            rows = _load(REF_KEY, {})
            if not isinstance(rows, dict):
                return None
            rec = rows.get(str(int(user_id)))
            if not rec:
                return None
            if rec.get("pending"):
                rec["pending"] = False
                rec["confirmed_at"] = _now().strftime("%Y-%m-%d %H:%M:%S")
                _save(REF_KEY, rows)
                logging.info("[REF] %s invite confirmed (joined the forced-join channel)" % user_id)
                return int(rec.get("by") or 0) or None
            return None
    except Exception as e:
        logging.warning("[REF] confirm failed: %s" % e)
        return None


def referral_pending(user_id):
    try:
        rows = _load(REF_KEY, {})
        rec = rows.get(str(int(user_id))) if isinstance(rows, dict) else None
        return bool(rec and rec.get("pending"))
    except Exception:
        return False


def referrer_of(user_id):
    try:
        rows = _load(REF_KEY, {})
        rec = rows.get(str(user_id)) if isinstance(rows, dict) else None
        return int(rec["by"]) if rec and rec.get("by") else None
    except Exception:
        return None


def _mark(user_id, flag):
    with _lock:
        rows = _load(REF_KEY, {})
        if not isinstance(rows, dict):
            return None
        rec = rows.get(str(user_id))
        if not rec or rec.get(flag) or rec.get("pending"):
            return None
        rec[flag] = True
        _save(REF_KEY, rows)
        return int(rec.get("by") or 0) or None


def reward_on_first_purchase(user_id, plan_name=""):
    """Invitee's first PAID order -> credit the referrer. Returns the rewarded referrer id or None."""
    try:
        by = _mark(user_id, "rewarded_purchase")
        if not by:
            return None
        _add_balance(by, REF_REWARD_BALANCE)
        _notify(by, "🎁 یکی از دعوت‌های شما اولین خریدش را انجام داد؛ <b>+%s تومان</b> به موجودی‌تان اضافه شد." % f"{REF_REWARD_BALANCE:,}")
        audit("referral.reward", new="%d -> %d (%s)" % (user_id, by, plan_name), who=by,
              note="+%d balance" % REF_REWARD_BALANCE)
        return by
    except Exception as e:
        logging.warning("[REF] purchase reward failed: %s" % e)
        return None


def reward_on_first_account(user_id):
    """Invitee's first managed account -> a smaller balance credit for the referrer."""
    try:
        by = _mark(user_id, "rewarded_account")
        if not by:
            return None
        _add_balance(by, REF_REWARD_ACCOUNT)
        _notify(by, "🎁 یکی از دعوت‌های شما اولین اکانتش را اضافه کرد؛ <b>+%s تومان</b> به موجودی‌تان اضافه شد." % f"{REF_REWARD_ACCOUNT:,}")
        audit("referral.account", new="%d -> %d" % (user_id, by), who=by, note="+%d balance" % REF_REWARD_ACCOUNT)
        return by
    except Exception as e:
        logging.warning("[REF] account reward failed: %s" % e)
        return None


def ref_stats(user_id):
    rows = _load(REF_KEY, {})
    mine = [r for r in (rows.values() if isinstance(rows, dict) else []) if int(r.get("by") or 0) == int(user_id)]
    counted = [r for r in mine if not r.get("pending")]
    bought = sum(1 for r in counted if r.get("rewarded_purchase"))
    return {"count": len(counted), "bought": bought, "pending": len(mine) - len(counted)}


# --------------------------------------------------------------------------- orders history
def orders_text(user_id, shop=None, balances=None):
    """User-facing purchase/deposit history (shop orders only contain what belongs to the user)."""
    try:
        lines = ["🧾 <b>سفارش‌های شما</b>\n"]
        rows = []
        if shop is not None:
            try:
                for o in shop.list_orders(limit=500):
                    if int(o.get("user_id", 0)) == int(user_id):
                        rows.append(o)
            except Exception:
                pass
        if not rows:
            lines.append("هنوز سفارشی ثبت نشده است.")
        for o in rows[:15]:
            st = {"paid": "✅ پرداخت‌شده", "pending": "⏳ در انتظار", "failed": "❌ ناموفق",
                  "cancelled": "🚫 لغو شده"}.get(str(o.get("status")), str(o.get("status")))
            price = int(o.get("price", 0) or 0)
            method = {"balance": "موجودی", "card": "کارت‌به‌کارت", "zarinpal": "زرین‌پال",
                      "ton": "TON"}.get(str(o.get("method")), str(o.get("method") or "-"))
            when = str(o.get("created_at", ""))[:16].replace("T", " ")
            lines.append("• <b>%s</b> — %s اکانت / %s روز — %s تومان (%s) — %s — %s" % (
                _esc(str(o.get("name", "پلن"))), o.get("accounts", "?"), o.get("days", "?"),
                f"{price:,}", method, st, when))
        bal = (balances or {}).get(str(user_id), 0) if isinstance(balances, dict) else 0
        lines.append("\n💰 موجودی فعلی: <b>%s</b> تومان" % f"{int(bal or 0):,}")
        return "\n".join(lines)
    except Exception as e:
        logging.warning("[ORDERS] text failed: %s" % e)
        return "🧾 سفارش‌ها\n\nمشکلی در خواندن سفارش‌ها پیش آمد."


def _esc(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


# --------------------------------------------------------------------------- export
EXPORT_SKIP = ("admin_audit.json",)  # history is noise for migration; include everything else verbatim


def export_settings():
    """Return (filename, json_text) of every kv store, or (None, error)."""
    try:
        if _db is None:
            return None, "db unavailable"
        out = {"_exported_at": _now().strftime("%Y-%m-%d %H:%M:%S"), "_format": 1}
        for k in _db.keys():
            if k in EXPORT_SKIP:
                continue
            out[k] = _db.load(k, None)
        name = "tabchi_settings_%s.json" % _now().strftime("%Y%m%d_%H%M")
        return name, json.dumps(out, ensure_ascii=False, indent=1, default=str)
    except Exception as e:
        return None, str(e)


def import_settings(text, confirm=False):
    """Merge a previously exported file back into the kv store. Requires confirm=True (second step)."""
    try:
        data = json.loads(text)
        if not isinstance(data, dict) or "_format" not in data:
            return False, "فایل خام نیست (خروجی export نیست)."
        if not confirm:
            return False, "NOT_CONFIRMED:%d" % (len(data) - 2)
        n = 0
        for k, v in data.items():
            if k.startswith("_"):
                continue
            _db.save(k, v)
            n += 1
        audit("settings.import", new="%d stores" % n)
        return True, n
    except Exception as e:
        return False, str(e)


# --------------------------------------------------------------------------- multi admin
ADMIN_IDS_KEY = "admin_ids.json"


def admin_ids():
    """Primary ADMIN_ID + extra admins from the kv store. Always contains at least ADMIN_ID."""
    ids = [ADMIN_ID] if ADMIN_ID else []
    try:
        extra = _load(ADMIN_IDS_KEY, [])
        for x in extra if isinstance(extra, list) else []:
            try:
                v = int(x)
                if v > 0 and v not in ids:
                    ids.append(v)
            except Exception:
                continue
    except Exception:
        pass
    return ids


def is_admin(user_id):
    try:
        return int(user_id) in admin_ids()
    except Exception:
        return False


def add_admin(user_id):
    with _lock:
        ids = _load(ADMIN_IDS_KEY, [])
        ids = ids if isinstance(ids, list) else []
        v = int(user_id)
        if v not in ids:
            ids.append(v)
            _save(ADMIN_IDS_KEY, ids)
        audit("admin.add", new=str(v))
    return True


def remove_admin(user_id):
    v = int(user_id)
    if v == ADMIN_ID:
        return False
    with _lock:
        ids = _load(ADMIN_IDS_KEY, [])
        ids = [x for x in (ids if isinstance(ids, list) else []) if int(x) != v]
        _save(ADMIN_IDS_KEY, ids)
        audit("admin.remove", old=str(v))
    return True


def pending_admin_add(key):
    """Map a Telegram invite link (t.me/+... or username) to a user id once they /start the bot."""
    return _load("admin_pending.json", {}).get(str(key))


def set_pending_admin(link_key, user_id):
    with _lock:
        d = _load("admin_pending.json", {})
        d[str(link_key)] = int(user_id)
        _save("admin_pending.json", d)
