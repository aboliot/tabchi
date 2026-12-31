import os
import asyncio
import json
try:
    import db as _db
except Exception:
    _db = None
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

# Admin ID
ADMIN_ID = int(os.getenv("ADMIN_ID", "5635247680"))

# Users currently awaited for the broadcast banner caption (filters the text handler)
AWAITING_CAPTION = set()


def is_awaiting_caption(user_id) -> bool:
    return user_id in AWAITING_CAPTION


def _broadcast_user_ids():
    """Union of every real user id: subscriptions + balances + accounts + bot_users."""
    ids = set()
    if _db is not None:
        for store in (
            "data/subscriptions.json",
            "data/balances_tapchi.json",
            "data/tapchi_accounts.json",
            "data/bot_users.json",
        ):
            try:
                d = _db.load(store, {}) or {}
                if isinstance(d, dict):
                    ids |= {int(k) for k in d.keys() if str(k).lstrip("-").isdigit()}
            except Exception:
                pass
    else:
        for path in (
            "data/subscriptions.json",
            "data/balances_tapchi.json",
            "data/tapchi_accounts.json",
            "data/bot_users.json",
        ):
            try:
                if os.path.exists(path):
                    with open(path, "r", encoding="utf-8") as f:
                        d = json.load(f) or {}
                    if isinstance(d, dict):
                        ids |= {int(k) for k in d.keys() if str(k).lstrip("-").isdigit()}
            except Exception:
                pass
    return sorted(ids)


# Import styles from admin_panel
from admin_panel import GLASS_PANEL_STYLE, format_glass_section, admin_log


async def handle_broadcast_photo_upload(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle photo upload for broadcast banner"""
    user_id = update.effective_user.id

    if user_id != ADMIN_ID:
        await update.message.reply_text("❌ شما دسترسی به این بخش را ندارید.")
        return

    if not update.message.photo:
        await update.message.reply_text("❌ لطفاً یک عکس ارسال کنید.")
        return

    try:
        # Get the highest resolution photo
        photo_file = await update.message.photo[-1].get_file()

        # Save to banners directory
        banner_dir = "data/banners"
        os.makedirs(banner_dir, exist_ok=True)
        banner_path = os.path.join(banner_dir, "broadcast_banner.jpg")

        # Download and save the photo
        await photo_file.download_to_drive(banner_path)

        # Store the banner path in user_data
        context.user_data["broadcast_banner_path"] = banner_path
        context.user_data["broadcast_type"] = "photo_with_caption"  # Now waiting for caption
        AWAITING_CAPTION.add(user_id)

        await update.message.reply_text(
            "✅ عکس بنر دریافت شد!\n\n"
            "حالا می‌توانید یک کپشن (متن همراه) برای بنر ارسال کنید.\n"
            "اگر نمی‌خواهید کپشنی داشته باشید، روی دکمهٔ «📤 ارسال بنر بدون کپشن» بزنید.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📤 ارسال بنر بدون کپشن", callback_data="admin_send_banner_now")],
                [InlineKeyboardButton("❌ لغو", callback_data="admin_broadcast_text")]
            ])
        )

        admin_log(f"Broadcast banner photo uploaded: {banner_path}", "INFO", user_id)

    except Exception as e:
        admin_log(f"Error uploading broadcast banner: {e}", "ERROR", user_id)
        await update.message.reply_text(f"❌ خطا در آپلود عکس: {e}")


async def handle_broadcast_caption(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle caption for broadcast banner"""
    user_id = update.effective_user.id

    if user_id != ADMIN_ID:
        return

    if context.user_data.get("broadcast_type") != "photo_with_caption":
        return

    # Get the caption text
    caption = update.message.text

    # Store caption
    context.user_data["broadcast_banner_caption"] = caption
    AWAITING_CAPTION.discard(user_id)

    await update.message.reply_text(
        "✅ کپشن بنر دریافت شد!\n\n"
        "حالا می‌توانید بنر را ارسال کنید.",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("📤 ارسال بنر", callback_data="admin_send_banner_now")],
            [InlineKeyboardButton("❌ لغو", callback_data="admin_broadcast_text")]
        ])
    )


async def send_broadcast_banner(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Send the banner to all users"""
    query = update.callback_query
    user_id = query.from_user.id

    if user_id != ADMIN_ID:
        await query.answer("❌ دسترسی غیرمجاز", show_alert=True)
        return

    banner_path = context.user_data.get("broadcast_banner_path")
    caption = context.user_data.get("broadcast_banner_caption", "")

    if not banner_path or not os.path.exists(banner_path):
        await query.answer("❌ عکس بنر یافت نشد", show_alert=True)
        return

    try:
        # Get all user IDs (union of every real user source)
        all_users = _broadcast_user_ids()

        if not all_users:
            await query.edit_message_text(
                "❌ هیچ کاربری برای ارسال بنر یافت نشد.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_refresh")]])
            )
            return

        # Send banner to all users
        sent_count = 0
        failed_count = 0

        for uid in all_users:
            try:
                with open(banner_path, "rb") as photo_file:
                    await context.bot.send_photo(
                        chat_id=uid,
                        photo=photo_file,
                        caption=caption,
                        parse_mode="HTML"
                    )
                sent_count += 1
                await asyncio.sleep(0.1)  # Rate limiting
            except Exception as e:
                failed_count += 1
                admin_log(f"Failed to send banner to {uid}: {e}", "ERROR", user_id)

        # Clean up
        context.user_data.pop("broadcast_banner_path", None)
        context.user_data.pop("broadcast_banner_caption", None)
        context.user_data.pop("broadcast_type", None)
        AWAITING_CAPTION.discard(user_id)

        await query.edit_message_text(
            f"✅ بنر با موفقیت ارسال شد!\n\n"
            f"📊 آمار:\n"
            f"✅ ارسال شده: {sent_count} نفر\n"
            f"❌ ناموفق: {failed_count} نفر",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_refresh")]]),
            parse_mode="HTML"
        )

        admin_log(f"Broadcast banner sent to {sent_count} users", "INFO", user_id)

    except Exception as e:
        admin_log(f"Error sending broadcast banner: {e}", "ERROR", user_id)
        await query.edit_message_text(
            f"❌ خطا در ارسال بنر: {e}",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 بازگشت", callback_data="admin_refresh")]])
        )
