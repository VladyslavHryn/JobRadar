"""Workday (myworkdayjobs.com): публичное CXS-API карьерных сайтов. Подаётся вручную (нужен аккаунт), поэтому
вакансии уходят в «link_only».

Слаг: «tenant.wd5/Site», например «nvidia.wd5/NVIDIAExternalCareerSite».
Бережно: поиск на стороне Workday по нескольким словам (а не выгрузка всех вакансий), максимум 2 страницы
по 20 на слово, описание качаем только для подходящих заголовков и только тех, которых ещё нет в базе.
"""
from __future__ import annotations

import re
import threading
import time
import urllib.parse

from jobradar import db
from jobradar.util import HttpError, get_json, html_to_text, parse_date, post_json
from jobradar.sources.common import job
from jobradar.sources import apis
from jobradar.sources import throttle
from jobradar.sources.throttle import polite

QUERIES = ("junior", "intern", "entry level", "graduate", "support", "qa")
PAGE = 20
MAX_PAGES = 1  # по умолчанию одна страница на слово
PAGES_BY_QUERY = {"junior": 2, "intern": 2}  # самые продуктивные слова: две страницы
_GLOBAL = threading.Semaphore(3)  # одновременно не больше 3 запросов к Workday во всём процессе
_COOLDOWN_S = 120
_cool_lock = threading.Lock()
_cool: dict[str, float] = {}  # хост тенанта -> до какого времени молчим (после 429 именно этого хоста)


class Throttled(Exception):
    pass


# Долгий cooldown хоста после 429: 1 ч -> 3 ч -> 24 ч, хранится в data/api_budget.json (ключ _cooldown) между прогонами.
COOLDOWN_STEPS = [3600, 3 * 3600, 24 * 3600]
_now = time.time  # подменяется в тестах


def host_cooldown_left(host: str) -> float:
    with apis._budget_lock:
        c = (apis._load_budget().get("_cooldown") or {}).get(f"workday:{host}") or {}
    return max(0.0, float(c.get("until") or 0) - _now())


def _cool_host(host: str) -> float:
    """429 на хосте: следующий уровень cooldown. Не сдвигаем уже идущий (параллельные потоки не повышают уровень разом)."""
    with apis._budget_lock:
        allb = apis._load_budget()
        c = allb.setdefault("_cooldown", {}).get(f"workday:{host}") or {}
        now = _now()
        if float(c.get("until") or 0) > now:
            return float(c["until"])
        lvl = min(int(c.get("level", -1)) + 1, len(COOLDOWN_STEPS) - 1)
        until = now + COOLDOWN_STEPS[lvl]
        allb["_cooldown"][f"workday:{host}"] = {"until": until, "level": lvl}
        apis._save_budget(allb)
        return until


def _host_ok(host: str) -> None:
    """Успешный ответ: уровень cooldown сбрасывается."""
    with apis._budget_lock:
        allb = apis._load_budget()
        cd = allb.get("_cooldown") or {}
        if f"workday:{host}" in cd and float(cd[f"workday:{host}"].get("until") or 0) <= _now():
            del cd[f"workday:{host}"]
            apis._save_budget(allb)


def _gate(host: str) -> None:
    if host_cooldown_left(host) > 0:
        raise Throttled(f"workday cooldown {host}")
    with _cool_lock:
        until = _cool.get(host, 0.0)
    if time.time() < until:
        raise Throttled(f"workday cooldown {host}")


_SLUG = re.compile(r"^([a-z0-9-]+)\.(wd\d+)/([^/\s]+)$", re.I)


def parse_slug(slug: str) -> tuple[str, str, str]:
    m = _SLUG.match(slug.strip())
    if not m:
        raise ValueError(f"workday slug: {slug}")
    return m[1].lower(), m[2].lower(), m[3]


def _call(fn, host: str, path: str, *a):
    _gate(host)
    with _GLOBAL, polite(host, concurrency=1, gap=0.8):
        _gate(host)
        throttle.count_request()
        try:
            r = fn(f"https://{host}{path}", *a, timeout=20, retries=0)
        except HttpError as e:
            if e.status == 429:
                with _cool_lock:
                    _cool[host] = time.time() + _COOLDOWN_S
                _cool_host(host)  # Retry-After учтён в util (cooldown хоста); здесь долгий уровень на сутки
                raise Throttled(f"429 {host}") from None
            raise
        _host_ok(host)
        return r


def _post(host: str, path: str, payload: dict) -> dict:
    return _call(post_json, host, path, payload)


def _get(host: str, path: str) -> dict:
    return _call(get_json, host, path)


_LOCALE = re.compile(r"^/[a-z]{2}-[A-Za-z]{2}(?=/)")


def norm_url(url: str) -> str:
    """Сравнение URL без локали (/en-US/), без query и хвостового слэша; хост в нижнем регистре."""
    sp = urllib.parse.urlsplit(url or "")
    return f"{sp.netloc.lower()}{_LOCALE.sub('', sp.path).rstrip('/')}"


def _known_set(urls: list[str]) -> set[str]:
    """Нормализованные URL, которые уже в базе: один SELECT IN на тенанта (с вариантами с локалью и без)."""
    variants = []
    for u in urls:
        variants.append(u)
        sp = urllib.parse.urlsplit(u)
        variants.append(urllib.parse.urlunsplit((sp.scheme, sp.netloc, "/en-US" + sp.path, "", "")))
    return {norm_url(u) for u in db.known_urls(variants)}


def search_postings(slug: str, query: str, pages: int | None = None) -> list[dict]:
    pages = pages or PAGES_BY_QUERY.get(query, MAX_PAGES)
    tenant, wd, site = parse_slug(slug)
    host = f"{tenant}.{wd}.myworkdayjobs.com"
    out = []
    for p in range(pages):
        d = _post(host, f"/wday/cxs/{tenant}/{site}/jobs",
                  {"appliedFacets": {}, "limit": PAGE, "offset": p * PAGE, "searchText": query})
        rows = d.get("jobPostings") or []
        out += rows
        if len(rows) < PAGE or (p + 1) * PAGE >= int(d.get("total") or 0):
            break
    return out


def _cooling_result(host: str):
    left = host_cooldown_left(host)
    return throttle.cooling(f"workday {host}: cooldown после 429, ещё {int(left // 60)} мин", _now() + left)


def workday(slug: str, want) -> list[dict]:
    tenant, wd, site = parse_slug(slug)
    host = f"{tenant}.{wd}.myworkdayjobs.com"
    if host_cooldown_left(host) > 0:  # хост в долгом cooldown: не стучимся, в статистике это не ошибка
        return _cooling_result(host)
    seen: dict[str, dict] = {}
    for q in QUERIES:
        try:
            rows = search_postings(slug, q)
        except Throttled:
            if not seen:
                return _cooling_result(host)  # ничего не собрали: хост ушёл в cooldown
            break
        for r in rows:
            path = r.get("externalPath")
            if path and path not in seen and want(r.get("title", "")):
                seen[path] = r
    out = []
    urls = {path: f"https://{host}/{site}{path}" for path in seen}
    known = _known_set(list(urls.values()))
    for path, r in seen.items():
        url = urls[path]
        if norm_url(url) in known:  # уже в базе: описание не качаем
            out.append(job(url=url, company=tenant, title=r["title"], source="workday", location=r.get("locationsText", ""),
                           ats="workday", ats_slug=slug, ats_job_id=path.rsplit("_", 1)[-1]))
            continue
        try:
            info = (_get(host, f"/wday/cxs/{tenant}/{site}{path}").get("jobPostingInfo") or {})
        except Throttled:
            break  # Workday просит помедлить: отдаём собранное, остальное доберём в следующем прогоне
        except HttpError:
            continue
        loc = info.get("location") or r.get("locationsText", "")
        extra = info.get("additionalLocations") or []
        if extra:
            loc += " / " + ", ".join(extra)
        remote = (info.get("remoteType") or "").strip()
        if remote:
            loc += f" ({remote})"
        out.append(job(url=info.get("externalUrl") or url, company=_company(tenant, info), title=info.get("title") or r["title"],
                       source="workday", location=loc, description=html_to_text(info.get("jobDescription")),
                       ats="workday", ats_slug=slug, ats_job_id=info.get("jobReqId") or path.rsplit("_", 1)[-1],
                       posted_at=parse_date(info.get("startDate")), remote=("remote" in remote.lower()) or None))
    return out


def _company(tenant: str, info: dict) -> str:
    return (info.get("hiringOrganization") or {}).get("name") or tenant


def probe(slug: str) -> int:
    """Один запрос: число вакансий на сайте (0 и ошибка = тенант не годится)."""
    tenant, wd, site = parse_slug(slug)
    d = _post(f"{tenant}.{wd}.myworkdayjobs.com", f"/wday/cxs/{tenant}/{site}/jobs",
              {"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""})
    return int(d.get("total") or 0)
