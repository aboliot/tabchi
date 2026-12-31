import os
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes

# Admin ID
ADMIN_ID = int(os.getenv("ADMIN_ID", "5635247680"))

# Import styles from admin_panel
from admin_panel import GLASS_PANEL_STYLE, format_glass_section, admin_log


async def handle_broadcast_action(update: Update, context: ContextTypes.DEFAULT_TYPE, data: str):
    """Handle broadcast actions - text, photo and forward, direct panel flows."""
    query = update.callback_query
    action = data.split("_")[-1]

    if action == "text":
        # Direct panel flow: the admin's NEXT text message is broadcast to all users.
        context.user_data["broadcast_type"] = "text"
        # cancel any pending photo-caption wait so the caption filter does not
        # swallow the admin's next text messages
        from broadcast_banner import AWAITING_CAPTION as _AWAITING_CAPTION
        _AWAITING_CAPTION.discard(ADMIN_ID)
        await query.edit_message_text(
            f"{GLASS_PANEL_STYLE['header']}\n\n"
            f"📢 ارسال همگانی (متن)\n\n"
            f"پیام موردنظر را همین‌جا بفرست؛ برای همهٔ کاربران ارسال می‌شود.\n"
            f"برای لغو، بنویس: لغو\n\n"
            f"{GLASS_PANEL_STYLE['footer']}",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🖼️ ارسال بنر با عکس", callback_data="admin_broadcast_photo")],
                [InlineKeyboardButton("🔀 تغییر حالت به فوروارد همگانی", callback_data="admin_broadcast_forward")],
                [InlineKeyboardButton("🔙 بازگشت", callback_data="admin_refresh")]
            ]),
            parse_mode="HTML"
        )

    elif action == "forward":
        # Forward broadcast: the admin's NEXT FORWARDED post goes to all users.
        context.user_data["broadcast_type"] = "forward"
        # cancel any pending photo-caption wait so the caption filter does not
        # swallow the admin's next text messages
        from broadcast_banner import AWAITING_CAPTION as _AWAITING_CAPTION
        _AWAITING_CAPTION.discard(ADMIN_ID)
        await query.edit_message_text(
            f"{GLASS_PANEL_STYLE['header']}\n\n"
            f"🔀 فوروارد همگانی\n\n"
            f"پست موردنظر را از کانال یا چت دیگر «فوروارد» کن؛ همان‌طور (با هدر منبع) "
            f"برای همهٔ کاربران فوروارد می‌شود.\n"
            f"برای لغو، بنویس: لغو\n\n"
            f"{GLASS_PANEL_STYLE['footer']}",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📢 تغییر حالت به ارسال متنی", callback_data="admin_broadcast_text")],
                [InlineKeyboardButton("🖼️ ارسال بنر با عکس", callback_data="admin_broadcast_photo")],
                [InlineKeyboardButton("🔙 بازگشت", callback_data="admin_refresh")]
            ]),
            parse_mode="HTML"
        )

    elif action == "photo":
        # Store that we're waiting for a photo broadcast
        context.user_data["broadcast_type"] = "photo"
        await query.edit_message_text(
            f"{GLASS_PANEL_STYLE['header']}\n\n"
            f"🖼️ ارسال بنر با عکس\n\n"
            f"لطفاً یک عکس ارسال کنید تا به عنوان بنر برای همه کاربران فرستاده شود.\n\n"
            f"پس از ارسال عکس، می‌توانید یک کپشن (متن همراه) هم ارسال کنید.\n\n"
            f"{GLASS_PANEL_STYLE['footer']}",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📝 تغییر حالت به ارسال متنی", callback_data="admin_broadcast_text")],
                [InlineKeyboardButton("🔀 تغییر حالت به فوروارد همگانی", callback_data="admin_broadcast_forward")],
                [InlineKeyboardButton("🔙 بازگشت", callback_data="admin_refresh")]
            ]),
            parse_mode="HTML"
        )
