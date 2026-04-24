"""Асинхронный клиент TheMealDB (публичный API, без ключа)."""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

BASE_URL = "https://www.themealdb.com/api/json/v1/1"
DEFAULT_TIMEOUT = httpx.Timeout(20.0)


def _parse_meals_payload(data: Any) -> list[dict[str, Any]]:
    """Достаёт список блюд из JSON ответа search.php / lookup.php."""
    if not isinstance(data, dict):
        return []
    raw = data.get("meals")
    if raw is None:
        return []
    if not isinstance(raw, list):
        return []
    return [m for m in raw if isinstance(m, dict)]


async def search_meals(query: str) -> list[dict[str, Any]]:
    """
    Поиск блюд по названию (эндпоинт search.php?s=...).
    Пустой запрос не отправляется в API.
    """
    q = (query or "").strip()
    if not q:
        return []
    try:
        async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT) as client:
            r = await client.get(f"{BASE_URL}/search.php", params={"s": q})
            r.raise_for_status()
            data = r.json()
    except httpx.HTTPError:
        logger.exception("TheMealDB search failed")
        raise
    except ValueError:
        logger.exception("TheMealDB search: invalid JSON")
        raise
    return _parse_meals_payload(data)


async def lookup_meal(meal_id: str) -> dict[str, Any] | None:
    try:
        async with httpx.AsyncClient(timeout=DEFAULT_TIMEOUT) as client:
            r = await client.get(f"{BASE_URL}/lookup.php", params={"i": meal_id})
            r.raise_for_status()
            data = r.json()
    except httpx.HTTPError:
        logger.exception("TheMealDB lookup failed")
        raise
    except ValueError:
        logger.exception("TheMealDB lookup: invalid JSON")
        raise
    meals = _parse_meals_payload(data)
    return meals[0] if meals else None
