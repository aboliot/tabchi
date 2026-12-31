"""Central button-colour theme for the تبچی bot.

Telegram Bot API supports exactly four button looks (InlineKeyboardButton.style):
  ""         -> app default (no explicit colour)
  "primary"  -> blue
  "success"  -> green
  "danger"   -> red

Instead of editing hundreds of InlineKeyboardButton(...) call sites, we inject
the style at serialisation time (InlineKeyboardMarkup.to_dict), so every
keyboard built anywhere in the bot is coloured according to the admin's theme.

Theme file: data/ui_theme.json
{
  "roles": {"confirm": "success", "danger": "danger", "neutral": ""},
  "overrides": {"<callback_data_or_text:...>": "primary"}
}
"""
import json
try:
    import db as _db
except Exception:
    _db = None
import os
import re
import threading

_BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(_BASE, "data")
THEME_FILE = os.path.join(DATA_DIR, "ui_theme.json")

VALID_STYLES = ("", "primary", "success", "danger")
STYLE_FA = {
    "": "پیش‌فرض (بدون رنگ)",
    "primary": "آبی",
    "success": "سبز",
    "danger": "قرمز",
}
STYLE_EMOJI = {"": "⚪️", "primary": "🔵", "success": "🟢", "danger": "🔴"}

DEFAULT_ROLES = {"confirm": "success", "danger": "danger", "neutral": ""}
ROLE_FA = {
    "confirm": "دکمه‌های تاییدی/خرید",
    "danger": "دکمه‌های خطرناک/حذف",
    "neutral": "سایر دکمه‌ها",
}

_CONFIRM_WORDS = (
    "تایید", "تأیید", "تائید", "خرید", "پرداخت", "شارژ", "ثبت", "افزودن",
    "افزایش", "تمدید", "ارسال رسید", "ذخیره", "موجودی", "فعال کردن", "روشن",
    "✅", "☑️", "💳", "💰", "🛒",
)
_DANGER_WORDS = (
    "حذف", "لغو", "انصراف", "غیرفعال", "قطع", "کاهش", "مسدود", "محدود",
    "پاک", "خروج", "بستن", "❌", "🗑", "⛔", "⚠️", "⛔️",
)

_lock = threading.Lock()
_cache = {"mtime": None, "data": None}


def _defaults():
    return {"roles": dict(DEFAULT_ROLES), "overrides": {}}


def load_theme(force=False):
    try:
        if _db is not None:
            mt = _db.mtime(THEME_FILE)
        else:
            mt = os.path.getmtime(THEME_FILE) if os.path.exists(THEME_FILE) else None
    except OSError:
        mt = None
    with _lock:
        if not force and _cache["data"] is not None and _cache["mtime"] == mt:
            return _cache["data"]
        data = _defaults()
        try:
            if _db is not None:
                raw = _db.load(THEME_FILE, {}) or {}
            elif os.path.exists(THEME_FILE):
                with open(THEME_FILE, encoding="utf-8") as f:
                    raw = json.load(f) or {}
            else:
                raw = {}
            # apply saved roles/overrides in BOTH modes (db and file) — the old
            # code only did this inside the file branch, so with SQLite the theme
            # silently fell back to defaults on every read.
            roles = data["roles"]
            for k, v in (raw.get("roles") or {}).items():
                if k in roles and v in VALID_STYLES:
                    roles[k] = v
            ov = {}
            for k, v in (raw.get("overrides") or {}).items():
                if isinstance(k, str) and v in VALID_STYLES and v:
                    ov[k] = v
            data["overrides"] = ov
        except Exception:
            pass
        _cache["data"] = data
        _cache["mtime"] = mt
        return data


def save_theme(theme):
    os.makedirs(DATA_DIR, exist_ok=True)
    out = {
        "roles": {k: (v if v in VALID_STYLES else "") for k, v in (theme.get("roles") or DEFAULT_ROLES).items()},
        "overrides": {k: v for k, v in (theme.get("overrides") or {}).items() if v in VALID_STYLES and v},
    }
    if _db is not None:
        _db.save(THEME_FILE, out)
    else:
        tmp = THEME_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        os.replace(tmp, THEME_FILE)
    with _lock:
        _cache["data"] = None
        _cache["mtime"] = None
    return out


def detect_role(text):
    t = text or ""
    for w in _DANGER_WORDS:
        if w in t:
            return "danger"
    for w in _CONFIRM_WORDS:
        if w in t:
            return "confirm"
    return "neutral"


def style_for(text, callback_data=None):
    """Return the style string to apply to this button ('' = leave default)."""
    try:
        th = load_theme()
        ov = th.get("overrides") or {}
        if callback_data:
            if callback_data in ov:
                return ov[callback_data]
            # wildcard keys: '*' may appear anywhere ("buy_subscription:*",
            # "phone_menu:*:back", "clockpf_*_*"), matched as a regex.
            best = None
            for k, v in ov.items():
                if "*" not in k:
                    continue
                pat = "^" + re.escape(k).replace(r"\*", ".*") + "$"
                if re.match(pat, callback_data):
                    # prefer the most specific (longest non-star) pattern
                    score = len(k.replace("*", ""))
                    if best is None or score > best[0]:
                        best = (score, v)
            if best is not None:
                return best[1]
        key = "text:" + (text or "")
        if key in ov:
            return ov[key]
        return (th.get("roles") or DEFAULT_ROLES).get(detect_role(text), "")
    except Exception:
        return ""


def _patch_markup(markup_cls):
    if getattr(markup_cls, "_tabchi_styled", False):
        return
    orig = markup_cls.to_dict

    def to_dict(self, *args, **kwargs):
        d = orig(self, *args, **kwargs)
        try:
            for row in d.get("inline_keyboard") or []:
                for b in row:
                    if not isinstance(b, dict):
                        continue
                    s = style_for(b.get("text"), b.get("callback_data"))
                    if s:
                        b["style"] = s
                    else:
                        b.pop("style", None)
        except Exception:
            pass
        return d

    markup_cls.to_dict = to_dict
    markup_cls._tabchi_styled = True


def build_inline_keyboard(buttons, per_row=2, solo_first=False):
    """Build an InlineKeyboardMarkup from (label, callback) pairs using the current theme.

    solo_first=True puts the first button on its own row (e.g. the main
    menu's «خرید اشتراک» should read as the very first option)."""
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    kb = []
    row = []
    for n, (label, cb) in enumerate(buttons):
        st = style_for(label, cb)
        if st:
            btn = InlineKeyboardButton(label, callback_data=cb, style=st)
        else:
            btn = InlineKeyboardButton(label, callback_data=cb)
        if solo_first and n == 0:
            kb.append([btn])
            continue
        row.append(btn)
        if len(row) >= per_row:
            kb.append(row); row = []
    if row:
        kb.append(row)
    return InlineKeyboardMarkup(kb)


def install_button_styler():
    """Call once at startup: colours every inline keyboard sent by the bot."""
    try:
        from telegram import InlineKeyboardMarkup
    except Exception:
        return False
    _patch_markup(InlineKeyboardMarkup)
    return True
