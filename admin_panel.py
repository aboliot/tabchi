import asyncio
import logging
import os
import json
try:
    import db as _db
except Exception:
    _db = None
from datetime import datetime
import sys
import pytz
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup
from telegram.ext import ContextTypes

# Import from main file
ADMIN_ID = int(os.getenv("ADMIN_ID", "5635247680"))

def _is_admin(user_id) -> bool:
    """Primary admin or any extra admin (kv admin_ids.json via extras). Fallback: primary only."""
    try:
        import extras
        return extras.is_admin(user_id)
    except Exception:
        return int(user_id) == ADMIN_ID

# Glass-like admin panel styling
GLASS_PANEL_STYLE = {
    "header": "🔷 <b>پنل مدیریت شیشه‌ای تبچی</b> 🔷",
    "footer": "⚡️ <b>تبچی پیشرفته</b> | نسخه ۲.۰ | طراحی شده با ❤️",
    "section_start": "🔹 <b>",
    "section_end": "</b> 🔹",
    "item_bullet": "• ",
    "highlight_start": "<code>",
    "highlight_end": "</code>",
    "warning": "⚠️ ",
    "success": "✅ ",
    "error": "❌ ",
    "info": "ℹ️ "
}

# Enhanced logging function
def admin_log(message, level="INFO", user_id=None):
    """Log messages with enhanced formatting for admin panel"""
    timestamp = datetime.now(pytz.timezone("Asia/Tehran")).strftime("%Y-%m-%d %H:%M:%S")
    user_info = f"[USER:{user_id}] " if user_id else ""
    log_message = f"[{timestamp}] [{level}] {user_info}{message}"
    
    if level == "ERROR":
        logging.error(log_message)
    elif level == "WARNING":
        logging.warning(log_message)
    else:
        logging.info(log_message)
    
    # Store in admin logs file
    try:
        os.makedirs("data/admin_logs", exist_ok=True)
        log_file = f"data/admin_logs/admin_{datetime.now().strftime('%Y-%m-%d')}.log"
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(log_message + "\n")
    except Exception as e:
        logging.error(f"Failed to write to admin log file: {e}")

    # Audit trail: change-describing lines are mirrored into the kv audit ring (extras.audit_from_log).
    try:
        import extras
        extras.audit_from_log(message, who=user_id)
    except Exception:
        pass

    # Audit trail: change-describing lines are mirrored into the kv audit ring (extras.audit_from_log).
    try:
        import extras
        extras.audit_from_log(message, who=user_id)
    except Exception:
        pass

# Helper function to create glass-like formatted sections
def format_glass_section(title, content):
    """Format a section with glass-like styling"""
    return f"\n{GLASS_PANEL_STYLE['section_start']}{title}{GLASS_PANEL_STYLE['section_end']}\n\n{content}\n"

# Helper function to format statistics
def format_stats(stats_dict):
    """Format statistics dictionary into readable text"""
    result = ""
    for key, value in stats_dict.items():
        result += f"{GLASS_PANEL_STYLE['item_bullet']}{key}: {GLASS_PANEL_STYLE['highlight_start']}{value}{GLASS_PANEL_STYLE['highlight_end']}\n"
    return result

# Main admin panel handler
async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle the /admin command and display the glass-like admin panel"""
    user_id = update.effective_user.id
    
    # Check if user is admin
    if not _is_admin(user_id):
        message_text = f"{GLASS_PANEL_STYLE['error']}شما دسترسی به پنل مدیریت را ندارید."
        
        # Handle both callback query and regular message
        query = getattr(update, "callback_query", None)
        if query:
            await query.answer("دسترسی غیرمجاز", show_alert=True)
            try:
                await query.edit_message_text(message_text, parse_mode="HTML")
            except:
                await query.message.reply_text(message_text, parse_mode="HTML")
        else:
            await update.message.reply_text(message_text, parse_mode="HTML")
        admin_log(f"Unauthorized access attempt to admin panel", "WARNING", user_id)
        return
    
    # Log admin panel access
    admin_log(f"Admin panel accessed", "INFO", user_id)
    
    # Get system stats
    try:
        import psutil
        memory = psutil.virtual_memory()
        memory_usage = f"{memory.percent}%"
        cpu_usage = f"{psutil.cpu_percent()}%"
        disk = psutil.disk_usage('/')
        disk_usage = f"{disk.percent}%"
    except ImportError:
        memory_usage = "N/A"
        cpu_usage = "N/A"
        disk_usage = "N/A"
    
    # Get bot stats
    try:
        if _db is not None:
            subscriptions = _db.load("data/subscriptions.json", {})
        else:
            with open("data/subscriptions.json", "r", encoding="utf-8") as f:
                subscriptions = json.load(f)
        total_users = len(subscriptions)
        
        # Count active subscriptions
        active_subs = 0
        tehran = pytz.timezone("Asia/Tehran")
        now = datetime.now(tehran)
        
        for user_subs in subscriptions.values():
            if isinstance(user_subs, dict):
                user_subs = [user_subs]
            
            for sub in user_subs:
                try:
                    expiry = datetime.fromisoformat(sub["expiry"])
                    if expiry.tzinfo is None:
                        expiry = tehran.localize(expiry)
                    else:
                        expiry = expiry.astimezone(tehran)
                    if expiry > now:
                        active_subs += 1
                except:
                    continue
    except:
        total_users = 0
        active_subs = 0
    
    # Count total accounts (sessions with real entities)
    try:
        session_dir = "data/sessions"
        if os.path.exists(session_dir):
            import sqlite3 as _sq
            total_accounts = 0
            for _f in os.listdir(session_dir):
                if not _f.endswith('.session'):
                    continue
                try:
                    _c = _sq.connect(os.path.join(session_dir, _f))
                    _n = _c.execute('select count(*) from entities').fetchone()[0]
                    _c.close()
                    if _n > 0:
                        total_accounts += 1
                except Exception:
                    pass
        else:
            total_accounts = 0
    except:
        total_accounts = 0

    # Override total_users with the REAL count = union of users in accounts/balances/subscriptions
    try:
        def _load_u(p, default):
            try:
                if _db is not None:
                    return _db.load(p, default) or default
                if os.path.exists(p):
                    with open(p, "r", encoding="utf-8") as _f:
                        return json.load(_f) or default
            except Exception:
                pass
            return default
        _subs = _load_u("data/subscriptions.json", {})
        _bal = _load_u("data/balances_tapchi.json", {})
        _acc = _load_u("data/tapchi_accounts.json", {})
        _u = set()
        for _src in (_subs, _bal, _acc):
            for _k in _src.keys():
                if str(_k).lstrip("-").isdigit():
                    _u.add(str(_k))
        total_users = len(_u)
    except Exception:
        pass
    
    # Create admin panel message
    message = f"{GLASS_PANEL_STYLE['header']}\n\n"
    
    # Add system stats section
    message += f"{GLASS_PANEL_STYLE['section_start']}وضعیت سیستم{GLASS_PANEL_STYLE['section_end']}\n\n"
    message += f"{GLASS_PANEL_STYLE['item_bullet']}حافظه: {GLASS_PANEL_STYLE['highlight_start']}{memory_usage}{GLASS_PANEL_STYLE['highlight_end']}\n"
    message += f"{GLASS_PANEL_STYLE['item_bullet']}پردازنده: {GLASS_PANEL_STYLE['highlight_start']}{cpu_usage}{GLASS_PANEL_STYLE['highlight_end']}\n"
    message += f"{GLASS_PANEL_STYLE['item_bullet']}دیسک: {GLASS_PANEL_STYLE['highlight_start']}{disk_usage}{GLASS_PANEL_STYLE['highlight_end']}\n"
    message += f"{GLASS_PANEL_STYLE['item_bullet']}زمان اجرا: {GLASS_PANEL_STYLE['highlight_start']}{context.bot_data.get('uptime', 'نامشخص')}{GLASS_PANEL_STYLE['highlight_end']}\n\n"
    
    # Add bot stats section
    message += f"{GLASS_PANEL_STYLE['section_start']}آمار ربات{GLASS_PANEL_STYLE['section_end']}\n\n"
    message += f"{GLASS_PANEL_STYLE['item_bullet']}کل کاربران: {GLASS_PANEL_STYLE['highlight_start']}{total_users}{GLASS_PANEL_STYLE['highlight_end']}\n"
    message += f"{GLASS_PANEL_STYLE['item_bullet']}اشتراک‌های فعال: {GLASS_PANEL_STYLE['highlight_start']}{active_subs}{GLASS_PANEL_STYLE['highlight_end']}\n"
    message += f"{GLASS_PANEL_STYLE['item_bullet']}تعداد اکانت‌ها: {GLASS_PANEL_STYLE['highlight_start']}{total_accounts}{GLASS_PANEL_STYLE['highlight_end']}\n"
    message += f"{GLASS_PANEL_STYLE['item_bullet']}پیام‌های امروز: {GLASS_PANEL_STYLE['highlight_start']}{context.bot_data.get('daily_messages', 0)}{GLASS_PANEL_STYLE['highlight_end']}\n\n"
    
    # Create admin panel keyboard with organized layout
    keyboard = [
        [InlineKeyboardButton("🛍 فروشگاه تبچی", callback_data="shop_menu")],
        [InlineKeyboardButton("💰 افزایش موجودی", callback_data="admin_finance_add"),
         InlineKeyboardButton("💸 کاهش موجودی", callback_data="admin_finance_cut")],
        [InlineKeyboardButton("📊 گزارش مالی", callback_data="admin_finance_report"),
         InlineKeyboardButton("🔧 حالت تعمیر", callback_data="admin_settings_maintenance")],
        [InlineKeyboardButton("💳 کارت به کارت (شارژ دستی)", callback_data="admin_card")],
        [InlineKeyboardButton("🎨 رنگ دکمه‌ها", callback_data="admin_ui")],
        [InlineKeyboardButton("➕ افزودن اشتراک", callback_data="admin_sub_add"), 
         InlineKeyboardButton("➖ کاهش اشتراک", callback_data="admin_sub_remove")],
        [InlineKeyboardButton("👁‍🗨 مشاهده اشتراک", callback_data="admin_sub_list"),
         InlineKeyboardButton("📱 وضعیت اکانت‌ها", callback_data="admin_accounts_check")],
        [InlineKeyboardButton("⛔️ اکانت‌های محدود", callback_data="admin_accounts_limited"),
         InlineKeyboardButton("🗑 حذف اکانت", callback_data="admin_accounts_delete")],
        [InlineKeyboardButton("📈 آمار کاربران", callback_data="admin_stats_users"),
         InlineKeyboardButton("📨 آمار پیام‌ها", callback_data="admin_stats_messages")],
        [InlineKeyboardButton("📣 گروه گزارشات", callback_data="admin_report"),
         InlineKeyboardButton("📱 جوین اجباری", callback_data="admin_global_join")],
        [InlineKeyboardButton("🗄 بکاپ دیتابیس", callback_data="admin_backup_now"),
         InlineKeyboardButton("📊 آخرین بکاپ", callback_data="admin_backup_last")],
        [InlineKeyboardButton("💾 بکاپ کامل", callback_data="admin_backup_full"),
         InlineKeyboardButton("📥 ریستور بکاپ", callback_data="admin_restore_pick")],
        [InlineKeyboardButton("🎫 مدیریت تیکت‌ها", callback_data="admin_tickets")],
        [InlineKeyboardButton("📢 ارسال همگانی", callback_data="admin_broadcast_text"),
         InlineKeyboardButton("🔀 فوروارد همگانی", callback_data="admin_broadcast_forward")],
        [InlineKeyboardButton("🧾 لاگ تغییرات", callback_data="admin_audit"),
         InlineKeyboardButton("📤 خروجی تنظیمات", callback_data="admin_export")],
        [InlineKeyboardButton("👥 مدیران", callback_data="admin_list")],
        [InlineKeyboardButton("🔄 بروزرسانی", callback_data="admin_refresh")],
        [InlineKeyboardButton("🏠 بازگشت به منوی اصلی", callback_data="start_menu")]
    ]
    
    # Add footer
    message += f"{GLASS_PANEL_STYLE['footer']}"
    
    # Send or edit the admin panel
    query = getattr(update, "callback_query", None)
    if query:
        try:
            await query.edit_message_text(
                message,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode="HTML"
            )
        except:
            await query.message.reply_text(
                message,
                reply_markup=InlineKeyboardMarkup(keyboard),
                parse_mode="HTML"
            )
    else:
        await update.message.reply_text(
            message,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode="HTML"
        )




# ---------------------------------------------------------------- audit / export / admins
def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def _edit_or_reply(q, update, txt, kb_rows):
    kb = InlineKeyboardMarkup(kb_rows)
    if q:
        try:
            await q.edit_message_text(txt, parse_mode="HTML", reply_markup=kb)
        except Exception:
            await q.message.reply_text(txt, parse_mode="HTML", reply_markup=kb)
    else:
        await update.message.reply_text(txt, parse_mode="HTML", reply_markup=kb)


async def admin_audit_view(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """🧾 last 25 change records (old -> new, who, when)."""
    q = getattr(update, "callback_query", None)
    uid = update.effective_user.id
    if not _is_admin(uid):
        if q:
            await q.answer("⛔ غیرمجاز", show_alert=True)
        return
    try:
        import extras
        rows = extras.recent_audit(25)
        if not rows:
            txt = "🧾 <b>لاگ تغییرات</b>\n\nهنوز چیزی ثبت نشده است."
        else:
            _lines = ["🧾 <b>آخرین تغییرات (%d)</b>\n" % len(rows)]
            for r in rows:
                _o = r.get("old") or "—"
                _n = r.get("new") or "—"
                _lines.append(
                    "• <code>%s</code> <b>%s</b>\n   از: %s\n   به: %s\n   توسط: <code>%s</code>%s"
                    % (r.get("at", ""), _esc(r.get("action", "")), _esc(_o), _esc(_n), r.get("who", ""),
                       ("\n   📝 " + _esc(r["note"])) if r.get("note") else ""))
            txt = "\n\n".join(_lines)
    except Exception as e:
        txt = "🧾 خطا در خواندن لاگ: %s" % e
    await _edit_or_reply(q, update, txt[:4000], [[InlineKeyboardButton("🔙 پنل ادمین", callback_data="admin_refresh")]])


async def admin_export_settings(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """📤 JSON of every kv store (audit history excluded)."""
    q = getattr(update, "callback_query", None)
    uid = update.effective_user.id
    if not _is_admin(uid):
        if q:
            await q.answer("⛔ غیرمجاز", show_alert=True)
        return
    try:
        import extras
        import io
        _name, _txt = extras.export_settings()
        if _name is None:
            await update.effective_chat.send_message("❌ خروجی گرفتن ناموفق بود: %s" % _txt)
            return
        await update.effective_chat.send_document(
            document=io.BytesIO(_txt.encode("utf-8")), filename=_name,
            caption="📤 خروجی تنظیمات (بدون لاگ تغییرات)")
        admin_log("Settings exported to JSON", "INFO", uid)
    except Exception as e:
        logging.warning("[EXPORT] failed: %s" % e)
        if q:
            try:
                await q.answer("❌ ناموفق: %s" % e, show_alert=True)
            except Exception:
                pass


async def admin_list_view(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """👥 list admins + how to add/remove."""
    q = getattr(update, "callback_query", None)
    uid = update.effective_user.id
    if not _is_admin(uid):
        if q:
            await q.answer("⛔ غیرمجاز", show_alert=True)
        return
    try:
        import extras
        ids = extras.admin_ids()
    except Exception:
        ids = [ADMIN_ID]
    _rows = ["👥 <b>مدیران ربات</b>\n\n"]
    for _a in ids:
        _rows.append("• <code>%d</code>%s\n" % (_a, " 👑 (اصلی)" if _a == ADMIN_ID else ""))
    _rows.append("\n➕ افزودن: دکمهٔ زیر را بزنید و آیدی عددی بفرستید.\n➖ حذف: <code>/deladmin آیدی</code>")
    txt = "".join(_rows)
    kb = [[InlineKeyboardButton("➕ افزودن مدیر", callback_data="admin_add_prompt")],
          [InlineKeyboardButton("🔙 پنل ادمین", callback_data="admin_refresh")]]
    await _edit_or_reply(q, update, txt, kb)


async def admin_add_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not _is_admin(update.effective_user.id):
        await q.answer("⛔ غیرمجاز", show_alert=True)
        return
    context.user_data["admin_await_id"] = True
    try:
        await q.edit_message_text("➕ <b>افزودن مدیر</b>\n\nآیدی عددی کاربر را بفرستید:\n(برای لغو «لغو» را بفرستید)", parse_mode="HTML")
    except Exception:
        pass


async def admin_list_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Called from the main text handler when admin_await_id is set."""
    uid = update.effective_user.id
    if not _is_admin(uid):
        return
    txt = (update.message.text or "").strip()
    context.user_data.pop("admin_await_id", None)
    if txt.lower() in ("لغو", "cancel", "/cancel"):
        await update.message.reply_text("❌ لغو شد.", reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_admins")]]))
        return
    if not txt.lstrip("-").isdigit():
        await update.message.reply_text("❌ آیدی باید عددی باشد. دوباره بفرستید یا بازگشت:", reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_admins")]]))
        return
    target = int(txt)
    try:
        import extras
        before = set(extras.admin_ids())
        extras.add_admin(target)
        added = target not in before
    except Exception:
        added = False
    if added:
        await update.message.reply_text("✅ <code>%d</code> مدیر شد." % target, parse_mode="HTML")
    else:
        await update.message.reply_text("⚠️ این کاربر قبلاً مدیر است.")


def register_extras_handlers(app):
    """Register the audit/export/admin-list callbacks + the text step. Call once from main()."""
    from telegram.ext import CallbackQueryHandler, MessageHandler, filters
    app.add_handler(CallbackQueryHandler(admin_audit_view, pattern=r"^admin_audit$"))
    app.add_handler(CallbackQueryHandler(admin_export_settings, pattern=r"^admin_export$"))
    app.add_handler(CallbackQueryHandler(admin_list_view, pattern=r"^admin_list$"))
    app.add_handler(CallbackQueryHandler(admin_add_prompt, pattern=r"^admin_add_prompt$"))

    async def _cmd_addadmin(update, context):
        if not _is_admin(update.effective_user.id):
            return
        if not context.args or not context.args[0].lstrip("-").isdigit():
            await update.message.reply_text("❌ استفاده: /addadmin آیدی")
            return
        try:
            import extras
            before = set(extras.admin_ids())
            extras.add_admin(int(context.args[0]))
            ok = int(context.args[0]) not in before
        except Exception:
            ok = False
        await update.message.reply_text("✅ مدیر اضافه شد." if ok else "⚠️ قبلاً مدیر بوده.")

    async def _cmd_deladmin(update, context):
        if not _is_admin(update.effective_user.id):
            return
        if not context.args or not context.args[0].lstrip("-").isdigit():
            await update.message.reply_text("❌ استفاده: /deladmin آیدی")
            return
        try:
            import extras
            done = extras.remove_admin(int(context.args[0]))
        except Exception:
            done = False
        await update.message.reply_text("✅ حذف شد." if done else "⛔ مدیر اصلی قابل حذف نیست یا خطا رخ داد.")

    from telegram.ext import CommandHandler
    app.add_handler(CommandHandler("addadmin", _cmd_addadmin))
    app.add_handler(CommandHandler("deladmin", _cmd_deladmin))

# ---------------------------------------------------------------- card-to-card
async def admin_card_settings(update, context):
    """Admin: view and edit the bank-card used for manual deposits."""
    query = update.callback_query
    import card_store as cs
    cfg = cs.load_config()
    reqs = cs.load_requests()
    pending = [r for r in reqs.values() if r.get("status") == "pending"]
    num = cs.group_card(cfg.get("card_number"))
    st = "✅ فعال" if cfg.get("enabled", True) else "⛔️ غیرفعال"
    msg = (f"{GLASS_PANEL_STYLE['header']}\n\n"
           f"{GLASS_PANEL_STYLE['section_start']}💳 کارت به کارت{GLASS_PANEL_STYLE['section_end']}\n\n"
           f"• شماره کارت: {GLASS_PANEL_STYLE['highlight_start']}{num}{GLASS_PANEL_STYLE['highlight_end']}\n"
           f"• صاحب کارت: {GLASS_PANEL_STYLE['highlight_start']}{cfg.get('card_holder') or '—'}{GLASS_PANEL_STYLE['highlight_end']}\n"
           f"• بانک: {GLASS_PANEL_STYLE['highlight_start']}{cfg.get('bank') or '—'}{GLASS_PANEL_STYLE['highlight_end']}\n"
           f"• حداقل مبلغ: {GLASS_PANEL_STYLE['highlight_start']}{int(cfg.get('min_amount') or 0):,} تومان{GLASS_PANEL_STYLE['highlight_end']}\n"
           f"• حداکثر مبلغ: {GLASS_PANEL_STYLE['highlight_start']}{int(cfg.get('max_amount') or 0):,} تومان{GLASS_PANEL_STYLE['highlight_end']}\n"
           f"• وضعیت: {GLASS_PANEL_STYLE['highlight_start']}{st}{GLASS_PANEL_STYLE['highlight_end']}\n"
           f"• درخواستهای در انتظار: {GLASS_PANEL_STYLE['highlight_start']}{len(pending)}{GLASS_PANEL_STYLE['highlight_end']}\n\n"
           f"با هر دکمهٔ ویرایش، مقدار فعلی پاک می‌شود؛ مقدار جدید را تایپ کنید. برای لغو «لغو» بنویسید.\n\n"
           f"{GLASS_PANEL_STYLE['footer']}")
    kb = [
        [InlineKeyboardButton("✏️ شماره کارت", callback_data="admin_card_edit:number"),
         InlineKeyboardButton("✏️ نام صاحب کارت", callback_data="admin_card_edit:holder")],
        [InlineKeyboardButton("✏️ بانک", callback_data="admin_card_edit:bank"),
         InlineKeyboardButton("⛔️/✅ فعال/غیرفعال", callback_data="admin_card_toggle")],
        [InlineKeyboardButton("✏️ حداقل مبلغ", callback_data="admin_card_edit:min"),
         InlineKeyboardButton("✏️ حداکثر مبلغ", callback_data="admin_card_edit:max")],
        [InlineKeyboardButton("📥 درخواست‌های اخیر", callback_data="admin_card_reqs")],
        [InlineKeyboardButton("🔙 بازگشت", callback_data="admin_refresh")],
    ]
    try:
        await query.edit_message_text(msg, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
    except Exception:
        await query.message.reply_text(msg, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")


async def admin_card_recs(update, context):
    """Admin: list recent card deposit requests (read-only)."""
    query = update.callback_query
    import card_store as cs
    reqs = cs.load_requests()
    rows = sorted(reqs.values(), key=lambda r: r.get("created_at") or "", reverse=True)[:10]
    if not rows:
        body = "هنوز درخواستی ثبت نشده."
    else:
        body = "\n".join(
            f"{m} <code>#{i}</code> | کاربر <code>{r['user_id']}</code> | {int(r.get('amount') or 0):,} تومان | {r.get('created_at') or '-'}"
            for i, r in sorted(((k, v) for k, v in reqs.items()), key=lambda kv: kv[1].get("created_at") or "", reverse=True)[:10]
            for m in [{"pending": "⏳", "approved": "✅", "rejected": "❌", "awaiting_receipt": "🧾"}.get(r.get("status"), "؟")])
    msg = (f"{GLASS_PANEL_STYLE['header']}\n\n"
           f"{GLASS_PANEL_STYLE['section_start']}📥 درخواست‌های کارت به کارت{GLASS_PANEL_STYLE['section_end']}\n\n"
           f"{body}\n\n"
           f"تایید/رد از طریق پیام‌های ارسال‌شده برای شما انجام می‌شود.\n\n"
           f"{GLASS_PANEL_STYLE['footer']}")
    kb = [[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_card")]]
    try:
        await query.edit_message_text(msg, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
    except Exception:
        await query.message.reply_text(msg, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")


async def admin_card_edit_start(update, context, field):
    """Ask admin to type a new value for a card field."""
    query = update.callback_query
    hints = {
        "number": "شمارهٔ کارت (۱۶ رقم) را تایپ کنید",
        "holder": "نام و نام خانوادگی صاحب کارت را تایپ کنید",
        "bank": "نام بانک را تایپ کنید",
        "min": "حداقل مبلغ (تومان) را تایپ کنید",
        "max": "حداکثر مبلغ (تومان) را تایپ کنید",
    }
    context.user_data["admin_card_edit"] = field
    await query.edit_message_text(
        f"{GLASS_PANEL_STYLE['header']}\n\n✏️ ویرایش: {hints.get(field, field)}\n\n"
        f"برای لغو «لغو» بنویسید.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_card")]]),
        parse_mode="HTML")


async def admin_card_text_input(update, context):
    """Validate and save the typed value for the selected card field."""
    import card_store as cs
    field = context.user_data.pop("admin_card_edit", None)
    txt = (update.message.text or "").strip()
    if txt.lower() in ("لغو", "انصراف", "cancel"):
        await update.message.reply_text("❌ لغو شد.", reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_card")]]))
        return
    cfg = cs.load_config()
    if field == "number":
        d = cs.only_digits(txt)
        if len(d) != 16:
            await update.message.reply_text("❌ شماره کارت باید ۱۶ رقم باشد.", reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_card")]]))
            return
        cfg["card_number"] = d
        cfg["enabled"] = True
        note = f"کارت جدید ثبت شد: {cs.group_card(d)}"
    elif field == "holder":
        cfg["card_holder"] = txt[:60]
        note = "نام صاحب کارت ذخیره شد"
    elif field == "bank":
        cfg["bank"] = txt[:30]
        note = "بانک ذخیره شد"
    elif field in ("min", "max"):
        d = cs.only_digits(txt)
        if not d:
            await update.message.reply_text("❌ فقط عدد وارد کنید.", reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_card")]]))
            return
        v = int(d)
        if field == "min" and v < 1000:
            await update.message.reply_text("❌ حداقل مبلغ خیلی کم است (حداقل ۱,۰۰۰ تومان).", reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_card")]]))
            return
        cfg["min_amount" if field == "min" else "max_amount"] = v
        note = f"{'حداقل' if field=='min' else 'حداکثر'} مبلغ: {v:,} تومان"
    else:
        return
    cs.save_config(cfg)
    admin_log(f"Card-to-card settings updated: field={field}", "INFO", update.effective_user.id)
    await update.message.reply_text(f"✅ {note}", reply_markup=InlineKeyboardMarkup(
        [[InlineKeyboardButton("🔙 بازگشت به تنظیمات کارت", callback_data="admin_card")]]))



# ---------------------------------------------------------------- button colours
def _ui_catalog():
    cat_file = os.path.join("data", "ui_button_catalog.json")
    try:
        if _db is not None:
            return _db.load(cat_file, []) or []
        with open(cat_file, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def _ui_groups():
    groups, order = {}, []
    for idx, it in enumerate(_ui_catalog()):
        g = it.get("group") or "سایر"
        if g not in groups:
            groups[g] = []
            order.append(g)
        groups[g].append((idx, it))
    return [(g, groups[g]) for g in order]


def _fa_num(n):
    """Latin digits -> Persian digits (for a cleaner Persian UI)."""
    return str(n).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def _ui_page(context, page):
    """Flat list of every inline button — two per row, 20 per page."""
    import ui_theme
    catalog = _ui_catalog()
    th = ui_theme.load_theme(force=True)
    ov = th.get("overrides") or {}
    per = 20
    pages = max(1, (len(catalog) + per - 1) // per)
    page = int(page) % pages
    context.user_data["ui_page"] = page
    rows = []
    for idx, it in enumerate(catalog[page * per:(page + 1) * per], start=page * per):
        cb = it.get("cb") or ""
        st = ov.get(cb) or ""
        mark = ui_theme.STYLE_EMOJI.get(st, "⚪️") if st else "⚪️"
        label = (it.get("label") or cb)[:24]
        rows.append(InlineKeyboardButton(f"{mark} {label}", callback_data=f"admin_ui_pick:{idx}"))
    kb = [rows[i:i + 2] for i in range(0, len(rows), 2)]
    if pages > 1:
        kb.append([
            InlineKeyboardButton("‹", callback_data=f"admin_ui_page:{(page - 1) % pages}"),
            InlineKeyboardButton(f"{_fa_num(page + 1)} / {_fa_num(pages)}", callback_data="noop"),
            InlineKeyboardButton("›", callback_data=f"admin_ui_page:{(page + 1) % pages}"),
        ])
    kb.append([
        InlineKeyboardButton("🔙 بازگشت به پنل", callback_data="admin_refresh"),
    ])
    msg = (f"🎨 <b>رنگ دکمه‌ها</b>\n\n"
           f"روی هر دکمه بزن، بعد رنگش را انتخاب کن.\n\n"
           f"⚪️ پیش‌فرض   🔵 آبی   🟢 سبز   🔴 قرمز\n\n"
           f"<i>{_fa_num(len(catalog))} دکمه · صفحه {_fa_num(page + 1)} از {_fa_num(pages)}</i>")
    return msg, InlineKeyboardMarkup(kb)


def _ui_list(context):
    return _ui_page(context, context.user_data.get("ui_page", 0) or 0)


async def admin_ui_cat(update, context, gi=0, page=0):
    """Legacy alias kept for old messages: flat page instead of categories."""
    query = update.callback_query
    msg, kb = _ui_page(context, page)
    try:
        await query.edit_message_text(msg, reply_markup=kb, parse_mode="HTML")
    except Exception:
        await query.message.reply_text(msg, reply_markup=kb, parse_mode="HTML")


async def admin_ui_settings(update, context):
    query = update.callback_query
    msg, kb = _ui_list(context)
    try:
        await query.edit_message_text(msg, reply_markup=kb, parse_mode="HTML")
    except Exception:
        await query.message.reply_text(msg, reply_markup=kb, parse_mode="HTML")


async def admin_ui_role_pick(update, context, role):
    import ui_theme
    query = update.callback_query
    th = ui_theme.load_theme(force=True)
    cur = (th.get("roles") or {}).get(role, "")
    kb = []
    for st in ("", "primary", "success", "danger"):
        mark = "✅ " if st == cur else ""
        kb.append([InlineKeyboardButton(f"{mark}{ui_theme.STYLE_EMOJI[st]} {ui_theme.STYLE_FA[st]}",
                                        callback_data=f"admin_ui_apply:{role}:{st or 'none'}")])
    kb.append([InlineKeyboardButton("🔙 بازگشت", callback_data="admin_ui")])
    await query.edit_message_text(
        f"{GLASS_PANEL_STYLE['header']}\n\n🎨 رنگ «{ui_theme.ROLE_FA.get(role, role)}» را انتخاب کنید:\n\n"
        f"(✅ یعنی رنگ فعلی)",
        reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")


async def admin_ui_apply(update, context, role, style):
    import ui_theme
    query = update.callback_query
    style = "" if style in ("none", "", "default") else style
    if style not in ui_theme.VALID_STYLES:
        await query.answer("رنگ نامعتبر", show_alert=True)
        return
    th = ui_theme.load_theme(force=True)
    th.setdefault("roles", {}); th["roles"][role] = style
    ui_theme.save_theme(th)
    admin_log(f"Button colour role {role} -> {style or 'default'}", "INFO", update.effective_user.id)
    await query.answer("ذخیره شد ✅")
    msg, kb = _ui_list(context)
    try:
        await query.edit_message_text(msg, reply_markup=kb, parse_mode="HTML")
    except Exception:
        await query.message.reply_text(msg, reply_markup=kb, parse_mode="HTML")


async def admin_ui_single_start(update, context):
    query = update.callback_query
    context.user_data["admin_ui_single"] = True
    await query.edit_message_text(
        f"{GLASS_PANEL_STYLE['header']}\n\n🎯 رنگ یک دکمهٔ خاص\n\n"
        f"<code>callback_data</code> آن دکمه را بفرستید (مثلاً <code>shop_menu</code>)،\n"
        f"یا اگر دکمه فقط متن دارد، با پیشوند بنویسید: <code>text:متن دکمه</code>\n\n"
        f"برای لغو «لغو» بنویسید.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_ui")]]),
        parse_mode="HTML")


async def admin_ui_got_target(update, context):
    import ui_theme
    context.user_data.pop("admin_ui_single", None)
    txt = (update.message.text or "").strip()
    if txt.lower() in ("لغو", "انصراف", "cancel"):
        await update.message.reply_text("❌ لغو شد.", reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_ui")]]))
        return
    if not txt:
        return
    context.user_data["admin_ui_target"] = txt[:200]
    kb = []
    for st in ("primary", "success", "danger", ""):
        kb.append([InlineKeyboardButton(f"{ui_theme.STYLE_EMOJI[st]} {ui_theme.STYLE_FA[st]}",
                                        callback_data=f"admin_ui_apply_single:{st or 'none'}")])
    kb.append([InlineKeyboardButton("🔙 بازگشت", callback_data="admin_ui")])
    await update.message.reply_text(
        f"🎯 دکمه: <code>{txt[:60]}</code>\n\nرنگ آن را انتخاب کنید:",
        reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")


async def admin_ui_apply_single(update, context, style):
    import ui_theme
    query = update.callback_query
    target = context.user_data.get("admin_ui_target")
    if not target:
        await query.answer("اول دکمه را انتخاب کنید", show_alert=True)
        return
    th = ui_theme.load_theme(force=True)
    ov = th.setdefault("overrides", {})
    style = "" if style in ("none", "") else style
    key = target if target.startswith("text:") else target
    if style:
        ov[key] = style
    else:
        ov.pop(key, None)
    ui_theme.save_theme(th)
    context.user_data.pop("admin_ui_target", None)
    admin_log(f"Button colour override {key} -> {style or 'default'}", "INFO", update.effective_user.id)
    await query.answer("ذخیره شد ✅")
    msg, kb = _ui_list(context)
    try:
        await query.edit_message_text(msg, reply_markup=kb, parse_mode="HTML")
    except Exception:
        await query.message.reply_text(msg, reply_markup=kb, parse_mode="HTML")


async def admin_ui_preview(update, context):
    query = update.callback_query
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("🟢 نمونهٔ تاییدی", callback_data="ui_preview_success"),
         InlineKeyboardButton("🔴 نمونهٔ خطرناک", callback_data="ui_preview_danger")],
        [InlineKeyboardButton("🔵 نمونهٔ آبی", callback_data="ui_preview_primary"),
         InlineKeyboardButton("⚪️ نمونهٔ پیش‌فرض", callback_data="ui_preview_neutral")],
        [InlineKeyboardButton("🔙 بازگشت", callback_data="admin_ui")],
    ])
    await query.message.reply_text(
        "🎨 پیش‌نمایش رنگ‌ها (با تنظیمات فعلی):\n"
        "دو سطر آخر رنگ ثابت دارند؛ سطر اول طبق تنظیمات شما رنگ می‌گیرد.",
        reply_markup=kb)
    await query.answer()


async def admin_ui_clear(update, context):
    import ui_theme
    query = update.callback_query
    th = ui_theme.load_theme(force=True)
    th["overrides"] = {}
    ui_theme.save_theme(th)
    await query.answer("استثناها پاک شد")
    msg, kb = _ui_list(context)
    try:
        await query.edit_message_text(msg, reply_markup=kb, parse_mode="HTML")
    except Exception:
        await query.message.reply_text(msg, reply_markup=kb, parse_mode="HTML")



async def admin_ui_catalog(update, context):
    """Same flat list as the main colour page."""
    query = update.callback_query
    msg, kb = _ui_list(context)
    try:
        await query.edit_message_text(msg, reply_markup=kb, parse_mode="HTML")
    except Exception:
        await query.message.reply_text(msg, reply_markup=kb, parse_mode="HTML")


async def admin_ui_pick(update, context, idx):
    """One-tap colour picker for the button at flat index idx."""
    import ui_theme
    query = update.callback_query
    # single source of truth: the same catalog the flat list renders from (DB-backed).
    # Reading the JSON file here drifted from the list once the catalog moved to the DB,
    # so a stale file made the picker target the WRONG button index.
    catalog = _ui_catalog()
    it = catalog[int(idx)] if 0 <= int(idx) < len(catalog) else {}
    cb = it.get("cb") or ""
    th = ui_theme.load_theme(force=True)
    cur = (th.get("overrides") or {}).get(cb, "")
    context.user_data["ui_target"] = cb
    context.user_data["ui_target_idx"] = int(idx)
    kb = [[
        InlineKeyboardButton(f"{'✅ ' if 'primary' == cur else ''}🔵 آبی",
                             callback_data="admin_ui_pick_apply:primary"),
        InlineKeyboardButton(f"{'✅ ' if 'success' == cur else ''}🟢 سبز",
                             callback_data="admin_ui_pick_apply:success"),
    ], [
        InlineKeyboardButton(f"{'✅ ' if 'danger' == cur else ''}🔴 قرمز",
                             callback_data="admin_ui_pick_apply:danger"),
        InlineKeyboardButton(f"{'✅ ' if not cur else ''}⚪️ پیش‌فرض",
                             callback_data="admin_ui_pick_apply:none"),
    ], [
        InlineKeyboardButton("بازگشت به لیست", callback_data="admin_ui"),
    ]]
    label = (it.get("label") or cb)[:40]
    await query.edit_message_text(
        f"🎨 <b>رنگ این دکمه</b>\n\n"
        f"┌ {label}\n"
        f"└ رنگ فعلی: {ui_theme.STYLE_EMOJI.get(cur, '⚪️')} {ui_theme.STYLE_FA.get(cur, 'پیش‌فرض')}\n\n"
        f"یکی از چهار رنگ زیر را بزن:",
        reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")


async def admin_ui_pick_apply(update, context, style):
    import ui_theme
    query = update.callback_query
    cb = context.user_data.get("ui_target")
    if not cb:
        await query.answer("دکمهای انتخاب نشد", show_alert=True)
        return
    th = ui_theme.load_theme(force=True)
    ov = th.setdefault("overrides", {})
    style = "" if style in ("none", "") else style
    if style:
        ov[cb] = style
    else:
        ov.pop(cb, None)
    ui_theme.save_theme(th)
    context.user_data.pop("ui_target", None)
    admin_log(f"Button colour {cb} -> {style or 'default'}", "INFO", update.effective_user.id)
    await query.answer("ذخیره شد ✅")
    # go back to the same flat page the admin came from
    msg, kb = _ui_list(context)
    try:
        await query.edit_message_text(msg, reply_markup=kb, parse_mode="HTML")
    except Exception:
        await query.message.reply_text(msg, reply_markup=kb, parse_mode="HTML")


def query_update(query):
    class Q:
        def __init__(self, q): self.callback_query = q
    return Q(query)


# ================================================================ admin: report group
async def admin_report(update, context):
    """Show report-group status + set/clear buttons. Live-checks the group (forum? bot admin?)."""
    query = update.callback_query
    import report as R
    cfg = R.load_config()
    chat_id = cfg.get("chat_id")
    enabled = cfg.get("enabled", False)
    topics = cfg.get("topics") or {}
    topic_lines = "\n".join(
        "  · %s: %s" % (R.TOPICS[k][1], topics.get(k, "—"))
        for k in R.TOPICS
    ) or "  (هنوز تاپیکی ساخته نشده)"

    # live check: is the chat a forum, and is the bot an admin there?
    check_line = ""
    if chat_id:
        try:
            ch = await context.bot.get_chat(int(chat_id))
            is_forum = bool(getattr(ch, "is_forum", False))
            me = await context.bot.get_me()
            member = await context.bot.get_chat_member(int(chat_id), me.id)
            is_admin = member.status in ("administrator", "creator")
            if not is_forum:
                check_line = ("❌ گروه «%s» تاپیک‌دار <b>نیست</b>.\n"
                              "   از تنظیمات گروه، گزینهٔ <b>Topics / تاپیک‌ها</b> را روشن کنید،\n"
                              "   سپس دکمهٔ «🔧 ساخت تاپیک‌ها» را بزنید.\n") % (ch.title or "")
            elif not is_admin:
                check_line = ("❌ ربات در گروه «%s» <b>ادمین نیست</b>.\n"
                              "   ربات را به‌عنوان ادمین اضافه کنید.\n") % (ch.title or "")
            else:
                check_line = ("✅ گروه «%s» تاپیک‌دار است و ربات ادمین است.\n") % (ch.title or "")
        except Exception as e:
            check_line = ("⚠️ بررسی گروه ناموفق: %s\n"
                          "   (ربات هنوز عضو گروه نیست؟)\n") % str(e)[:120]

    if enabled and chat_id:
        state = "✅ فعال" if "✅" in check_line else "⚠️ تنظیم شده ولی نیازمند اقدام"
    else:
        state = "⛔️ غیرفعال"
    kb = [[
        InlineKeyboardButton("✏️ تنظیم گروه گزارشات", callback_data="admin_report_set"),
        InlineKeyboardButton("🔧 ساخت تاپیک‌ها", callback_data="admin_report_create_topics"),
    ], [
        InlineKeyboardButton("🗑 پاک کردن", callback_data="admin_report_clear"),
        InlineKeyboardButton("🏠 بازگشت به پنل", callback_data="admin_refresh"),
    ]]
    msg = (f"{GLASS_PANEL_STYLE['header']}\n\n"
           f"{GLASS_PANEL_STYLE['section_start']}📣 گروه گزارشات{GLASS_PANEL_STYLE['section_end']}\n\n"
           f"• وضعیت: {GLASS_PANEL_STYLE['highlight_start']}{state}{GLASS_PANEL_STYLE['highlight_end']}\n"
           f"• گروه: {GLASS_PANEL_STYLE['highlight_start']}{chat_id or 'تنظیم نشده'}{GLASS_PANEL_STYLE['highlight_end']}\n"
           f"{check_line}\n"
           f"• تاپیک‌های ساخته‌شده:\n{topic_lines}\n\n"
           f"{GLASS_PANEL_STYLE['footer']}")
    try:
        await query.edit_message_text(msg, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
    except Exception:
        await query.message.reply_text(msg, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")


async def admin_report_create_topics(update, context):
    """Create all missing forum topics now and show the result (uses report.ensure_all_topics)."""
    query = update.callback_query
    import report as R
    await query.answer("در حال ساخت تاپیک‌ها...")
    results = await R.ensure_all_topics(context.bot)
    lines = []
    for key, tid, err in results:
        title = R.TOPICS[key][1]
        lines.append("✅ %s (تاپیک %s)" % (title, tid) if tid else "❌ %s: %s" % (title, err))
    ok_n = sum(1 for _, tid, _ in results if tid)
    text = ("🔧 <b>ساخت تاپیک‌ها</b>\n\n" + "\n".join(lines) +
            "\n\n%d از %d تاپیک آماده است." % (ok_n, len(R.TOPICS)))
    admin_log("Report topics created: %d/%d" % (ok_n, len(R.TOPICS)), "INFO", update.effective_user.id)
    try:
        await query.edit_message_text(text, parse_mode="HTML",
                                      reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_report")]]))
    except Exception:
        try:
            await query.message.reply_text(text, parse_mode="HTML",
                                           reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_report")]]))
        except Exception:
            pass


async def admin_report_set_start(update, context):
    query = update.callback_query
    context.user_data["report_group_set"] = True
    await query.answer()
    await query.edit_message_text(
        "📣 آیدی یا لینک گروه گزارشات را بفرستید.\n"
        "مثال: <code>-1001234567890</code> یا <code>@my_reports</code>\n"
        "برای لغو «لغو» بنویسید.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_report")]]),
        parse_mode="HTML",
    )


async def admin_report_group_text(update, context):
    """Intercepted in conditional_handler: parse the typed group and save."""
    import report as R
    text = (update.message.text or "").strip()
    context.user_data.pop("report_group_set", None)
    if text in ("لغو", "cancel", "انصراف"):
        # this is a TEXT-message handler: update.callback_query is None here, so
        # we cannot call admin_report() (it edits the callback message). Send a
        # fresh message with the back button instead.
        await update.message.reply_text(
            "❌ لغو شد.", parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_report")]]))
        return
    chat_id = None
    if text.lstrip("-").isdigit():
        chat_id = int(text)
    elif text.startswith("@") or "t.me/" in text:
        try:
            target = text.split("t.me/")[-1].strip("/")
            ch = await context.bot.get_chat(target)
            chat_id = ch.id
        except Exception as e:
            await update.message.reply_text(f"❌ پیدا نشد: {e}\nدوباره تلاش کنید.",
                                             reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_report")]]))
            return
    if not chat_id:
        await update.message.reply_text("❌ آیدی/لینک معتبر نیست. دوباره بفرستید.",
                                        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_report")]]))
        return
    R.set_group(chat_id)
    admin_log(f"Report group set to {chat_id}", "INFO", update.effective_user.id)
    await update.message.reply_text(
        f"✅ گروه گزارشات تنظیم شد: <code>{chat_id}</code>\n"
        f"یادآوری: گروه باید Forum باشد و ربات در آن ادمین.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_report")]]),
        parse_mode="HTML",
    )


async def admin_report_clear(update, context):
    import report as R
    R.clear_group()
    await update.callback_query.answer("گروه گزارشات پاک شد")
    await admin_report(update, context)


# ================================================================ admin: global forced join
async def admin_global_join(update, context):
    """Show the global forced-join channel setting."""
    query = update.callback_query
    import forced_join_cfg as FJ
    cfg = FJ.load()
    st = FJ.status_text()
    ch = (cfg.get("channel") or "").strip()
    kb = [[
        InlineKeyboardButton("✏️ تنظیم کانال", callback_data="admin_global_join_set"),
        InlineKeyboardButton("⛔️/✅ روشن/خاموش", callback_data="admin_global_join_toggle"),
    ], [
        InlineKeyboardButton("🏠 بازگشت به پنل", callback_data="admin_refresh"),
    ]]
    msg = (f"{GLASS_PANEL_STYLE['header']}\n\n"
           f"{GLASS_PANEL_STYLE['section_start']}📱 جوین کانال اجباری{GLASS_PANEL_STYLE['section_end']}\n\n"
           f"• وضعیت: {GLASS_PANEL_STYLE['highlight_start']}{st}{GLASS_PANEL_STYLE['highlight_end']}\n"
           f"• کانال: {GLASS_PANEL_STYLE['highlight_start']}{ch or 'تنظیم نشده'}{GLASS_PANEL_STYLE['highlight_end']}\n\n"
           f"هر اکانت قبل از ارسال، اگر عضو این کانال نباشد، عضو می‌شود.\n"
           f"این به‌علاوهٔ کانال اجباری خودِ هر گروه اعمال می‌شود.\n\n"
           f"{GLASS_PANEL_STYLE['footer']}")
    try:
        await query.edit_message_text(msg, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
    except Exception:
        await query.message.reply_text(msg, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")


async def admin_global_join_set_start(update, context):
    query = update.callback_query
    context.user_data["global_join_set"] = True
    await query.answer()
    await query.edit_message_text(
        "📱 یوزرنیم یا لینک کانال اجباری را بفرستید.\n"
        "مثال: <code>@MyChannel</code> یا <code>https://t.me/MyChannel</code>\n"
        "برای لغو «لغو» بنویسید.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_global_join")]]),
        parse_mode="HTML",
    )


async def admin_global_join_text(update, context):
    """Intercepted in conditional_handler: parse the typed channel and save."""
    import forced_join_cfg as FJ
    text = (update.message.text or "").strip()
    context.user_data.pop("global_join_set", None)
    if text in ("لغو", "cancel", "انصراف"):
        # TEXT-message handler: update.callback_query is None, so send a fresh
        # message with the back button instead of editing the callback message.
        await update.message.reply_text(
            "❌ لغو شد.", parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_global_join")]]))
        return
    norm = FJ.normalize_target(text)
    if not norm:
        await update.message.reply_text("❌ خالی است. دوباره بفرستید.",
                                        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_global_join")]]))
        return
    FJ.set_channel(norm)
    admin_log(f"Global forced-join channel set to {norm}", "INFO", update.effective_user.id)
    # Resolve test: can the BOT itself see this channel? If not, tabchi accounts can still join by
    # username/invite link, but the admin should know the target is reachable before relying on it.
    _resolve_note = ""
    try:
        _chat = await context.bot.get_chat(norm)
        _title = getattr(_chat, "title", None) or getattr(_chat, "username", None) or norm
        _resolve_note = f"\n\n🔎 <b>بررسی دسترسی ربات:</b> ✅ پیدا شد — <b>{_esc(str(_title))}</b>"
    except Exception as _re:
        _resolve_note = f"\n\n🔎 <b>بررسی دسترسی ربات:</b> ⚠️ ربات نتوانست این کانال را ببیند ({_esc(type(_re).__name__)}).\nاگر لینک خصوصی/عمومی درست است، اشکالی ندارد؛ اکانت‌ها با لینک join می‌شوند. در غیر این صورت نام کاربری را بررسی کنید."
    await update.message.reply_text(
        f"✅ کانال اجباری تنظیم شد: <code>{norm}</code>{_resolve_note}",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_global_join")]]),
        parse_mode="HTML",
    )


async def admin_global_join_toggle(update, context):
    import forced_join_cfg as FJ
    cfg = FJ.load()
    cfg["enabled"] = not cfg.get("enabled", True)
    FJ.save(cfg)
    await update.callback_query.answer(f"وضعیت: {'روشن' if cfg['enabled'] else 'خاموش'}")
    await admin_global_join(update, context)


# ================================================================ admin: DB backup
async def admin_backup_now(update, context):
    """Run a DB backup right now and post it to the report group."""
    query = update.callback_query
    await query.answer("در حال ساخت بکاپ...")
    await query.edit_message_text("⏳ در حال ساخت بکاپ دیتابیس... لطفاً چند لحظه صبر کنید.")
    import backup as B
    ok, info = await B.backup_and_report(context.bot)
    icon = "✅" if ok else "⚠️"
    try:
        await query.edit_message_text(
            f"{GLASS_PANEL_STYLE['section_start']}🗄 بکاپ دیتابیس{GLASS_PANEL_STYLE['section_end']}\n\n"
            f"{icon} {info}\n\n"
            f"{B.last_backup_text()}\n\n{GLASS_PANEL_STYLE['footer']}",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 بازگشت به پنل", callback_data="admin_refresh")]]),
            parse_mode="HTML",
        )
    except Exception:
        await query.message.reply_text(
            f"{icon} {info}\n\n{B.last_backup_text()}", parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 بازگشت به پنل", callback_data="admin_refresh")]]),
        )
    admin_log(f"Manual DB backup: {info}", "INFO", update.effective_user.id)


async def admin_backup_last(update, context):
    import backup as B
    query = update.callback_query
    txt = B.last_backup_text()
    try:
        await query.edit_message_text(
            f"{GLASS_PANEL_STYLE['section_start']}🗄 آخرین بکاپ{GLASS_PANEL_STYLE['section_end']}\n\n"
            f"{txt}\n\n{GLASS_PANEL_STYLE['footer']}",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🗄 بکاپ جدید", callback_data="admin_backup_now"),
                InlineKeyboardButton("🏠 بازگشت به پنل", callback_data="admin_refresh"),
            ]]),
            parse_mode="HTML",
        )
    except Exception:
        await query.message.reply_text(txt, parse_mode="HTML",
                                       reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🏠 بازگشت به پنل", callback_data="admin_refresh")]]))


# ================================================================ admin: full backup / restore
# Mirza-style: one complete archive (code + data) to the backup topic, and
# restore by picking an archive on the server or sending one to the bot.
def _restore_kb():
    return [
        [InlineKeyboardButton("💾 بکاپ کامل جدید", callback_data="admin_backup_full"),
         InlineKeyboardButton("🔄 به‌روزرسانی لیست", callback_data="admin_restore_pick")],
        [InlineKeyboardButton("📤 فایل بکاپ را برای من بفرست", callback_data="admin_restore_upload_hint")],
        [InlineKeyboardButton("🏠 بازگشت به پنل", callback_data="admin_refresh")],
    ]


def _restore_plan_text(p):
    import backup as B
    dbi = p.get("db") or {}
    lines = [
        f"{GLASS_PANEL_STYLE['section_start']}📥 ریستور بکاپ{GLASS_PANEL_STYLE['section_end']}",
        "",
        f"📁 فایل: <code>{_esc(os.path.basename(p['archive']))}</code>",
        f"📦 نوع: {'کامل (کد + دیتا)' if p.get('kind') == 'full' else 'فقط دیتا'}",
        f"📅 ساخته‌شده: {_esc(str(p.get('created') or '—'))}",
        f"🖥 سرور مبدأ: {_esc(str(p.get('host') or '—'))}",
        f"📄 فایل‌های دیتا: {_fa_num(p.get('files', 0))}",
        f"🔑 سشن‌ها: {_fa_num(p.get('sessions', 0))}",
        f"🗄 دیتابیس: integrity=<b>{'✅ ok' if dbi.get('ok') else '❌ خراب'}</b> · kv={_fa_num(dbi.get('kv_rows', 0))}",
        "",
        "⚠️ <b>ریستور فقط دیتا را عوض می‌کند</b> (دیتابیس، سشن‌ها، موجودی‌ها، تنظیمات).",
        "کد ربات دست نمی‌خورد. دیتای فعلی در <code>data.broken-زمان</code> نگه داشته می‌شود.",
        "ربات حدود ۳۰ ثانیه خاموش می‌شود و خودش برمی‌گردد.",
    ]
    return "\n".join(lines) + f"\n\n{GLASS_PANEL_STYLE['footer']}"


def _restore_confirm_kb(idx):
    return [
        [InlineKeyboardButton("✅ تایید و ریستور", callback_data=f"admin_restore_confirm:{idx}")],
        [InlineKeyboardButton("🔙 بازگشت به لیست", callback_data="admin_restore_pick")],
    ]


async def admin_backup_full(update, context):
    """Build the COMPLETE archive (code + data) and send the file to the backup topic."""
    query = update.callback_query
    await query.answer("در حال ساخت بکاپ کامل...")
    await query.edit_message_text(
        f"{GLASS_PANEL_STYLE['section_start']}💾 بکاپ کامل{GLASS_PANEL_STYLE['section_end']}\n\n"
        "⏳ در حال ساخت بکاپ کامل (کد + دیتابیس + سشن‌ها)... چند ثانیه صبر کنید.\n\n"
        f"{GLASS_PANEL_STYLE['footer']}", parse_mode="HTML")
    import backup as B
    ok, info = await B.full_backup_and_report(context.bot)
    icon = "✅" if ok else "⚠️"
    try:
        await query.edit_message_text(
            f"{GLASS_PANEL_STYLE['section_start']}💾 بکاپ کامل{GLASS_PANEL_STYLE['section_end']}\n\n"
            f"{icon} {info}\n\n{GLASS_PANEL_STYLE['footer']}",
            reply_markup=InlineKeyboardMarkup(_restore_kb()[-1:]), parse_mode="HTML")
    except Exception:
        await query.message.reply_text(f"{icon} {info}", parse_mode="HTML",
                                       reply_markup=InlineKeyboardMarkup(_restore_kb()[-1:]))
    admin_log(f"Manual FULL backup: {info}", "INFO", update.effective_user.id)


async def admin_restore_pick(update, context):
    """List the full archives on this server; tapping one shows its plan + confirm."""
    import asyncio
    import backup as B
    query = update.callback_query
    items = await asyncio.get_running_loop().run_in_executor(None, B.list_full_backups, 10)
    context.user_data["restore_list"] = [p for p, _, _ in items]
    rows = []
    if items:
        _tz = pytz.timezone("Asia/Tehran")
        for i, (p, size, mt) in enumerate(items):
            when = datetime.fromtimestamp(mt, tz=_tz).strftime("%m-%d %H:%M")
            rows.append([InlineKeyboardButton(f"🗄 {when} · {B._fmt_size(size)}", callback_data=f"admin_restore_plan:{i}")])
    else:
        rows.append([InlineKeyboardButton("— هنوز بکاپ کاملی روی سرور نیست —", callback_data="noop")])
    txt = (f"{GLASS_PANEL_STYLE['section_start']}📥 ریستور بکاپ{GLASS_PANEL_STYLE['section_end']}\n\n"
           f"بکاپ‌های کامل روی این سرور (تازه‌ترین اول): {_fa_num(len(items))}\n"
           "• روی یکی بزن تا جزئیاتش را ببینی و تایید کنی.\n"
           "• یا فایل <code>tabchi_backup_*.tar.gz</code> را برای من بفرست تا به لیست اضافه شود.\n\n"
           f"{GLASS_PANEL_STYLE['footer']}")
    try:
        await query.edit_message_text(txt, reply_markup=InlineKeyboardMarkup(rows + _restore_kb()), parse_mode="HTML")
    except Exception:
        await query.message.reply_text(txt, reply_markup=InlineKeyboardMarkup(rows + _restore_kb()), parse_mode="HTML")


async def admin_restore_plan(update, context, idx):
    """Validate the chosen archive (read-only) and ask for confirmation."""
    import asyncio
    import tabchi_restore as R
    query = update.callback_query
    lst = context.user_data.get("restore_list") or []
    try:
        idx = int(idx)
        archive = lst[idx]
    except (IndexError, ValueError, TypeError):
        await query.answer("⛔️ این بکاپ دیگر در لیست نیست. لیست را به‌روز کن.", show_alert=True)
        await admin_restore_pick(update, context)
        return
    context.user_data["restore_archive"] = archive
    try:
        p = await asyncio.get_running_loop().run_in_executor(None, R.plan, archive)
    except Exception as e:
        p = {"ok": False, "error": str(e)}
    if not p.get("ok"):
        await query.answer("❌ " + str(p.get("error"))[:180], show_alert=True)
        await admin_restore_pick(update, context)
        return
    context.user_data["restore_plan_ok"] = True
    try:
        await query.edit_message_text(_restore_plan_text(p),
                                      reply_markup=InlineKeyboardMarkup(_restore_confirm_kb(idx)),
                                      parse_mode="HTML")
    except Exception:
        await query.message.reply_text(_restore_plan_text(p),
                                       reply_markup=InlineKeyboardMarkup(_restore_confirm_kb(idx)),
                                       parse_mode="HTML")


async def admin_restore_confirm(update, context, idx):
    """Second tap = go. Re-validate, then hand the swap to the detached helper
    (it stops the bot, swaps data/, starts it again) and tell the admin."""
    import asyncio
    import tabchi_restore as R
    query = update.callback_query
    archive = context.user_data.get("restore_archive")
    if not archive or not context.user_data.get("restore_plan_ok"):
        await query.answer("⛔️ اول یک بکاپ را از لیست انتخاب کن.", show_alert=True)
        await admin_restore_pick(update, context)
        return
    p = await asyncio.get_running_loop().run_in_executor(None, R.plan, archive)
    if not p.get("ok"):
        context.user_data.pop("restore_plan_ok", None)
        await query.answer("❌ " + str(p.get("error"))[:180], show_alert=True)
        await admin_restore_pick(update, context)
        return
    context.user_data.pop("restore_plan_ok", None)
    context.user_data.pop("restore_archive", None)
    ok, info = R.spawn_helper(archive, full=False)
    admin_log(f"RESTORE started from {os.path.basename(archive)} by admin: {info}", "WARNING", update.effective_user.id)
    import report as Rp
    try:
        await Rp.send_report(context.bot, "backup",
                             "📥 ریستور بکاپ شروع شد\nفایل: %s\nساخته‌شده: %s\nسرور مبدأ: %s\n"
                             "ربات چند ثانیه خاموش می‌شود و خودش برمی‌گردد."
                             % (os.path.basename(archive), p.get("created"), p.get("host")))
    except Exception:
        pass
    try:
        await query.edit_message_text(
            f"{GLASS_PANEL_STYLE['section_start']}📥 ریستور بکاپ{GLASS_PANEL_STYLE['section_end']}\n\n"
            "🟡 <b>ریستور شروع شد.</b>\n"
            "ربات همین حالا خاموش می‌شود، دیتا را عوض می‌کند و در حدود ۳۰ ثانیه برمی‌گردد.\n"
            "نتیجه را در تاپیک بکاپ گروه گزارشات و در «📊 آخرین بکاپ» می‌بینی.\n\n"
            f"{GLASS_PANEL_STYLE['footer']}", parse_mode="HTML")
    except Exception:
        pass


async def admin_restore_upload_hint(update, context):
    query = update.callback_query
    context.user_data["restore_await_file"] = True
    await query.answer()
    try:
        await query.edit_message_text(
            f"{GLASS_PANEL_STYLE['section_start']}📤 ارسال فایل بکاپ{GLASS_PANEL_STYLE['section_end']}\n\n"
            "فایل <code>tabchi_backup_*.tar.gz</code> را همین‌جا بفرست (به‌صورت <b>فایل</b>، نه فوروارد فشرده).\n"
            "به لیست بکاپ‌های سرور اضافه می‌شود و بعد می‌توانی ریستورش کنی.\n\n"
            "برای لغو «لغو» را بفرست.\n\n"
            f"{GLASS_PANEL_STYLE['footer']}",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت به لیست", callback_data="admin_restore_pick")]]),
            parse_mode="HTML")
    except Exception:
        pass


async def admin_restore_document(update, context):
    """Intercepted in conditional_handler when restore_await_file is set and the
    admin sends a document. Downloads it, keeps it under backups/full/, shows its plan."""
    import asyncio
    import backup as B
    import tabchi_restore as R
    msg = update.message
    doc = msg.document
    context.user_data.pop("restore_await_file", None)
    name = doc.file_name or "tabchi_backup_upload.tar.gz"
    if not name.endswith(".tar.gz"):
        await msg.reply_text("❌ فقط فایل <code>tabchi_backup_*.tar.gz</code> قبول است.", parse_mode="HTML",
                             reply_markup=InlineKeyboardMarkup(_restore_kb()))
        return
    if doc.file_size and doc.file_size > 200 * 1024 * 1024:
        await msg.reply_text("❌ فایل بزرگ‌تر از ۲۰۰ مگابایت است؛ بکاپ تبچی این‌قدر بزرگ نیست.",
                             reply_markup=InlineKeyboardMarkup(_restore_kb()))
        return
    wait = await msg.reply_text("⏳ در حال دریافت فایل...")
    tg_file = await doc.get_file()
    tmp_path = await tg_file.download_to_drive()   # PTB: async, returns the local path
    ok, dest = B.save_uploaded_backup(tmp_path, name)
    try:
        if os.path.exists(tmp_path) and os.path.abspath(tmp_path) != os.path.abspath(dest):
            os.remove(tmp_path)
    except OSError:
        pass
    if not ok:
        await wait.edit_text("❌ ذخیره فایل ناموفق بود: %s" % dest,
                             reply_markup=InlineKeyboardMarkup(_restore_kb()))
        return
    admin_log(f"Backup archive uploaded by admin: {os.path.basename(dest)}", "INFO", update.effective_user.id)
    items = B.list_full_backups(10)
    context.user_data["restore_list"] = [q for q, _, _ in items]
    idx = next((i for i, (q, _, _) in enumerate(items) if q == dest), None)
    if idx is None:
        await wait.edit_text("✅ فایل ذخیره شد ولی در لیست پیدا نشد. دوباره باز کن:",
                             reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📥 ریستور بکاپ", callback_data="admin_restore_pick")]]))
        return
    context.user_data["restore_archive"] = dest
    p = await asyncio.get_running_loop().run_in_executor(None, R.plan, dest)
    if not p.get("ok"):
        await wait.edit_text("❌ این فایل یک بکاپ معتبر تبچی نیست:\n%s" % _esc(str(p.get("error"))),
                             reply_markup=InlineKeyboardMarkup(_restore_kb()), parse_mode="HTML")
        return
    context.user_data["restore_plan_ok"] = True
    await wait.edit_text("✅ فایل دریافت شد و به لیست اضافه شد.\n\n" + _restore_plan_text(p),
                         reply_markup=InlineKeyboardMarkup(_restore_confirm_kb(idx)), parse_mode="HTML")


# Handler for admin panel button clicks
async def admin_button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle admin panel button clicks"""
    query = update.callback_query
    await query.answer()
    
    # Extract the section from callback data
    data = query.data
    user_id = update.effective_user.id
    
    # Check if user is admin
    if user_id != ADMIN_ID:
        await query.edit_message_text(
            f"{GLASS_PANEL_STYLE['error']}شما دسترسی به پنل مدیریت را ندارید.",
            parse_mode="HTML"
        )
        return
    
    if data == "admin_refresh" or data == "admin_back":
        await admin_panel(update, context)
        return
    if data.startswith("ui_preview"):
        await query.answer("این فقط پیش‌نمایش رنگ است 🙂")
        return
    if data == "admin_ui_catalog":
        await admin_ui_catalog(update, context)
        return
    if data.startswith("admin_ui_cat:"):
        _p = data.split(":")
        await admin_ui_cat(update, context, _p[1], _p[2] if len(_p) > 2 else 0)
        return
    if data.startswith("admin_ui_page:"):
        context.user_data["ui_page"] = int(data.split(":", 1)[1])
        await admin_ui_settings(update, context)
        return
    if data.startswith("admin_ui_pick:"):
        await admin_ui_pick(update, context, int(data.split(":", 1)[1]))
        return
    if data.startswith("admin_ui_pick_apply:"):
        await admin_ui_pick_apply(update, context, data.split(":", 1)[1])
        return
    if data == "admin_ui":
        await admin_ui_settings(update, context)
        return
    if data == "admin_ui_preview":
        await admin_ui_preview(update, context)
        return
    if data == "admin_ui_clear":
        await admin_ui_clear(update, context)
        return
    if data == "admin_ui_single":
        await admin_ui_single_start(update, context)
        return
    if data.startswith("admin_ui_role:"):
        await admin_ui_role_pick(update, context, data.split(":", 1)[1])
        return
    if data.startswith("admin_ui_apply:"):
        _, _r, _s = data.split(":", 2)
        await admin_ui_apply(update, context, _r, _s)
        return
    if data.startswith("admin_ui_apply_single:"):
        await admin_ui_apply_single(update, context, data.split(":", 1)[1])
        return
    if data == "admin_card":
        await admin_card_settings(update, context)
        return
    if data == "admin_report":
        await admin_report(update, context)
        return
    if data == "admin_report_set":
        await admin_report_set_start(update, context)
        return
    if data == "admin_report_clear":
        await admin_report_clear(update, context)
        return
    if data == "admin_report_create_topics":
        await admin_report_create_topics(update, context)
        return
    if data == "admin_global_join":
        await admin_global_join(update, context)
        return
    if data == "admin_global_join_set":
        await admin_global_join_set_start(update, context)
        return
    if data == "admin_global_join_toggle":
        await admin_global_join_toggle(update, context)
        return
    if data == "admin_backup_now":
        await admin_backup_now(update, context)
        return
    if data == "admin_backup_last":
        await admin_backup_last(update, context)
        return
    if data == "admin_backup_full":
        await admin_backup_full(update, context)
        return
    if data == "admin_restore_pick":
        await admin_restore_pick(update, context)
        return
    if data == "admin_restore_upload_hint":
        await admin_restore_upload_hint(update, context)
        return
    if data.startswith("admin_restore_plan:"):
        await admin_restore_plan(update, context, data.rsplit(":", 1)[1])
        return
    if data.startswith("admin_restore_confirm:"):
        await admin_restore_confirm(update, context, data.rsplit(":", 1)[1])
        return
    if data == "admin_card_toggle":
        import card_store as cs
        c2 = cs.load_config()
        c2["enabled"] = not c2.get("enabled", True)
        cs.save_config(c2)
        admin_log(f"Card-to-card toggled to {c2['enabled']}", "INFO", user_id)
        await admin_card_settings(update, context)
        return
    if data == "admin_card_reqs":
        await admin_card_recs(update, context)
        return
    if data.startswith("admin_card_edit:"):
        fld = data.split(":", 1)[1]
        await admin_card_edit_start(update, context, fld)
        return
    
    # Route to specific handlers in admin_handlers.py
    try:
        if data.startswith("admin_finance_"):
            from admin_handlers import handle_finance_action
            await handle_finance_action(update, context, data)
        elif data.startswith("admin_settings_"):
            from admin_handlers import handle_settings_action
            await handle_settings_action(update, context, data)
        elif data.startswith("admin_sub_"):
            from admin_handlers import handle_subscription_action
            await handle_subscription_action(update, context, data)
        elif data.startswith("admin_accounts_"):
            from admin_handlers import handle_accounts_action
            await handle_accounts_action(update, context, data)
        elif data.startswith("admin_stats_"):
            from admin_handlers import handle_stats_action
            await handle_stats_action(update, context, data)
        elif data.startswith("admin_broadcast_"):
            from admin_handlers_broadcast import handle_broadcast_action
            await handle_broadcast_action(update, context, data)
        elif data == "admin_send_banner_now":
            from broadcast_banner import send_broadcast_banner
            await send_broadcast_banner(update, context)
        elif data == "admin_tickets":
            from admin_handlers import handle_admin_tickets
            await handle_admin_tickets(update, context)
        elif data == "admin_ticket_stats":
            from admin_handlers import handle_admin_ticket_stats
            await handle_admin_ticket_stats(update, context)
        elif data in ("ui_preview_success", "ui_preview_danger", "ui_preview_primary", "ui_preview_neutral"):
            # colour-sample buttons on the preview screen: informational only
            await query.answer("این دکمه فقط نمونهٔ رنگ است.", show_alert=False)
        else:
            await query.edit_message_text(f"{GLASS_PANEL_STYLE['error']}دستور نامشخص.", parse_mode="HTML")
    except Exception as e:
        admin_log(f"خطا در پردازش دکمه ادمین: {e}", "ERROR", user_id)
        await query.edit_message_text(
            f"{GLASS_PANEL_STYLE['error']}خطا در پردازش درخواست: {str(e)}\n\n"
            f"لطفاً دوباره تلاش کنید یا با پشتیبانی تماس بگیرید.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_refresh")]]),
            parse_mode="HTML"
        )