# -*- coding: utf-8 -*-
"""فروشگاه تبچی — مدیریت پلن‌ها، سفارش‌ها، تنظیمات فروش و گزارش فروش.

ذخیره‌سازی: data/shop.json
این ماژول هم توسط ربات (Tapchi.py / admin_panel.py) و هم توسط وب‌هوک زرین‌پال استفاده می‌شود،
بنابراین import های تلگرام فقط داخل توابع UI انجام می‌شوند.
"""
import json
try:
    import db as _db
except Exception:
    _db = None
import logging
import os
import threading
import uuid
from datetime import datetime, timedelta

try:
    import pytz
    TEHRAN = pytz.timezone("Asia/Tehran")
except Exception:  # pragma: no cover
    TEHRAN = None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SHOP_FILE = os.path.join(BASE_DIR, "data", "shop.json")
_lock = threading.RLock()

_runtime = {}

def set_runtime(**kw):
    """Live bot state/callables injected by Tapchi at startup (avoids `import Tapchi`)."""
    _runtime.update(kw)

DEFAULT_PLANS = [
    {"id": "p1", "name": "تبچی یک ماهه", "accounts": 1, "days": 30, "price": 30000, "active": True},
    {"id": "p2", "name": "تبچی یک ماهه", "accounts": 2, "days": 30, "price": 60000, "active": True},
    {"id": "p3", "name": "تبچی یک ماهه", "accounts": 3, "days": 30, "price": 90000, "active": True},
    {"id": "p4", "name": "تبچی یک ماهه", "accounts": 4, "days": 30, "price": 120000, "active": True},
    {"id": "p5", "name": "تبچی یک ماهه", "accounts": 5, "days": 30, "price": 150000, "active": True},
    {"id": "p6", "name": "تبچی یک ماهه", "accounts": 6, "days": 30, "price": 180000, "active": True},
    {"id": "p7", "name": "تبچی یک ماهه", "accounts": 7, "days": 30, "price": 210000, "active": True},
    {"id": "p8", "name": "تبچی یک ماهه", "accounts": 8, "days": 30, "price": 240000, "active": True},
    {"id": "p9", "name": "تبچی یک ماهه", "accounts": 9, "days": 30, "price": 270000, "active": True},
    {"id": "p10", "name": "تبچی یک ماهه", "accounts": 10, "days": 30, "price": 300000, "active": True},
    {"id": "p20", "name": "تبچی یک ماهه", "accounts": 20, "days": 30, "price": 600000, "active": True},
]

DEFAULT_SETTINGS = {
    "shop_open": True,
    "trial_enabled": True,
    "trial_hours": 6,
    "card_number": "",
    "card_owner": "",
    "support_id": "",
    "report_channel": "",
}


# ---------------------------------------------------------------- storage
def _default_store():
    return {
        "settings": dict(DEFAULT_SETTINGS),
        "plans": [dict(p) for p in DEFAULT_PLANS],
        "orders": [],
        "seq": len(DEFAULT_PLANS),
    }


def load():
    with _lock:
        if _db is not None:
            store = _db.load(SHOP_FILE, None)
            if store is None:
                store = _default_store()
                _save_raw(store)
                return store
        elif not os.path.exists(SHOP_FILE):
            store = _default_store()
            _save_raw(store)
            return store
        else:
            try:
                with open(SHOP_FILE, "r", encoding="utf-8") as f:
                    store = json.load(f)
            except Exception:
                store = _default_store()
        store.setdefault("settings", dict(DEFAULT_SETTINGS))
        for k, v in DEFAULT_SETTINGS.items():
            store["settings"].setdefault(k, v)
        store.setdefault("plans", [])
        store.setdefault("orders", [])
        store.setdefault("seq", len(store["plans"]))
        return store


def _save_raw(store):
    os.makedirs(os.path.dirname(SHOP_FILE), exist_ok=True)
    if _db is not None:
        _db.save(SHOP_FILE, store)
        return
    tmp = SHOP_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SHOP_FILE)


def save(store):
    with _lock:
        _save_raw(store)


# ---------------------------------------------------------------- settings
def get_settings():
    return load()["settings"]


def update_settings(**kwargs):
    with _lock:
        store = load()
        store["settings"].update({k: v for k, v in kwargs.items() if v is not None})
        save(store)
        return store["settings"]


# ---------------------------------------------------------------- plans
def list_plans(active_only=False):
    plans = load()["plans"]
    if active_only:
        plans = [p for p in plans if p.get("active", True)]
    return sorted(plans, key=lambda p: (p.get("accounts", 0), p.get("days", 0)))


def get_plan(plan_id):
    for p in load()["plans"]:
        if str(p.get("id")) == str(plan_id):
            return p
    return None


def add_plan(name, accounts, days, price, active=True):
    with _lock:
        store = load()
        store["seq"] = int(store.get("seq", 0)) + 1
        plan = {
            "id": f"p{store['seq']}",
            "name": name.strip() or "پلن",
            "accounts": int(accounts),
            "days": int(days),
            "price": int(price),
            "active": bool(active),
        }
        store["plans"].append(plan)
        save(store)
        return plan


def update_plan(plan_id, **fields):
    with _lock:
        store = load()
        for p in store["plans"]:
            if str(p.get("id")) == str(plan_id):
                for k in ("name", "accounts", "days", "price", "active"):
                    if k in fields and fields[k] is not None:
                        p[k] = fields[k]
                save(store)
                return p
    return None


def delete_plan(plan_id):
    with _lock:
        store = load()
        before = len(store["plans"])
        store["plans"] = [p for p in store["plans"] if str(p.get("id")) != str(plan_id)]
        save(store)
        return len(store["plans"]) < before


# ---------------------------------------------------------------- orders
def _now():
    return datetime.now(TEHRAN) if TEHRAN else datetime.now()


def create_order(user_id, plan=None, accounts=None, days=None, price=None,
                 method="balance", status="pending", ref=""):
    with _lock:
        store = load()
        order = {
            "id": uuid.uuid4().hex[:10],
            "user_id": int(user_id),
            "plan_id": (plan or {}).get("id"),
            "name": (plan or {}).get("name", "پلن"),
            "accounts": int(accounts if accounts is not None else (plan or {}).get("accounts", 0)),
            "days": int(days if days is not None else (plan or {}).get("days", 30)),
            "price": int(price if price is not None else (plan or {}).get("price", 0)),
            "method": method,
            "status": status,
            "ref": str(ref or ""),
            "created_at": _now().isoformat(),
        }
        store["orders"].append(order)
        save(store)
        return order


def record_sale(user_id, accounts, days, price, method="balance", ref="", plan=None):
    order = create_order(user_id, plan=plan, accounts=accounts, days=days,
                         price=price, method=method, status="paid", ref=ref)
    # referral: first paid order credits the referrer
    try:
        import extras
        extras.reward_on_first_purchase(user_id, plan_name=str((plan or {}).get("name") or ""))
    except Exception:
        pass
    return order


def set_order_status(order_id, status):
    with _lock:
        store = load()
        for o in store["orders"]:
            if str(o.get("id")) == str(order_id):
                o["status"] = status
                o["updated_at"] = _now().isoformat()
                save(store)
                if status == "paid":
                    try:
                        import extras
                        extras.reward_on_first_purchase(
                            o.get("user_id"), plan_name=str(o.get("name") or ""))
                    except Exception:
                        pass
                return o
    return None


def list_orders(status=None, limit=20):
    orders = load()["orders"]
    if status:
        orders = [o for o in orders if o.get("status") == status]
    orders = sorted(orders, key=lambda o: o.get("created_at", ""), reverse=True)
    return orders[:limit]


def get_order(order_id):
    for o in load()["orders"]:
        if str(o.get("id")) == str(order_id):
            return o
    return None


# ---------------------------------------------------------------- stats
def _as_dt(value):
    try:
        dt = datetime.fromisoformat(value)
    except Exception:
        return None
    if dt.tzinfo is None and TEHRAN:
        dt = TEHRAN.localize(dt)
    return dt


def stats():
    store = load()
    orders = [o for o in store["orders"] if o.get("status") == "paid"]
    now = _now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = today_start - timedelta(days=7)

    total = sum(int(o.get("price", 0)) for o in orders)
    today = 0
    week = 0
    for o in orders:
        dt = _as_dt(o.get("created_at"))
        if not dt:
            continue
        if dt >= today_start:
            today += int(o.get("price", 0))
        if dt >= week_start:
            week += int(o.get("price", 0))

    by_plan = {}
    for o in orders:
        key = o.get("name") or "—"
        by_plan[key] = by_plan.get(key, 0) + int(o.get("price", 0))
    top_plan = max(by_plan.items(), key=lambda kv: kv[1]) if by_plan else None

    return {
        "total_revenue": total,
        "today_revenue": today,
        "week_revenue": week,
        "paid_count": len(orders),
        "pending_count": len([o for o in store["orders"] if o.get("status") == "pending"]),
        "plans_total": len(store["plans"]),
        "plans_active": len([p for p in store["plans"] if p.get("active", True)]),
        "top_plan": top_plan,
    }


# ---------------------------------------------------------------- keyboards (user side)
def user_plans_keyboard(trial_available=True):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup

    settings = get_settings()
    if not settings.get("shop_open", True):
        return InlineKeyboardMarkup([[InlineKeyboardButton("🛒 فروشگاه فعلاً بسته است", callback_data="noop")]])
    rows = []
    for p in list_plans(active_only=True):
        rows.append([InlineKeyboardButton(
            f"🟣 {p['name']} برای {p['accounts']} اکانت: {int(p['price']):,} تومان 🟣",
            callback_data=f"buy_subscription:{p['accounts']}:{int(p['price'])}:{p['id']}",
        )])
    if settings.get("trial_enabled", True) and trial_available:
        rows.insert(0, [InlineKeyboardButton(
            f"🔰تبچی تست {settings.get('trial_hours', 6)} ساعته رایگان🔰",
            callback_data=f"buy_trial:{settings.get('trial_hours', 6)}:0",
        )])
    if not rows:
        rows = [[InlineKeyboardButton("🛒 فروشگاه فعلاً بسته است", callback_data="noop")]]
    rows.append([InlineKeyboardButton("🏠 بازگشت به منوی اصلی", callback_data="start_menu")])
    return InlineKeyboardMarkup(rows)


def plans_text():
    plans = list_plans(active_only=True)
    if not plans:
        return "🛒 در حال حاضر پلنی برای فروش موجود نیست."
    lines = ["🛒 <b>فروشگاه تبچی</b>", "", "پلن‌های فعال:"]
    for p in plans:
        lines.append(f"• {p['name']} — {p['accounts']} اکانت / {p['days']} روز — {int(p['price']):,} تومان")
    return "\n".join(lines)


# ---------------------------------------------------------------- admin UI
def _fmt_money(v):
    return f"{int(v):,} تومان"


def admin_menu_text():
    st = stats()
    settings = get_settings()
    return (
        "🛍 <b>فروشگاه تبچی — پنل مدیریت</b>\n\n"
        f"📦 پلن‌ها: {st['plans_active']} فعال از {st['plans_total']}\n"
        f"🧾 سفارش‌های پرداخت‌شده: {st['paid_count']} | در انتظار: {st['pending_count']}\n"
        f"💰 فروش امروز: {_fmt_money(st['today_revenue'])}\n"
        f"📈 فروش ۷ روز: {_fmt_money(st['week_revenue'])}\n"
        f"🏦 فروش کل: {_fmt_money(st['total_revenue'])}\n\n"
        f"وضعیت فروشگاه: {'باز ✅' if settings.get('shop_open', True) else 'بسته ⛔️'}\n"
        f"تست رایگان: {'روشن ✅' if settings.get('trial_enabled', True) else 'خاموش ❌'}"
        f" ({settings.get('trial_hours', 6)} ساعت)"
    )


def admin_menu_keyboard():
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📦 مدیریت پلن‌ها", callback_data="shop_plans"),
         InlineKeyboardButton("➕ افزودن پلن", callback_data="shop_plan_add")],
        [InlineKeyboardButton("🧾 سفارش‌ها", callback_data="shop_orders"),
         InlineKeyboardButton("📊 گزارش فروش", callback_data="shop_report")],
        [InlineKeyboardButton("⚙️ تنظیمات فروشگاه", callback_data="shop_settings")],
        [InlineKeyboardButton("🔄 بروزرسانی", callback_data="shop_menu")],
    ])


def plans_keyboard():
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    rows = []
    for p in list_plans():
        mark = "✅" if p.get("active", True) else "⛔️"
        rows.append([InlineKeyboardButton(
            f"{mark} {p['name']} | {p['accounts']} اکانت | {p['days']} روز | {int(p['price']):,}T",
            callback_data=f"shop_plan:{p['id']}",
        )])
    rows.append([InlineKeyboardButton("➕ افزودن پلن جدید", callback_data="shop_plan_add")])
    rows.append([InlineKeyboardButton("↪️ بازگشت", callback_data="shop_menu")])
    return InlineKeyboardMarkup(rows)


def plan_detail_text(plan):
    return (
        f"📦 <b>{plan['name']}</b>\n\n"
        f"🆔 شناسه: <code>{plan['id']}</code>\n"
        f"👥 تعداد اکانت: {plan['accounts']}\n"
        f"📅 مدت: {plan['days']} روز\n"
        f"💰 قیمت: {_fmt_money(plan['price'])}\n"
        f"وضعیت: {'فعال ✅' if plan.get('active', True) else 'غیرفعال ⛔️'}"
    )


def plan_detail_keyboard(plan_id):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("💰 تغییر قیمت", callback_data=f"shop_plan_price:{plan_id}"),
         InlineKeyboardButton("👥 تغییر تعداد اکانت", callback_data=f"shop_plan_accounts:{plan_id}")],
        [InlineKeyboardButton("📅 تغییر مدت", callback_data=f"shop_plan_days:{plan_id}"),
         InlineKeyboardButton("✏️ تغییر نام", callback_data=f"shop_plan_name:{plan_id}")],
        [InlineKeyboardButton("🔁 فعال/غیرفعال", callback_data=f"shop_plan_toggle:{plan_id}")],
        [InlineKeyboardButton("🗑 حذف پلن", callback_data=f"shop_plan_del:{plan_id}")],
        [InlineKeyboardButton("↪️ بازگشت به پلن‌ها", callback_data="shop_plans")],
    ])


def orders_text(limit=15):
    orders = list_orders(limit=limit)
    if not orders:
        return "🧾 هنوز سفارشی ثبت نشده است."
    icon = {"paid": "✅", "pending": "⏳", "rejected": "❌"}
    lines = ["🧾 <b>آخرین سفارش‌ها</b>", ""]
    for o in orders:
        dt = _as_dt(o.get("created_at"))
        when = dt.strftime("%m/%d %H:%M") if dt else "—"
        lines.append(
            f"{icon.get(o.get('status'), '•')} <code>{o['id']}</code> | {o['user_id']} | "
            f"{o.get('accounts')} اکانت | {_fmt_money(o.get('price', 0))} | "
            f"{o.get('method')} | {when}"
        )
    return "\n".join(lines)


def orders_keyboard():
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    rows = []
    pending = list_orders(status="pending", limit=10)
    for o in pending:
        rows.append([
            InlineKeyboardButton(f"✅ تایید {o['id']}", callback_data=f"shop_order_ok:{o['id']}"),
            InlineKeyboardButton(f"❌ رد {o['id']}", callback_data=f"shop_order_no:{o['id']}"),
        ])
    rows.append([InlineKeyboardButton("↪️ بازگشت", callback_data="shop_menu")])
    return InlineKeyboardMarkup(rows)


def settings_text():
    s = get_settings()
    return (
        "⚙️ <b>تنظیمات فروشگاه</b>\n\n"
        f"وضعیت فروشگاه: {'باز ✅' if s.get('shop_open', True) else 'بسته ⛔️'}\n"
        f"تست رایگان: {'روشن ✅' if s.get('trial_enabled', True) else 'خاموش ❌'}\n"
        f"مدت تست: {s.get('trial_hours', 6)} ساعت\n"
        f"شماره کارت: <code>{s.get('card_number') or '—'}</code>\n"
        f"صاحب کارت: {s.get('card_owner') or '—'}\n"
        f"آیدی پشتیبانی: {s.get('support_id') or '—'}\n"
        f"📣 کانال گزارشات: <code>{s.get('report_channel') or 'تنظیم نشده'}</code>"
    )


def settings_keyboard():
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    s = get_settings()
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            "⛔️ بستن فروشگاه" if s.get("shop_open", True) else "✅ باز کردن فروشگاه",
            callback_data="shop_toggle_open")],
        [InlineKeyboardButton(
            "🔴 خاموش کردن تست" if s.get("trial_enabled", True) else "🟢 روشن کردن تست",
            callback_data="shop_toggle_trial")],
        [InlineKeyboardButton("⏱ تغییر مدت تست", callback_data="shop_set_trial_hours"),
         InlineKeyboardButton("💳 ثبت شماره کارت", callback_data="shop_set_card")],
        [InlineKeyboardButton("👤 ثبت آیدی پشتیبانی", callback_data="shop_set_support")],
        [InlineKeyboardButton("📣 کانال گزارشات (خرید و ساخت تبچی)", callback_data="shop_set_report_channel")],
        [InlineKeyboardButton("↪️ بازگشت", callback_data="shop_menu")],
    ])


def report_text():
    st = stats()
    top = st["top_plan"][0] if st["top_plan"] else "—"
    return (
        "📊 <b>گزارش فروش</b>\n\n"
        f"💰 فروش امروز: {_fmt_money(st['today_revenue'])}\n"
        f"📈 فروش ۷ روز اخیر: {_fmt_money(st['week_revenue'])}\n"
        f"🏦 فروش کل: {_fmt_money(st['total_revenue'])}\n\n"
        f"🧾 سفارش پرداخت‌شده: {st['paid_count']}\n"
        f"⏳ در انتظار پرداخت: {st['pending_count']}\n"
        f"🏆 پرفروش‌ترین پلن: {top}"
    )


# ---------------------------------------------------------------- wizard helpers
WIZARD_KEY = "shop_wizard"


def wizard_active(context):
    return bool(context.user_data.get(WIZARD_KEY))


def _wizard_start(context, action, **data):
    context.user_data[WIZARD_KEY] = {"action": action, "step": "input", "data": data}


def _wizard_clear(context):
    context.user_data.pop(WIZARD_KEY, None)


def _to_int(text):
    try:
        return int(str(text).replace(",", "").replace("٬", "").strip())
    except Exception:
        return None


# ---------------------------------------------------------------- handlers
async def show_menu(target, context, edit=True):
    """target: CallbackQuery یا Message"""
    from telegram import InlineKeyboardMarkup
    text = admin_menu_text()
    kb = admin_menu_keyboard()
    if hasattr(target, "edit_message_text"):
        try:
            await target.edit_message_text(text, reply_markup=kb, parse_mode="HTML")
            return
        except Exception as e:
            if "Message is not modified" in str(e):
                return
    msg = getattr(target, "message", target)
    await msg.reply_text(text, reply_markup=kb, parse_mode="HTML")


async def show_plans(query):
    await query.edit_message_text(
        "📦 <b>مدیریت پلن‌ها</b>\n\nروی هر پلن بزنید تا ویرایش شود.",
        reply_markup=plans_keyboard(), parse_mode="HTML",
    )


async def show_plan(query, plan_id):
    plan = get_plan(plan_id)
    if not plan:
        await query.answer("پلن پیدا نشد", show_alert=True)
        return
    await query.edit_message_text(plan_detail_text(plan), reply_markup=plan_detail_keyboard(plan["id"]),
                                  parse_mode="HTML")


async def show_orders(query):
    await query.edit_message_text(orders_text(), reply_markup=orders_keyboard(), parse_mode="HTML")


async def show_settings(query):
    await query.edit_message_text(settings_text(), reply_markup=settings_keyboard(), parse_mode="HTML")


async def show_report(query):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    await query.edit_message_text(
        report_text(),
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("↪️ بازگشت", callback_data="shop_menu")]]),
        parse_mode="HTML",
    )


async def handle_callback(update, context):
    """روتر دکمه‌های شاپ — callback_data هایی که با shop_ شروع می‌شوند."""
    query = update.callback_query
    data = query.data or ""
    try:
        await query.answer()
    except Exception:
        pass

    if data == "shop_menu":
        await show_menu(query, context)
        return True
    if data == "shop_plans":
        await show_plans(query)
        return True
    if data == "shop_orders":
        await show_orders(query)
        return True
    if data == "shop_settings":
        await show_settings(query)
        return True
    if data == "shop_report":
        await show_report(query)
        return True

    if data == "shop_plan_add":
        _wizard_start(context, "add_plan", name="", accounts=None, days=None, price=None)
        await query.edit_message_text("➕ <b>افزودن پلن</b>\n\nنام پلن را بفرستید (مثلاً: تبچی یک ماهه):",
                                      parse_mode="HTML", reply_markup=_step_kb(None))
        return True

    if data.startswith("shop_plan:"):
        await show_plan(query, data.split(":", 1)[1])
        return True

    if data.startswith("shop_plan_toggle:"):
        pid = data.split(":", 1)[1]
        plan = get_plan(pid)
        if plan:
            update_plan(pid, active=not plan.get("active", True))
        await show_plan(query, pid)
        return True

    if data.startswith("shop_plan_del:"):
        pid = data.split(":", 1)[1]
        delete_plan(pid)
        await show_plans(query)
        return True

    for action, field, prompt in (
        ("shop_plan_price", "price", "قیمت جدید را به تومان بفرستید:"),
        ("shop_plan_accounts", "accounts", "تعداد اکانت جدید را بفرستید:"),
        ("shop_plan_days", "days", "مدت جدید را به روز بفرستید:"),
        ("shop_plan_name", "name", "نام جدید پلن را بفرستید:"),
    ):
        if data.startswith(action + ":"):
            pid = data.split(":", 1)[1]
            _wizard_start(context, "edit_plan", plan_id=pid, field=field)
            await query.edit_message_text(f"✏️ {prompt}\n(برای لغو: «لغو»)", reply_markup=_step_kb(None))
            return True

    if data.startswith("shop_order_ok:"):
        oid = data.split(":", 1)[1]
        order = get_order(oid)
        if not order:
            await query.answer("سفارش پیدا نشد (احتمالاً پردازش شده).", show_alert=True)
            await show_orders(query)
            return True
        if order.get("status") != "pending":
            await query.answer("این سفارش قبلاً پردازش شده است.", show_alert=True)
            await show_orders(query)
            return True
        set_order_status(oid, "paid")
        ok = await _grant_order(order, context)
        if not ok:
            # اعطا اشتبا اشتراک نشد — سفارش به حالت در انتظار برمی‌گردد تا ادمین دوباره تلاش کند
            set_order_status(oid, "pending")
            await query.answer("❌ اشتراک فعال نشد! سفارش بازگشت به حالت در انتظار.", show_alert=True)
        else:
            try:
                await context.bot.send_message(
                    chat_id=update.effective_user.id,
                    text=f"✅ سفارش <code>{oid}</code> کاربر {order.get('user_id')} تایید شد و اشتراک فعال شد.",
                    parse_mode="HTML",
                )
            except Exception:
                pass
        await show_orders(query)
        return True

    if data.startswith("shop_order_no:"):
        oid = data.split(":", 1)[1]
        set_order_status(oid, "rejected")
        await show_orders(query)
        return True

    if data == "shop_wizard_cancel":
        wiz = context.user_data.pop(WIZARD_KEY, None) or {}
        action = wiz.get("action")
        if action == "edit_plan":
            await show_plan(query, str((wiz.get("data") or {}).get("plan_id")))
        elif action == "add_plan":
            await show_plans(query)
        elif action:
            await show_settings(query)
        else:
            await show_menu(query, context)
        return True

    if data == "shop_wizard_back":
        if not wizard_active(context):
            await show_menu(query, context)
            return True
        wiz = context.user_data[WIZARD_KEY]
        step = (wiz.get("data") or {}).get("step", "name")
        if wiz.get("action") == "add_plan" and step in ("accounts", "days", "price"):
            prev = {"accounts": "name", "days": "accounts", "price": "days"}[step]
            wiz["data"]["step"] = prev
            prompts = {
                "name": "➕ <b>افزودن پلن</b>\n\nنام پلن را بفرستید (مثلاً: تبچی یک ماهه):",
                "accounts": "👥 تعداد اکانت این پلن را بفرستید:",
                "days": "📅 مدت پلن را به روز بفرستید (مثلاً 30):",
            }
            await query.edit_message_text(prompts[prev], parse_mode="HTML",
                                          reply_markup=_step_kb("shop_wizard_back" if prev != "name" else None))
        else:
            await _wizard_cancel(update, context)
            try:
                await query.message.delete()
            except Exception:
                pass
        return True

    if data == "shop_toggle_open":
        s = get_settings()
        update_settings(shop_open=not s.get("shop_open", True))
        await show_settings(query)
        return True

    if data == "shop_toggle_trial":
        s = get_settings()
        update_settings(trial_enabled=not s.get("trial_enabled", True))
        await show_settings(query)
        return True

    if data == "shop_set_trial_hours":
        _wizard_start(context, "set_trial_hours")
        await query.edit_message_text("⏱ مدت تست را به ساعت بفرستید (مثلاً 6):", reply_markup=_step_kb(None))
        return True

    if data == "shop_set_card":
        _wizard_start(context, "set_card")
        await query.edit_message_text("💳 شماره کارت را بفرستید (یا «حذف» برای پاک کردن):", reply_markup=_step_kb(None))
        return True

    if data == "shop_set_support":
        _wizard_start(context, "set_support")
        await query.edit_message_text("👤 آیدی یا یوزرنام پشتیبانی را بفرستید (مثلاً @support یا 123456789):", reply_markup=_step_kb(None))
        return True

    if data == "shop_set_report_channel":
        _wizard_start(context, "set_report_channel")
        await query.edit_message_text(
            "📣 آیدی/یوزرنم کانال گزارشات را بفرستید (مثلاً @tabchi_reports).\n"
            "ربات باید در این کانال <b>ادمین</b> باشد.\n"
            "برای حذف، «حذف» بفرستید.",
            reply_markup=_step_kb(None)
        )
        return True

    return False


async def _grant_order(order, context):
    """اعطای اشتراک پس از تایید دستی سفارش. True/False برمی‌گرداند."""
    try:
        import logging
        from datetime import datetime as _dt, timedelta as _td
        import pytz as _pytz
        subs = _runtime.get("user_subscriptions")
        save_subs = _runtime.get("save_subscriptions")
        send_rep = _runtime.get("send_report")
        if subs is None or save_subs is None:
            raise RuntimeError("Tapchi runtime not injected via shop.set_runtime()")
        uid = str(order["user_id"])
        cur = subs.get(uid, [])
        if isinstance(cur, dict):
            cur = [cur]
        if not isinstance(cur, list):
            cur = []
        expiry = _dt.now(_pytz.timezone("Asia/Tehran")) + _td(days=int(order.get("days", 30)))
        cur.append({
            "allowed_accounts": int(order.get("accounts", 1)),
            "expiry": expiry.isoformat(),
            "price": int(order.get("price", 0)),
            "total_days": int(order.get("days", 30)),
            "payment_method": "manual_approve",
            "order_id": order["id"],
        })
        subs[uid] = cur
        save_subs()
        if send_rep is not None:
            try:
                await send_rep(context.bot, (
                    f"🛒 <b>تایید سفارش دستی</b>\n"
                    f"👤 کاربر: <code>{uid}</code>\n"
                    f"📦 پلن: {order.get('accounts')} اکانت / {order.get('days')} روز\n"
                    f"💰 مبلغ: {int(order.get('price', 0)):,} تومان"))
            except Exception:
                pass
        try:
            await context.bot.send_message(
                chat_id=int(order["user_id"]),
                text=(f"✅ پرداخت شما تایید شد.\nپلن: {order.get('accounts')} اکانت / {order.get('days')} روز\n"
                      f"⏳ اشتراک شما تا تاریخ {expiry.strftime('%Y-%m-%d')} فعال شد. 🎉"),
            )
        except Exception:
            pass
        return True
    except Exception as e:
        logging.getLogger("shop").error(f"[SHOP] grant_order failed for {order.get('id')}: {e}")
        return False


def _step_kb(back_cb=None, cancel_label="❌ لغو"):
    """Keyboard shown under every wizard prompt: back to the previous step (if any) + cancel."""
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    rows = []
    if back_cb:
        rows.append([InlineKeyboardButton("🔙 بازگشت به مرحله قبل", callback_data=back_cb)])
    rows.append([InlineKeyboardButton(cancel_label, callback_data="shop_wizard_cancel")])
    return InlineKeyboardMarkup(rows)


def _back_kb(cb):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data=cb)]])


_CANCEL_WORDS = ("لغو", "cancel", "/cancel", "انصراف", "exit")
_BACK_WORDS = ("بازگشت", "back", "قبلی")


async def _wizard_back(update, context):
    """'back' inside add_plan: step one stage back and re-ask that prompt."""
    wiz = context.user_data.get(WIZARD_KEY) or {}
    data = wiz.get("data") or {}
    step = data.get("step", "name")
    if wiz.get("action") == "add_plan" and step in ("accounts", "days", "price"):
        prev = {"accounts": "name", "days": "accounts", "price": "days"}[step]
        data["step"] = prev
        prompts = {
            "name": "📝 نام پلن را بفرستید:",
            "accounts": "👥 تعداد اکانت این پلن را بفرستید:",
            "days": "📅 مدت پلن را به روز بفرستید (مثلاً 30):",
        }
        await update.message.reply_text(prompts[prev], reply_markup=_step_kb(
            "shop_wizard_back" if prev != "name" else None))
        return True
    # any other wizard step: cancel back to its panel
    return await _wizard_cancel(update, context)


async def _wizard_cancel(update, context):
    wiz = context.user_data.pop(WIZARD_KEY, None) or {}
    action = wiz.get("action")
    back = {"add_plan": "shop_plans", "edit_plan": None, "set_trial_hours": "shop_settings",
            "set_card": "shop_settings", "set_support": "shop_settings", "set_report_channel": "shop_settings"}
    cb = back.get(action)
    if action == "edit_plan":
        cb = "shop_plan:%s" % (wiz.get("data") or {}).get("plan_id")
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    await update.message.reply_text("❌ لغو شد.", reply_markup=InlineKeyboardMarkup(
        [[InlineKeyboardButton("🔙 بازگشت", callback_data=cb or "shop_menu")]]))
    return True


async def handle_text(update, context):
    """ورودی متنی ویزارد فروشگاه. اگر ویزارد فعال نبود False برمی‌گرداند."""
    if not wizard_active(context):
        return False
    wiz = context.user_data[WIZARD_KEY]
    text = (update.message.text or "").strip()
    action = wiz.get("action")
    low = text.lower()
    if low in _CANCEL_WORDS:
        return await _wizard_cancel(update, context)
    if low in _BACK_WORDS:
        return await _wizard_back(update, context)

    if action == "add_plan":
        data = wiz.setdefault("data", {})
        step = data.get("step", "name")
        if step == "name":
            data["name"] = text
            data["step"] = "accounts"
            await update.message.reply_text("👥 تعداد اکانت این پلن را بفرستید:", reply_markup=_step_kb("shop_wizard_back"))
            return True
        if step == "accounts":
            val = _to_int(text)
            if val is None or val <= 0:
                await update.message.reply_text("❌ عدد معتبر بفرستید.", reply_markup=_step_kb("shop_wizard_back"))
                return True
            data["accounts"] = val
            data["step"] = "days"
            await update.message.reply_text("📅 مدت پلن را به روز بفرستید (مثلاً 30):", reply_markup=_step_kb("shop_wizard_back"))
            return True
        if step == "days":
            val = _to_int(text)
            if val is None or val <= 0:
                await update.message.reply_text("❌ عدد معتبر بفرستید.", reply_markup=_step_kb("shop_wizard_back"))
                return True
            data["days"] = val
            data["step"] = "price"
            await update.message.reply_text("💰 قیمت پلن را به تومان بفرستید:", reply_markup=_step_kb("shop_wizard_back"))
            return True
        if step == "price":
            val = _to_int(text)
            if val is None or val <= 0:
                await update.message.reply_text("❌ عدد معتبر بفرستید.", reply_markup=_step_kb("shop_wizard_back"))
                return True
            plan = add_plan(data["name"], data["accounts"], data["days"], val)
            _wizard_clear(context)
            await update.message.reply_text(
                f"✅ پلن «{plan['name']}» با {plan['accounts']} اکانت / {plan['days']} روز / "
                f"{plan['price']:,} تومان اضافه شد.",
                reply_markup=_back_kb("shop_plans")
            )
            return True

    if action == "edit_plan":
        field = wiz["data"]["field"]
        pid = wiz["data"]["plan_id"]
        if field == "name":
            update_plan(pid, name=text)
        else:
            val = _to_int(text)
            if val is None or val <= 0:
                await update.message.reply_text("❌ عدد معتبر بفرستید.", reply_markup=_step_kb(None))
                return True
            update_plan(pid, **{field: val})
        _wizard_clear(context)
        plan = get_plan(pid)
        await update.message.reply_text(f"✅ ذخیره شد.\n{plan_detail_text(plan)}", parse_mode="HTML",
            reply_markup=_back_kb(f"shop_plan:{pid}"))
        return True

    if action == "set_trial_hours":
        val = _to_int(text)
        if val is None or val <= 0:
            await update.message.reply_text("❌ عدد معتبر بفرستید.", reply_markup=_step_kb(None))
            return True
        update_settings(trial_hours=val)
        _wizard_clear(context)
        await update.message.reply_text(f"✅ مدت تست روی {val} ساعت تنظیم شد.", reply_markup=_back_kb("shop_settings"))
        return True

    if action == "set_card":
        if text.strip() in ("حذف", "delete", "-"):
            update_settings(card_number="", card_owner="")
            _wizard_clear(context)
            await update.message.reply_text("✅ شماره کارت پاک شد.", reply_markup=_back_kb("shop_settings"))
            return True
        if len(text.replace(" ", "")) < 8:
            await update.message.reply_text("❌ شماره کارت معتبر نیست؛ دوباره بفرستید.", reply_markup=_step_kb(None))
            return True
        update_settings(card_number=text.strip())
        _wizard_clear(context)
        await update.message.reply_text("✅ شماره کارت ذخیره شد.", reply_markup=_back_kb("shop_settings"))
        return True

    if action == "set_support":
        val = text.strip()
        if val in ("حذف", "delete", "-"):
            update_settings(support_id="")
            _wizard_clear(context)
            await update.message.reply_text("✅ آیدی پشتیبانی پاک شد.", reply_markup=_back_kb("shop_settings"))
            return True
        if val and not val.startswith("@") and not val.lstrip("-").isdigit():
            await update.message.reply_text("❌ باید @yuzername یا آیدی عددی باشد؛ دوباره بفرستید.", reply_markup=_step_kb(None))
            return True
        update_settings(support_id=val)
        _wizard_clear(context)
        await update.message.reply_text("✅ آیدی پشتیبانی ذخیره شد.", reply_markup=_back_kb("shop_settings"))
        return True

    if action == "set_report_channel":
        val = text.strip()
        if val in ("حذف", "delete", "-"):
            update_settings(report_channel="")
            _wizard_clear(context)
            await update.message.reply_text("✅ کانال گزارشات پاک شد؛ گزارش‌ها ارسال نخواهد شد.", reply_markup=_back_kb("shop_settings"))
            return True
        if val.startswith("@"):
            val = val[1:]
        ok = val.isalnum() or (val.startswith("-") and val.lstrip("-").isdigit())
        if not ok:
            await update.message.reply_text("❌ نام کاربری کانال معتبر نیست (حروف/عدد، یا آیدی -100...):", reply_markup=_step_kb(None))
            return True
        update_settings(report_channel=val)
        _wizard_clear(context)
        await update.message.reply_text(
            f"✅ کانال گزارشات تنظیم شد: <code>{val}</code>\n"
            "یادآوری: ربات را در کانال ادمین کنید، وگرنه گزارش‌ها ارسال نمی‌شوند."
        )
        return True

    _wizard_clear(context)
    return False
