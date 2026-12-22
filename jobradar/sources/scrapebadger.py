"""Google Jobs через платный API ScrapeBadger (GET /v1/google/jobs/search, mode=serp).

Сервис сам ходит в Google; ключ в .env: SCRAPEBADGER_API_KEY. Без ключа молчит.
Стоимость: 20 кредитов за запрос (~10 вакансий), при регистрации 1000 бесплатных кредитов = 50 запросов, поэтому
жёсткий суточный бюджет запросов (SCRAPEBADGER_MAX_REQUESTS_PER_DAY, по умолчанию 25), счётчик в
data/scrapebadger_budget.json. 401/402/403/429 останавливают источник. Только Google Jobs: без LinkedIn и без unblock.
Схема ответа взята из официальной документации (OpenAPI); живой проверки с ключом ещё не было.
"""
from __future__ import annotations

import json
import math
import os
import re
from urllib.parse import urlsplit
import threading
import urllib.parse
from datetime import datetime, timedelta, timezone

from jobradar.config import DATA
from jobradar.util import HttpError, atomic_write_text, get_json, html_to_text, parse_date
from jobradar.sources import throttle
from jobradar.sources.common import job, monthly_usd, salary_str

URL = "https://scrapebadger.com/v1/google/jobs/search"
BUDGET = DATA / "scrapebadger_budget.json"
QUERIES = ["junior software developer", "entry level QA engineer", "junior frontend developer",
           "junior backend developer", "technical support engineer entry level", "intern software engineer",
           "junior python developer", "junior data analyst", "IT support junior", "junior web developer"]
COUNTRIES = ["us", "gb", "us", "ie", "gb", "de"]  # gl = страна выдачи; в us/gb больше remote «Anywhere», в ca/pl/es чаще офисы (проверено вживую)
FATAL = (401, 402, 403, 429)
MAX_PER_CALL = 5   # запросов за один вызов (прогон идёт каждые 30 минут, бюджет платный)
SLOTS = 4          # сутки делятся на 4 слота по 6 часов; к концу слота можно потратить не больше (слот+1)/4 лимита
_lock = threading.Lock()


def _slot(now: datetime | None = None) -> int:
    return (now or datetime.now()).hour * SLOTS // 24


def _read() -> dict:
    try:
        return json.loads(BUDGET.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _budget_left(today: str, per_day: int) -> int:
    d = _read()
    return per_day - (d.get("n", 0) if d.get("day") == today else 0)


def _spend(today: str, n: int = 1) -> None:
    """Списывать ДО запроса: запрос, оборвавшийся по сети или дедлайну, всё равно мог быть оплачен."""
    with _lock:
        d = _read()
        cur = d.get("n", 0) if d.get("day") == today else 0
        try:
            atomic_write_text(BUDGET, json.dumps({"day": today, "n": cur + n}))
        except OSError:
            pass


def _exhaust(today: str, per_day: int) -> None:
    with _lock:
        try:
            atomic_write_text(BUDGET, json.dumps({"day": today, "n": per_day}))
        except OSError:
            pass


_REL = re.compile(r"(\d+)\s*(hour|day|week|month)s?\s+ago", re.I)


def _posted(v) -> str | None:
    """«3 days ago» -> ISO; иначе обычный разбор даты."""
    if not v:
        return None
    m = _REL.search(str(v))
    if m:
        n, unit = int(m.group(1)), m.group(2).lower()
        delta = {"hour": timedelta(hours=n), "day": timedelta(days=n), "week": timedelta(weeks=n), "month": timedelta(days=30 * n)}[unit]
        return (datetime.now(timezone.utc) - delta).isoformat()
    if re.search(r"just posted|today", str(v), re.I):
        return datetime.now(timezone.utc).isoformat()
    return parse_date(v)


# 2026-12-21: Google отдаёт 2–5 вариантов «где подать». Агрегаторы без формы отклика или закрытые для Украины берём в последнюю очередь:
# если других вариантов нет, вакансию выбрасываем (на них мы тратили время и платные запросы впустую).
BAD_APPLY = re.compile(r"jobleads|dice|ziprecruiter|monster|careerbuilder|talents? by vaia|studysmarter|talent\.com|myownjobsite|wayup|prosple|"
                       r"rolelagoon|newyearjobs|workify|likesyou|hireorbit|optimhire|unaux|remote jobs today|biblioteka|библиотека|linkedin|"
                       r"learn4good|jooble|adzuna|careerjet|jobrapido|neuvoo|whatjobs|career\.io", re.I)
GOOD_APPLY = re.compile(r"himalayas|remotive|greenhouse|lever|ashby|workable|smartrecruiters|recruitee|bamboohr|breezy|personio|teamtailor|"
                        r"workday|career|jobs\.|company|official|directly on (?!jobleads|dice|ziprecruiter|linkedin|indeed|talent)", re.I)


def _pick_apply_link(j: dict) -> str | None:
    opts = [o for o in (j.get("apply_options") or []) if o.get("link")]
    if not opts:
        return (j.get("apply_links") or [None])[0] or j.get("url") or None
    label = lambda o: f"{o.get('source') or ''} {o.get('title') or ''} {urlsplit(o['link']).netloc}"
    for o in opts:
        if GOOD_APPLY.search(label(o)) and not BAD_APPLY.search(label(o)):
            return o["link"]
    for o in opts:
        if not BAD_APPLY.search(label(o)):
            return o["link"]
    return None  # все варианты агрегаторы без формы или закрытые для Украины


def _to_job(j: dict) -> dict | None:
    title = j.get("title") or ""
    link = _pick_apply_link(j)
    if not link:
        return None
    ext = j.get("detected_extensions") or {}
    sal = j.get("salary") if isinstance(j.get("salary"), dict) else {}
    lo = float(sal["min"]) if sal.get("min") not in (None, "") else None
    hi = float(sal["max"]) if sal.get("max") not in (None, "") else None
    period = (sal.get("period") or "").lower() or None
    cur = sal.get("currency") or None
    sal_txt = ext.get("salary") if isinstance(ext.get("salary"), str) else None  # «30K–50K a year»
    loc = j.get("location") or ""
    remote = True if (j.get("work_from_home") or "remote" in loc.lower()) else None
    return job(url=link, company=j.get("company_name"), title=title, source="scrapebadger_google",
               location=loc, description=html_to_text(j.get("description")), posted_at=_posted(ext.get("posted_at") or j.get("posted_at")),
               salary=salary_str(lo, hi, cur, period) if (lo or hi) else sal_txt,
               salary_min_usd=monthly_usd(lo, cur, period) if lo else None,
               seniority_hint=j.get("schedule_type") or j.get("job_type") or None, remote=remote)


def scrapebadger_google(want, on_batch=None) -> list[dict]:
    key = os.environ.get("SCRAPEBADGER_API_KEY")
    if not key:
        return []
    per_day = int(os.environ.get("SCRAPEBADGER_MAX_REQUESTS_PER_DAY", "25") or 25)
    today = datetime.now().strftime("%Y-%m-%d")
    left = _budget_left(today, per_day)
    # слоты: за прогон не больше ceil(лимит/4), и к концу слота нарастающим итогом не больше (слот+1)*ceil(лимит/4)
    per_slot = math.ceil(per_day / SLOTS)
    spent = per_day - left
    allowed = min(MAX_PER_CALL, per_slot, left, per_slot * (_slot() + 1) - spent)
    if allowed <= 0:
        return []
    emit = on_batch or throttle.emit_partial  # купленное отдаём сразу: дедлайн сбора его не потеряет
    seed = datetime.now().toordinal() * 7 + spent
    out, seen = [], set()
    err = None
    for i in range(allowed):
        q = QUERIES[(seed + i) % len(QUERIES)]
        gl = COUNTRIES[(seed + i * 3) % len(COUNTRIES)]
        params = {"q": q + " remote", "gl": gl, "hl": "en", "mode": "serp"}  # ltype/date_posted дают 0 вакансий (проверено вживую)
        _spend(today)
        try:
            data = get_json(URL + "?" + urllib.parse.urlencode(params), headers={"x-api-key": key}, timeout=60, retries=0)
        except HttpError as e:
            if e.status in FATAL:
                err = f"HTTP {e.status}: источник остановлен"
                if e.status in (402, 429):
                    _exhaust(today, per_day)
                break
            continue
        except Exception:
            continue
        batch = []
        for j in data.get("jobs") or data.get("jobs_results") or []:
            try:
                jb = _to_job(j)
                if not jb or jb["url"] in seen or not want(jb["title"]):
                    continue
                seen.add(jb["url"])
                batch.append(jb)
            except Exception:
                continue
        out.extend(batch)
        try:
            emit(batch)
        except Exception:
            pass
    if err:
        r = throttle.FetchResult(out)
        r.error = err
        return r
    return out
