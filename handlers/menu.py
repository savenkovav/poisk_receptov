"""Старт и пункты главного меню."""

from telegram import Update
from telegram.ext import ContextTypes

from formatting import PARSE_MODE, md_e, md_italic
from handlers.recipes import show_favorites_list
from keyboards import LABEL_FAVORITES, LABEL_SEARCH, main_menu_reply_keyboard


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message:
        return
    context.user_data.pop("waiting_search", None)
    await update.message.reply_text(
        md_e("Привет! Выбери действие:"),
        parse_mode=PARSE_MODE,
        reply_markup=main_menu_reply_keyboard(),
    )


async def on_main_menu_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return
    text = update.message.text.strip()

    if text == LABEL_SEARCH:
        context.user_data["waiting_search"] = True
        await update.message.reply_text(
            md_e("Отправь следующим сообщением название блюда — бот запросит TheMealDB. ")
            + md_e("На английском, например слово ")
            + md_italic("chicken")
            + md_e(", обычно находит лучше. Можно искать несколько раз подряд."),
            parse_mode=PARSE_MODE,
            reply_markup=main_menu_reply_keyboard(),
        )
    elif text == LABEL_FAVORITES:
        context.user_data["waiting_search"] = False
        await show_favorites_list(update, context)
