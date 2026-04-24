"""Поиск рецептов (TheMealDB), избранное (SQLite)."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select
from telegram import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ChatAction
from telegram.ext import ContextTypes

from db.database import get_session
from db.models import FavoriteRecipe
from formatting import PARSE_MODE, md_bold, md_e, md_italic, md_link
from keyboards import LABEL_FAVORITES, LABEL_SEARCH, main_menu_reply_keyboard
from services.meal_db import lookup_meal, search_meals

logger = logging.getLogger(__name__)

MAX_SEARCH_RESULTS = 10
MAX_DETAIL_LEN = 2800
TELEGRAM_MAX_MESSAGE = 4096
TELEGRAM_URL_MAX = 2048


def _normalize_http_url(raw: str | None) -> str | None:
    """
    Приводит строку к валидному http(s) URL для кнопок Telegram.
    Пустые, без схемы (кроме www.), без хоста — отбрасываются.
    """
    s = (raw or "").strip()
    if not s:
        return None
    if s.startswith("//"):
        s = "https:" + s
    elif s.lower().startswith("www."):
        s = "https://" + s
    parsed = urlparse(s)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return parsed.geturl()[:TELEGRAM_URL_MAX]


def _meal_browser_urls(meal: dict[str, Any]) -> tuple[str | None, str | None]:
    """
    Ссылки для кнопок: (страница рецепта, YouTube).
    Если в API нет strSource — используем страницу TheMealDB по id (иначе кнопки часто отсутствуют).
    """
    mid = (meal.get("idMeal") or "").strip()
    web = _normalize_http_url(meal.get("strSource"))
    if not web and mid:
        web = f"https://www.themealdb.com/meal/{mid}"
        if len(web) > TELEGRAM_URL_MAX:
            web = None
    yt = _normalize_http_url(meal.get("strYoutube"))
    return web, yt


def _meal_caption_md(meal: dict[str, Any]) -> str:
    title = meal.get("strMeal") or "Рецепт"
    lines: list[str] = [md_bold(title)]
    category = meal.get("strCategory")
    area = meal.get("strArea")
    if category:
        lines.append(md_e(f"Категория: {category}"))
    if area:
        lines.append(md_e(f"Кухня: {area}"))
    return "\n".join(lines)


def _recipe_inline_keyboard(
    meal_id: str,
    meal: dict[str, Any],
    *,
    in_favorites: bool = False,
) -> InlineKeyboardMarkup:
    """Карточка поиска: избранное / снять из избранного, подробнее, оценка 1–5, ссылки."""
    mid = str(meal_id)
    if in_favorites:
        fav_btn = InlineKeyboardButton("✅ В избранном", callback_data=f"fav_remove:{mid}")
    else:
        fav_btn = InlineKeyboardButton("⭐ В избранное", callback_data=f"fav_add:{mid}")
    row_actions = [
        fav_btn,
        InlineKeyboardButton("📖 Подробнее", callback_data=f"meal_detail:{mid}"),
    ]
    rows: list[list[InlineKeyboardButton]] = [row_actions, _rating_buttons_row(mid)]

    url_buttons: list[InlineKeyboardButton] = []
    web, yt = _meal_browser_urls(meal)
    if web:
        url_buttons.append(InlineKeyboardButton("🔗 Рецепт на сайте", url=web))
    if yt:
        url_buttons.append(InlineKeyboardButton("▶ YouTube", url=yt))
    if url_buttons:
        rows.append(url_buttons)

    return InlineKeyboardMarkup(rows)


def _message_is_search_recipe_card(message: Message | None) -> bool:
    """Карточка из поиска: в разметке есть кнопка «Подробнее» (meal_detail)."""
    if not message or not message.reply_markup or not message.reply_markup.inline_keyboard:
        return False
    for row in message.reply_markup.inline_keyboard:
        for btn in row:
            cd = getattr(btn, "callback_data", None) or ""
            if cd.startswith("meal_detail:"):
                return True
    return False


async def _edit_search_result_recipe_card(
    query: CallbackQuery,
    meal: dict[str, Any],
    user_id: int,
    *,
    in_favorites: bool,
) -> None:
    """Обновить подпись и клавиатуру карточки результата поиска (фото или текст)."""
    meal_id = (meal.get("idMeal") or "").strip()
    if not meal_id:
        return
    markup = _recipe_inline_keyboard(meal_id, meal, in_favorites=in_favorites)
    cap = _meal_caption_md(meal) + _caption_rating_addon(user_id, meal_id, hint_if_not_favorite=True)
    msg = query.message
    if not msg:
        return
    if msg.caption is not None:
        await query.edit_message_caption(
            caption=cap[:1024],
            parse_mode=PARSE_MODE,
            reply_markup=markup,
        )
    elif msg.text:
        await query.edit_message_text(
            text=cap[:TELEGRAM_MAX_MESSAGE],
            parse_mode=PARSE_MODE,
            reply_markup=markup,
        )
    else:
        await query.edit_message_reply_markup(reply_markup=markup)


def _ingredient_lines(meal: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for i in range(1, 21):
        ing = (meal.get(f"strIngredient{i}") or "").strip()
        msr = (meal.get(f"strMeasure{i}") or "").strip()
        if not ing:
            continue
        if msr:
            out.append(f"• {ing} — {msr}")
        else:
            out.append(f"• {ing}")
    return out


def _url_buttons_row(meal: dict[str, Any]) -> list[InlineKeyboardButton]:
    web, yt = _meal_browser_urls(meal)
    row: list[InlineKeyboardButton] = []
    if web:
        row.append(InlineKeyboardButton("🔗 На сайт", url=web))
    if yt:
        row.append(InlineKeyboardButton("▶ YouTube", url=yt))
    return row


def _rating_buttons_row(meal_id: str) -> list[InlineKeyboardButton]:
    return [
        InlineKeyboardButton(f"{n}⭐", callback_data=f"fav_rate:{meal_id}:{n}")
        for n in range(1, 6)
    ]


def _get_user_favorite(user_id: int, meal_id: str) -> FavoriteRecipe | None:
    session = get_session()
    try:
        stmt = select(FavoriteRecipe).where(
            FavoriteRecipe.user_id == user_id,
            FavoriteRecipe.meal_id == meal_id,
        )
        return session.scalars(stmt).first()
    finally:
        session.close()


def _user_has_favorite(user_id: int, meal_id: str) -> bool:
    return _get_user_favorite(user_id, meal_id) is not None


def _stars_rating_line_md(rating: int | None) -> str:
    """Одна–две строки: звёзды и подпись (для подписи к фото/карточке)."""
    if rating is None:
        return md_e("Оценка: ") + md_e("☆☆☆☆☆") + "\n" + md_e("(не выставлена)")
    vis = "★" * rating + "☆" * (5 - rating)
    return md_e("Оценка: ") + md_e(vis) + " " + md_bold(str(rating)) + md_e("/5")


def _caption_rating_addon(user_id: int | None, meal_id: str | None, *, hint_if_not_favorite: bool) -> str:
    """Блок под карточкой: оценка из БД или подсказка."""
    if not user_id or not meal_id:
        return ""
    row = _get_user_favorite(user_id, meal_id)
    if row is None:
        if hint_if_not_favorite:
            return "\n" + md_e("⭐️ Нажми 1–5⭐ ниже — добавит в избранное и поставит оценку")
        return ""
    return "\n" + _stars_rating_line_md(row.rating)


def _build_full_recipe_reply_markup(
    meal: dict[str, Any],
    telegram_user_id: int | None,
    *,
    include_rating: bool = True,
) -> InlineKeyboardMarkup | None:
    """Ссылки + при необходимости ряд оценки 1–5 для избранного."""
    rows: list[list[InlineKeyboardButton]] = []
    url_row = _url_buttons_row(meal)
    if url_row:
        rows.append(url_row)

    mid = (meal.get("idMeal") or "").strip()
    if include_rating and telegram_user_id and mid and _user_has_favorite(telegram_user_id, mid):
        rows.append(_rating_buttons_row(mid))

    return InlineKeyboardMarkup(rows) if rows else None


def _with_video_section(meal: dict[str, Any], base_text: str) -> str:
    """В конец текста рецепта — блок со ссылкой на видео, если strYoutube есть."""
    yt = _normalize_http_url(meal.get("strYoutube"))
    if not yt:
        return base_text
    block = "\n\n" + md_bold("Видеорецепт") + "\n" + md_link("Открыть на YouTube", yt)
    if len(base_text) + len(block) > TELEGRAM_MAX_MESSAGE - 1:
        block = "\n\n" + md_bold("Видеорецепт") + "\n" + md_e(yt)
    return base_text + block


def _meal_thumb_url(meal: dict[str, Any]) -> str | None:
    raw = (meal.get("strMealThumb") or "").strip()
    if raw.startswith(("http://", "https://")):
        return raw[:TELEGRAM_URL_MAX]
    return None


async def _reply_full_recipe(
    from_message: Message,
    meal: dict[str, Any],
    telegram_user_id: int | None = None,
) -> None:
    """Полный рецепт: при наличии URL картинки — фото с кнопками, затем текст; иначе одно текстовое сообщение."""
    text = _with_video_section(meal, _build_meal_detail_text(meal))
    markup = _build_full_recipe_reply_markup(meal, telegram_user_id, include_rating=True)
    thumb = _meal_thumb_url(meal)
    if thumb:
        mid = (meal.get("idMeal") or "").strip()
        cap = _meal_caption_md(meal) + _caption_rating_addon(
            telegram_user_id, mid, hint_if_not_favorite=False
        )
        photo_msg = await from_message.reply_photo(
            photo=thumb,
            caption=cap,
            parse_mode=PARSE_MODE,
            reply_markup=markup,
        )
        await photo_msg.reply_text(text, parse_mode=PARSE_MODE)
    else:
        mid = (meal.get("idMeal") or "").strip()
        text_out = text
        if telegram_user_id and mid:
            fav_row = _get_user_favorite(telegram_user_id, mid)
            if fav_row:
                text_out = text + "\n" + _stars_rating_line_md(fav_row.rating)
        await from_message.reply_text(
            text_out,
            parse_mode=PARSE_MODE,
            reply_markup=markup,
        )


def _build_meal_detail_text(meal: dict[str, Any]) -> str:
    title = meal.get("strMeal") or "Рецепт"
    parts: list[str] = [md_bold(title), ""]

    ing = _ingredient_lines(meal)[:18]
    if ing:
        parts.append(md_bold("Ингредиенты"))
        parts.extend(md_e(line) for line in ing)
        parts.append("")

    instr = (meal.get("strInstructions") or "").strip()
    if instr:
        parts.append(md_bold("Приготовление"))
        cap = MAX_DETAIL_LEN
        while cap >= 400:
            chunk = instr[:cap] + ("…" if len(instr) > cap else "")
            body: list[str] = parts + [md_e(chunk)]
            text = "\n".join(body)
            if len(text) <= TELEGRAM_MAX_MESSAGE - 1:
                return text
            cap -= 400
        return "\n".join(parts + [md_e(instr[:400] + "…")])

    return "\n".join(parts)


async def _send_recipe_card(
    message: Message,
    meal: dict[str, Any],
    user_id: int | None = None,
) -> None:
    meal_id = meal.get("idMeal")
    thumb = meal.get("strMealThumb")
    in_fav = False
    if user_id and meal_id:
        in_fav = _user_has_favorite(user_id, str(meal_id))
    keyboard = (
        _recipe_inline_keyboard(str(meal_id), meal, in_favorites=in_fav) if meal_id else None
    )
    caption = _meal_caption_md(meal) + _caption_rating_addon(
        user_id,
        str(meal_id) if meal_id else None,
        hint_if_not_favorite=True,
    )

    if thumb and meal_id:
        await message.reply_photo(
            photo=thumb,
            caption=caption,
            parse_mode=PARSE_MODE,
            reply_markup=keyboard,
        )
    elif meal_id:
        await message.reply_text(
            md_e(f"{meal.get('strMeal') or 'Рецепт'}\n(нет изображения)"),
            parse_mode=PARSE_MODE,
            reply_markup=keyboard,
        )


async def show_favorites_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return
    user_id = update.effective_user.id
    session = get_session()
    try:
        stmt = (
            select(FavoriteRecipe)
            .where(FavoriteRecipe.user_id == user_id)
            .order_by(
                FavoriteRecipe.rating.desc().nulls_last(),
                FavoriteRecipe.created_at.desc(),
            )
        )
        rows = list(session.scalars(stmt).all())
    finally:
        session.close()

    if not rows:
        await update.message.reply_text(
            md_e(
                "Пока нет избранных рецептов. Найди блюдо через «Поиск рецептов» "
                "и нажми «В избранное» под карточкой."
            ),
            parse_mode=PARSE_MODE,
            reply_markup=main_menu_reply_keyboard(),
        )
        return

    await update.message.reply_text(
        md_bold("Избранное")
        + "\n\n"
        + md_e("Ниже карточки блюд с оценкой. Нажми «Открыть рецепт» для полного текста."),
        parse_mode=PARSE_MODE,
    )

    for r in rows:
        title = (r.title.strip() or f"#{r.meal_id}")[:180]
        cap = md_bold(title) + "\n" + _stars_rating_line_md(r.rating)
        open_kb = InlineKeyboardMarkup(
            [[InlineKeyboardButton("📖 Открыть рецепт", callback_data=f"fav_open:{r.meal_id}")]]
        )
        thumb = (r.thumb_url or "").strip()
        if thumb.startswith(("http://", "https://")):
            await update.message.reply_photo(
                photo=thumb[:TELEGRAM_URL_MAX],
                caption=cap[:1024],
                parse_mode=PARSE_MODE,
                reply_markup=open_kb,
            )
        else:
            await update.message.reply_text(
                cap[:1024],
                parse_mode=PARSE_MODE,
                reply_markup=open_kb,
            )

    await update.message.reply_text(
        md_e("Конец списка. Дальше — кнопки меню."),
        parse_mode=PARSE_MODE,
        reply_markup=main_menu_reply_keyboard(),
    )


async def run_recipe_search(
    message: Message,
    context: ContextTypes.DEFAULT_TYPE,
    query: str,
) -> None:
    """Запрос к TheMealDB и отправка карточек результатов (после кнопки «Поиск рецептов»)."""
    q = (query or "").strip()
    if not q:
        await message.reply_text(
            md_e("Введи непустой запрос — например слова ")
            + md_italic("chicken")
            + md_e(" или ")
            + md_italic("pasta")
            + md_e("."),
            parse_mode=PARSE_MODE,
            reply_markup=main_menu_reply_keyboard(),
        )
        return

    await context.bot.send_chat_action(
        chat_id=message.chat_id,
        action=ChatAction.TYPING,
    )

    try:
        meals = await search_meals(q)
    except Exception:
        logger.exception("search_meals")
        await message.reply_text(
            md_e("Не удалось связаться с TheMealDB. Попробуй позже."),
            parse_mode=PARSE_MODE,
            reply_markup=main_menu_reply_keyboard(),
        )
        return

    if not meals:
        await message.reply_text(
            md_e("Ничего не найдено. Попробуй другое слово — чаще срабатывают ")
            + md_bold("английские")
            + md_e(" названия (TheMealDB)."),
            parse_mode=PARSE_MODE,
            reply_markup=main_menu_reply_keyboard(),
        )
        return

    total = len(meals)
    shown = min(total, MAX_SEARCH_RESULTS)
    summary = (
        md_e("По запросу «")
        + md_e(q)
        + md_e("»: найдено ")
        + md_bold(str(total))
        + md_e(", показываю ")
        + md_bold(str(shown))
        + md_e(".")
    )
    await message.reply_text(
        summary,
        parse_mode=PARSE_MODE,
        reply_markup=main_menu_reply_keyboard(),
    )
    uid = message.from_user.id if message.from_user else None
    for meal in meals[:MAX_SEARCH_RESULTS]:
        await _send_recipe_card(message, meal, user_id=uid)


async def on_free_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return
    text = update.message.text.strip()
    if text in (LABEL_SEARCH, LABEL_FAVORITES):
        return

    if not context.user_data.get("waiting_search"):
        await update.message.reply_text(
            md_e(
                "Сначала нажми «Поиск рецептов», затем отправь отдельным сообщением "
                "название блюда (на английском надёжнее)."
            ),
            parse_mode=PARSE_MODE,
            reply_markup=main_menu_reply_keyboard(),
        )
        return

    await run_recipe_search(update.message, context, text)


async def on_meal_detail_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.data or not query.message:
        return

    meal_id = query.data.removeprefix("meal_detail:")
    if not meal_id or meal_id == query.data:
        return

    await query.answer()

    try:
        meal = await lookup_meal(meal_id)
    except Exception:
        logger.exception("lookup_meal in meal_detail")
        await query.message.reply_text(
            md_e("Не удалось загрузить рецепт. Попробуй позже."),
            parse_mode=PARSE_MODE,
            reply_markup=main_menu_reply_keyboard(),
        )
        return

    if not meal:
        await query.message.reply_text(
            md_e("Рецепт не найден в TheMealDB."),
            parse_mode=PARSE_MODE,
            reply_markup=main_menu_reply_keyboard(),
        )
        return

    uid = query.from_user.id
    session = get_session()
    try:
        fav = session.scalars(
            select(FavoriteRecipe).where(
                FavoriteRecipe.user_id == uid,
                FavoriteRecipe.meal_id == meal_id,
            )
        ).first()
        if fav and fav.thumb_url and not _meal_thumb_url(meal):
            meal = {**meal, "strMealThumb": fav.thumb_url.strip()}
    finally:
        session.close()

    await _reply_full_recipe(query.message, meal, uid)


async def on_favorite_open_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Открытие полного рецепта из списка избранного (только свои meal_id)."""
    query = update.callback_query
    if not query or not query.data or not query.from_user or not query.message:
        return

    meal_id = query.data.removeprefix("fav_open:")
    if not meal_id or meal_id == query.data:
        return

    user_id = query.from_user.id
    session = get_session()
    try:
        stmt = select(FavoriteRecipe).where(
            FavoriteRecipe.user_id == user_id,
            FavoriteRecipe.meal_id == meal_id,
        )
        fav_row = session.scalars(stmt).first()
    finally:
        session.close()

    if not fav_row:
        await query.answer("Этого рецепта нет в твоём избранном.", show_alert=True)
        return

    await query.answer()

    try:
        meal = await lookup_meal(meal_id)
    except Exception:
        logger.exception("lookup_meal in fav_open")
        await query.message.reply_text(
            md_e("Не удалось загрузить рецепт. Попробуй позже."),
            parse_mode=PARSE_MODE,
            reply_markup=main_menu_reply_keyboard(),
        )
        return

    if not meal:
        await query.message.reply_text(
            md_e("Рецепт не найден в TheMealDB."),
            parse_mode=PARSE_MODE,
            reply_markup=main_menu_reply_keyboard(),
        )
        return

    if fav_row.thumb_url and not _meal_thumb_url(meal):
        meal = {**meal, "strMealThumb": fav_row.thumb_url.strip()}

    await _reply_full_recipe(query.message, meal, user_id)


async def on_favorite_rating_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.data or not query.from_user or not query.message:
        return

    parts = query.data.split(":")
    if len(parts) != 3 or parts[0] != "fav_rate":
        return
    meal_id, raw_n = parts[1], parts[2]
    if not raw_n.isdigit():
        return
    n = int(raw_n)
    if n < 1 or n > 5:
        return

    user_id = query.from_user.id

    try:
        meal = await lookup_meal(meal_id)
    except Exception:
        logger.exception("lookup_meal in fav_rate")
        await query.answer("Не удалось загрузить рецепт.", show_alert=True)
        return

    if not meal:
        await query.answer("Рецепт не найден.", show_alert=True)
        return

    session = get_session()
    try:
        stmt = select(FavoriteRecipe).where(
            FavoriteRecipe.user_id == user_id,
            FavoriteRecipe.meal_id == meal_id,
        )
        fav = session.scalars(stmt).first()
        if fav:
            fav.rating = n
        else:
            session.add(
                FavoriteRecipe(
                    user_id=user_id,
                    meal_id=meal_id,
                    title=meal.get("strMeal") or f"Meal {meal_id}",
                    thumb_url=meal.get("strMealThumb"),
                    rating=n,
                )
            )
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("on_favorite_rating_callback")
        await query.answer("Не удалось сохранить оценку.", show_alert=True)
        return
    finally:
        session.close()

    await query.answer(f"Оценка: {n} из 5")

    if _message_is_search_recipe_card(query.message):
        try:
            await _edit_search_result_recipe_card(query, meal, user_id, in_favorites=True)
        except Exception:
            logger.exception("refresh search card after rate")
        return

    new_markup = _build_full_recipe_reply_markup(meal, user_id, include_rating=False)
    if query.message.caption is not None:
        new_cap = _meal_caption_md(meal) + _caption_rating_addon(
            user_id, meal_id, hint_if_not_favorite=False
        )
        try:
            await query.edit_message_caption(
                caption=new_cap[:1024],
                parse_mode=PARSE_MODE,
                reply_markup=new_markup,
            )
        except Exception:
            logger.exception("edit_message_caption after rate")
            await query.edit_message_reply_markup(reply_markup=new_markup)
    else:
        await query.edit_message_reply_markup(reply_markup=new_markup)


async def on_favorite_remove_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Снять блюдо с избранного с карточки поиска (кнопка «В избранном»)."""
    query = update.callback_query
    if not query or not query.data or not query.from_user or not query.message:
        return

    meal_id = query.data.removeprefix("fav_remove:")
    if not meal_id or meal_id == query.data:
        return

    user_id = query.from_user.id
    session = get_session()
    try:
        stmt = select(FavoriteRecipe).where(
            FavoriteRecipe.user_id == user_id,
            FavoriteRecipe.meal_id == meal_id,
        )
        fav = session.scalars(stmt).first()
        if not fav:
            await query.answer("Уже нет в избранном.", show_alert=True)
            return
        session.delete(fav)
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("on_favorite_remove_callback")
        await query.answer("Не удалось удалить.", show_alert=True)
        return
    finally:
        session.close()

    await query.answer("Удалено из избранного")

    try:
        meal = await lookup_meal(meal_id)
    except Exception:
        logger.exception("lookup after fav_remove")
        await query.edit_message_reply_markup(reply_markup=None)
        return

    if not meal:
        await query.edit_message_reply_markup(reply_markup=None)
        return

    if _message_is_search_recipe_card(query.message):
        try:
            await _edit_search_result_recipe_card(query, meal, user_id, in_favorites=False)
        except Exception:
            logger.exception("refresh search card after remove")


async def on_favorite_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.data or not query.from_user:
        return

    meal_id = query.data.removeprefix("fav_add:")
    if not meal_id or meal_id == query.data:
        return

    user_id = query.from_user.id
    session = get_session()

    try:
        stmt = select(FavoriteRecipe).where(
            FavoriteRecipe.user_id == user_id,
            FavoriteRecipe.meal_id == meal_id,
        )
        if session.scalars(stmt).first():
            await query.answer("Уже в избранном.", show_alert=True)
            return

        try:
            meal = await lookup_meal(meal_id)
        except Exception:
            logger.exception("lookup_meal in favorite callback")
            await query.answer("Ошибка загрузки рецепта.", show_alert=True)
            return

        if not meal:
            await query.answer("Рецепт не найден в TheMealDB.", show_alert=True)
            return

        fav = FavoriteRecipe(
            user_id=user_id,
            meal_id=meal_id,
            title=meal.get("strMeal") or f"Meal {meal_id}",
            thumb_url=meal.get("strMealThumb"),
        )
        session.add(fav)
        session.commit()

        await query.answer("Добавлено в избранное!")
        new_markup = _recipe_inline_keyboard(meal_id, meal, in_favorites=True)
        new_cap = _meal_caption_md(meal) + _caption_rating_addon(
            user_id, meal_id, hint_if_not_favorite=False
        )
        if query.message.caption is not None:
            try:
                await query.edit_message_caption(
                    caption=new_cap[:1024],
                    parse_mode=PARSE_MODE,
                    reply_markup=new_markup,
                )
            except Exception:
                logger.exception("edit_message_caption after fav_add")
                await query.edit_message_reply_markup(reply_markup=new_markup)
        else:
            await query.edit_message_reply_markup(reply_markup=new_markup)
    except Exception:
        session.rollback()
        logger.exception("on_favorite_callback")
        await query.answer("Не удалось сохранить. Попробуй позже.", show_alert=True)
    finally:
        session.close()
