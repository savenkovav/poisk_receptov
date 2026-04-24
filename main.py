"""Точка входа Telegram-бота."""

import logging
import re

from telegram import Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

import config
from db.database import init_db
from handlers.menu import cmd_start, on_main_menu_text
from handlers.recipes import (
    on_favorite_callback,
    on_favorite_open_callback,
    on_favorite_rating_callback,
    on_favorite_remove_callback,
    on_free_text,
    on_meal_detail_callback,
)
from keyboards import LABEL_FAVORITES, LABEL_SEARCH

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


def build_application() -> Application:
    application = Application.builder().token(config.BOT_TOKEN).build()

    application.add_handler(CommandHandler("start", cmd_start))

    # Только две кнопки главного меню; остальной текст не обрабатываем
    menu_pattern = "^(" + "|".join(re.escape(x) for x in (LABEL_SEARCH, LABEL_FAVORITES)) + ")$"
    application.add_handler(
        MessageHandler(
            filters.TEXT & filters.Regex(menu_pattern),
            on_main_menu_text,
        )
    )

    application.add_handler(CallbackQueryHandler(on_meal_detail_callback, pattern=r"^meal_detail:\d+$"))
    application.add_handler(CallbackQueryHandler(on_favorite_open_callback, pattern=r"^fav_open:\d+$"))
    application.add_handler(CallbackQueryHandler(on_favorite_rating_callback, pattern=r"^fav_rate:\d+:[1-5]$"))
    application.add_handler(CallbackQueryHandler(on_favorite_remove_callback, pattern=r"^fav_remove:\d+$"))
    application.add_handler(CallbackQueryHandler(on_favorite_callback, pattern=r"^fav_add:\d+$"))

    application.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND & ~filters.Regex(menu_pattern),
            on_free_text,
        )
    )

    return application


def main() -> None:
    if not config.BOT_TOKEN:
        raise SystemExit(
            "Задайте BOT_TOKEN в .env (см. env.example). "
            "Токен выдаёт @BotFather."
        )

    init_db()
    app = build_application()
    logger.info("Бот запущен")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
