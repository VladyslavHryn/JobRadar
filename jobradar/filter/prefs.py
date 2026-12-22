"""Что человек сам выбрал в «Фильтрах» (панель). Значения по умолчанию повторяют прежние правила."""
from __future__ import annotations

import re
import time

from jobradar.config import load_profile, load_settings

DEFAULT = {"level": "open", "roles": [], "office": False, "c1": False}
_CACHE: list = [0.0, dict(DEFAULT), ""]
_CITY = {"kyiv": r"kyiv|kiev|київ|киев", "lviv": r"lviv|львів|львов", "kharkiv": r"kharkiv|харків|харьков",
         "odesa": r"odesa|odessa|одес", "dnipro": r"dnipro|дніпро|днепр"}


def get() -> tuple[dict, str]:
    """(настройки, регулярка своего города или пусто). Кэш на 5 секунд: проверка идёт по тысячам вакансий."""
    if time.time() - _CACHE[0] > 5:
        try:
            p = {**DEFAULT, **(load_settings().get("filters") or {})}
            city = str(load_profile().get("city") or "").strip().lower() if p["office"] else ""
            _CACHE[1:] = [p, _CITY.get(city, re.escape(city)) if city else ""]
        except Exception:
            pass
        _CACHE[0] = time.time()
    return _CACHE[1], _CACHE[2]


def reset() -> None:
    _CACHE[0] = 0.0


def own_city(text: str) -> bool:
    city = get()[1]
    return bool(city) and bool(re.search(city, text or "", re.I))


_ROLE_NAMES = {"dev": "software development", "qa": "QA and testing", "support": "technical support and system administration",
               "data": "data and analytics", "seo": "SEO"}


def prompt_lines() -> str:
    """Те же выборы для ИИ-проверки: они важнее общих правил."""
    p, _ = get()
    out = []
    if p["level"] == "two":
        out.append("A requirement of up to two years of experience is also level_ok = yes; level_ok = no only for 3+ years, mid, senior or lead.")
    elif p["level"] == "junior":
        out.append("level_ok = yes only when the posting itself says it is junior, intern, trainee, entry level or needs no experience.")
    if p["roles"]:
        out.append("role_ok = yes ONLY for: " + ", ".join(_ROLE_NAMES.get(r, r) for r in p["roles"]) + ".")
    if p["office"] and load_profile().get("city"):
        out.append(f"Office or hybrid work in {load_profile()['city']} is also fine (location_ok = yes).")
    if p["c1"]:
        out.append("A C1 English requirement is not a reason to refuse.")
    return ("\nThe candidate's own choices, they override the rules above:\n" + "\n".join(out)) if out else ""
