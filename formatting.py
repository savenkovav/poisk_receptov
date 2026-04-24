"""MarkdownV2: экранирование и короткие хелперы для подписей и текста."""

from __future__ import annotations

from telegram.constants import ParseMode
from telegram.helpers import escape_markdown

PARSE_MODE = ParseMode.MARKDOWN_V2


def md_e(text: str | None) -> str:
    """Экранирование произвольного текста для MarkdownV2."""
    return escape_markdown(str(text or ""), version=2)


def md_bold(text: str | None) -> str:
    return f"*{md_e(text)}*"


def md_italic(text: str | None) -> str:
    return f"_{md_e(text)}_"


# Символы, которые в URL внутри () нужно экранировать в MarkdownV2 (Telegram Bot API)
_MDV2_URL_ESCAPE_CHARS = r"_*[]()~`>#+-=|{}.!"


def md_link(label: str, url: str) -> str:
    """Кликабельная ссылка MarkdownV2: [текст](url)."""
    parts: list[str] = []
    for c in str(url):
        if c == "\\":
            parts.append("\\\\")
        elif c in _MDV2_URL_ESCAPE_CHARS:
            parts.append("\\" + c)
        else:
            parts.append(c)
    return f"[{md_e(label)}]({''.join(parts)})"
