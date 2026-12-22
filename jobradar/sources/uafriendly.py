"""Компании, которые нанимают из Украины: по уже собранным вакансиям (Украина в локации или в описании).

Что даёт: 1) их вакансии получают бонус в скоринге; 2) для них мягче отсев «нет признака джуна» (если опыт
прямо не 2+ года, вакансия идёт в ленту); 3) к их ATS-доскам подбираются слаги, чтобы следить за всеми вакансиями.
Состояние: data/ua_friendly.json. Строится запросом к базе (без сети); подбор слагов порциями, с паузами.
"""
from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor

from jobradar import db
from jobradar.config import DATA
from jobradar.util import norm_company

PATH = DATA / "ua_friendly.json"
LOC = re.compile(r"ukrain|україн|kyiv|kiev|київ", re.I)
DESC = re.compile(r"(?:from|in|within|across|based in|candidates? (?:from|in)|hire in|team in|located in|residents? of)\s+"
                  r"(?:the\s+)?ukraine|ukraine[- ]based|ukrainian (?:citizens?|candidates?)", re.I)
RESOLVE_PER_RUN = 25
ATS_TRY = ("greenhouse", "ashby", "lever", "recruitee", "breezy", "smartrecruiters")  # workable/personio троттлят

_cache: dict | None = None


def _load() -> dict:
    global _cache
    if _cache is None:
        try:
            _cache = json.loads(PATH.read_text(encoding="utf-8"))
        except Exception:
            _cache = {"companies": {}, "resolved": {}}
    return _cache


def is_friendly(company: str) -> bool:
    return norm_company(company or "") in _load()["companies"]


def build() -> dict:
    """Пересобрать список из базы. Возвращает {'companies': N, 'with_board': M}."""
    st = _load()
    comps = st["companies"]
    with db.db() as con:
        for ats, slug, company, loc, desc in con.execute(
                "SELECT ats, ats_slug, company, location, substr(description,1,6000) FROM jobs "
                "WHERE location LIKE '%kra%' OR location LIKE '%yiv%' OR location LIKE '%iev%' OR description LIKE '%kraine%'"):
            if not (LOC.search(loc or "") or DESC.search(desc or "")):
                continue
            k = norm_company(company or "")
            if not k or k == "company":
                continue
            e = comps.setdefault(k, {"name": company, "boards": [], "jobs": 0})
            e["jobs"] += 1
            if ats and slug and [ats, slug] not in e["boards"] and ats not in ("himalayas", "other", "hn"):
                e["boards"].append([ats, slug])
    _save(st)
    return {"companies": len(comps), "with_board": sum(1 for e in comps.values() if e["boards"] or st["resolved"].get(norm_company(e["name"])))}


def _save(st: dict) -> None:
    try:
        PATH.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def resolve_boards(limit: int = RESOLVE_PER_RUN) -> int:
    """Подобрать ATS-слаги для компаний без доски: по одному лёгкому запросу на вариант слага. Порциями."""
    from jobradar.sources.ats import PROBES
    from jobradar.sources.resolver import _variants, remember
    st = _load()
    todo = [e for k, e in st["companies"].items() if not e["boards"] and k not in st["resolved"]][:limit]
    found = 0

    def work(e):
        for slug in _variants(e["name"])[:3]:
            for ats in ATS_TRY:
                try:
                    if PROBES[ats](slug) > 0:
                        return e, (ats, slug)
                except Exception:
                    pass
                time.sleep(0.15)
        return e, None

    with ThreadPoolExecutor(4) as ex:
        for e, hit in ex.map(work, todo):
            st["resolved"][norm_company(e["name"])] = list(hit) if hit else []
            if hit:
                e["boards"].append(list(hit))
                remember(*hit)
                found += 1
    # доски, найденные по базе, тоже должны попасть в обычный сбор
    for e in st["companies"].values():
        for ats, slug in e["boards"]:
            remember(ats, slug)
    _save(st)
    return found
