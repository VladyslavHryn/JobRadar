"""Нанимает ли работодатель по всему миру, хотя в поле места названа одна чужая страна.

Два признака: одна и та же удалённая роль открыта сразу в нескольких странах разных частей света
(так публикуют контрактные вакансии, у которых сайт требует указать страну), или об этом прямо сказано в тексте.
Это не пропуск, а повод спросить ИИ-проверку и человека: сам по себе признак Украину не обещает."""
from __future__ import annotations

import re

_REGIONS = {
    "eu": "portugal spain romania poland bulgaria greece croatia czechia czech_republic hungary latvia lithuania estonia germany france "
          "italy ireland netherlands belgium austria sweden finland denmark slovenia slovakia cyprus malta norway switzerland united_kingdom uk",
    "east": "serbia moldova georgia armenia kazakhstan turkey türkiye albania north_macedonia montenegro bosnia azerbaijan uzbekistan",
    "latam": "argentina brazil colombia mexico chile peru uruguay costa_rica ecuador",
    "asia": "philippines india vietnam indonesia malaysia thailand pakistan sri_lanka bangladesh singapore japan",
    "africa": "south_africa egypt nigeria kenya morocco tunisia ghana",
}  # США, Канады и Австралии нет нарочно: набор «США + Канада + Британия» это не весь мир
_REGION_OF = {name.replace("_", " "): region for region, names in _REGIONS.items() for name in names.split()}
_COUNTRY = re.compile(r"\b(" + "|".join(sorted(map(re.escape, _REGION_OF), key=len, reverse=True)) + r")\b", re.I)
_US_STATE = re.compile(r"\b(?:atlanta|savannah|augusta|united states|usa?)\b", re.I)  # «Atlanta, Georgia» это не страна Грузия
_RESELLERS = re.compile(r"^\s*jobgether\b", re.I)  # перепечатывает чужие вакансии по странам: набор стран ничего не говорит

SAYS_OPEN = re.compile(
    r"\bsimilar (?:regions?|countries|time ?zones?)\b|"
    r"\b(?:applicants|candidates|applications) from (?:anywhere|(?:any|all) (?:country|countries|location|over the world))\b(?! in (?:the )?(?:US|U\.S|United|EU|Canada|UK))|"
    r"\b(?:disregard|ignore) the (?:listed|above|stated) (?:countr\w+|locations?)\b|"
    r"\bhire (?:people |talent )?(?:from )?anywhere\b|\bwork(?:ing)? from any country\b", re.I)


def countries(places: list[str]) -> set[str]:
    out: set[str] = set()
    for p in places:
        found = {m.lower() for m in _COUNTRY.findall(p or "")}
        if _US_STATE.search(p or ""):
            found.discard("georgia")
        out |= found
    return out


def wide(company: str, places: list[str]) -> set[str]:
    """Страны роли, если их не меньше трёх и они из разных частей света. Иначе пусто."""
    if _RESELLERS.search(company or ""):
        return set()
    got = countries(places)
    return got if len(got) >= 3 and len({_REGION_OF[c] for c in got}) >= 2 else set()


def open_elsewhere(job: dict) -> str:
    """Чем подтверждается найм за пределами названной страны, или пустая строка. job["_places"]: места той же роли у той же компании."""
    got = wide(job.get("company") or "", [job.get("location") or "", *(job.get("_places") or [])])
    if got:
        return f"the same remote role is posted for {len(got)} countries in different parts of the world ({', '.join(sorted(got)[:8])})"
    m = SAYS_OPEN.search((job.get("description") or "")[:9000])
    return f"the posting says: “{m.group(0)}”" if m else ""
