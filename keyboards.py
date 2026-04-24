"""Клавиатуры бота."""

from telegram import KeyboardButton, ReplyKeyboardMarkup

# Тексты кнопок — те же строки используем при разборе сообщений
LABEL_SEARCH = "🔍 Поиск рецептов"
LABEL_FAVORITES = "⭐ Мои рецепты"


def main_menu_reply_keyboard() -> ReplyKeyboardMarkup:
    """Главное меню после /start."""
    return ReplyKeyboardMarkup(
        [
            [KeyboardButton(LABEL_SEARCH)],
            [KeyboardButton(LABEL_FAVORITES)],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )
