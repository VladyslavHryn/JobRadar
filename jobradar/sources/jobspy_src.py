"""Indeed / Google Jobs / ZipRecruiter / Bayt через python-jobspy (pip install python-jobspy, Python 3.10+).

Бережно: пауза 3-5 с между запросами, не больше MAX_REQUESTS запросов за вызов, без прокси и обхода капч.
Площадка, ответившая 403/429/блокировкой (или EMPTY_STOP пустыми ответами подряд), на этот вызов закрывается.
LinkedIn и украинские сайты не используются (запрет владельца). Статус площадок: LAST_STATUS."""
from __future__ import annotations

import logging
import random
import re
import time
from datetime import date, datetime

from jobradar.util import parse_date
from jobradar.sources.common import job, monthly_usd, salary_str

SITES = ("indeed", "google")             # проверено вживую
OPTIONAL_SITES = ("zip_recruiter", "bayt")  # включать через SITES_ENABLED, если стабильно работают
SITES_ENABLED = SITES  # google сейчас отдаёт 0 (закрыт); zip_recruiter 403; bayt только ОАЭ без описаний: не включены

QUERIES = ["junior developer", "support engineer", "intern software", "entry level developer", "junior qa",
           "graduate developer", "trainee developer", "junior frontend", "junior backend", "junior fullstack",
           "junior python", "junior javascript", "junior react", "junior node"]
# remote-выдача Indeed живая в usa/canada, в Европе почти пустая (измерено 2026-12-20): их ставим чаще
COUNTRIES = ["usa", "canada", "usa", "uk", "canada", "germany", "spain", "ireland", "netherlands", "poland"]
COUNTRY_NAMES = {"usa": "United States", "canada": "Canada", "uk": "United Kingdom", "germany": "Germany",
                 "netherlands": "Netherlands", "poland": "Poland", "ireland": "Ireland", "spain": "Spain"}

MAX_REQUESTS = 12      # всего запросов к площадкам за один вызов
RESULTS_WANTED = 15
HOURS_OLD = 72
PAUSE = (3.0, 5.0)     # секунд между запросами
EMPTY_STOP = 2         # столько пустых ответов подряд закрывают площадку на вызов (если до этого не было ни одной выдачи)

LAST_STATUS: dict[str, dict] = {}  # site -> {"requests", "rows", "closed": причина|None}

_BLOCK = re.compile(r"\b(403|429)\b|forbidden|too many requests|captcha|blocked|cloudflare|unusual traffic", re.I)


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.msgs: list[str] = []

    def emit(self, record):
        self.msgs.append(record.getMessage())


def _val(v):
    """NaN/None/NaT -> None."""
    if v is None:
        return None
    try:
        if v != v:
            return None
    except Exception:
        pass
    if isinstance(v, str) and not v.strip():
        return None
    return v


def _scrape(site: str, query: str, country: str):
    """Один запрос. Возвращает (DataFrame|None, block_reason|None)."""
    try:
        from jobspy import scrape_jobs
    except ImportError as e:  # pragma: no cover
        return None, f"python-jobspy не установлен: {e}"
    cap = _Capture()
    lg = logging.getLogger("JobSpy")
    lg.addHandler(cap)
    root_js = logging.getLogger("jobspy")
    root_js.addHandler(cap)
    kw = dict(site_name=[site], search_term=query, is_remote=True, results_wanted=RESULTS_WANTED,
              hours_old=HOURS_OLD, country_indeed=country, verbose=0)
    if site == "google":
        kw["google_search_term"] = f"{query} remote jobs in {COUNTRY_NAMES.get(country, country)} since last 3 days"
        kw["location"] = COUNTRY_NAMES.get(country, country)
    try:
        df = scrape_jobs(**kw)
    except Exception as e:
        msg = f"{type(e).__name__}: {e}"
        return None, (msg if _BLOCK.search(msg) else "error " + msg[:150])
    finally:
        lg.removeHandler(cap)
        root_js.removeHandler(cap)
    blocked = next((m for m in cap.msgs if _BLOCK.search(m)), None)
    if df is None or len(df) == 0:
        if blocked:
            return df, blocked[:150]
        if cap.msgs:  # площадка залогировала ошибку и ничего не вернула: считаем закрытой
            return df, "пусто + ошибка: " + cap.msgs[0][:120]
    return df, None


def _to_job(row: dict, site: str) -> dict | None:
    title, url = _val(row.get("title")), _val(row.get("job_url"))
    if not title or not url:
        return None
    lo, hi = _val(row.get("min_amount")), _val(row.get("max_amount"))
    cur, per = _val(row.get("currency")), _val(row.get("interval"))
    d = _val(row.get("date_posted"))
    posted = d.isoformat() if isinstance(d, (date, datetime)) else parse_date(d)
    remote = _val(row.get("is_remote"))
    return job(url=str(url), company=_val(row.get("company")) or "?", title=str(title),
               source=f"jobspy_{site}", location=str(_val(row.get("location")) or ""),
               description=str(_val(row.get("description")) or ""),
               apply_url=_val(row.get("job_url_direct")) or None, posted_at=posted,
               salary=salary_str(lo, hi, cur, per), salary_min_usd=monthly_usd(lo, cur, per),
               seniority_hint=_val(row.get("job_level")), remote=bool(remote) if remote is not None else None)


def _plan(sites, limit: int) -> list[tuple[str, str, str]]:
    """Чередуем площадки; запросы/страны ротируются по дню, чтобы разные дни покрывали разное."""
    shift = date.today().toordinal()
    per_site = {}
    for s in sites:
        combos = [(QUERIES[(i * 3 + shift) % len(QUERIES)], COUNTRIES[(i + shift) % len(COUNTRIES)])
                  for i in range(limit)]
        per_site[s] = combos
    plan = []
    for i in range(limit):
        for s in sites:
            plan.append((s, *per_site[s][i]))
    return plan[:limit]


def jobspy_jobs(want, sites=None, max_requests: int | None = None, pause=None) -> list[dict]:
    limit = max_requests or MAX_REQUESTS
    sites = tuple(sites or SITES_ENABLED)
    pause = PAUSE if pause is None else pause
    LAST_STATUS.clear()
    for s in sites:
        LAST_STATUS[s] = {"requests": 0, "rows": 0, "closed": None, "_empty": 0}
    out, seen, first = [], set(), True
    for site, query, country in _plan(sites, limit):
        st = LAST_STATUS[site]
        if st["closed"]:
            continue
        if not first:
            time.sleep(random.uniform(*pause))
        first = False
        st["requests"] += 1
        df, reason = _scrape(site, query, country)
        if reason:
            st["closed"] = reason
            continue
        rows = [] if df is None else df.to_dict("records")
        st["rows"] += len(rows)
        if not rows:
            st["_empty"] += 1
            # узкий запрос может быть пустым легально: закрываем, только если площадка за вызов ничего не давала
            if st["_empty"] >= EMPTY_STOP and not st.get("_ok"):
                st["closed"] = f"пустой ответ {EMPTY_STOP} раза подряд"
            continue
        st["_empty"] = 0
        st["_ok"] = True
        for r in rows:
            j = _to_job(r, site)
            if j and j["url"] not in seen and want(j["title"]):
                seen.add(j["url"])
                out.append(j)
    for st in LAST_STATUS.values():
        st.pop("_empty", None)
        st.pop("_ok", None)
    return out
