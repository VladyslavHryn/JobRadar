"""Агрегаторы с API-ключами: Adzuna, Jooble, Careerjet. Без ключа в .env источник молча пропускается.

Ключи (.env): ADZUNA_APP_ID, ADZUNA_APP_KEY, JOOBLE_KEY, CAREERJET_KEY.
Сниппеты у агрегаторов короткие; apply_url = ссылка агрегатора, форму на ATS ищет resolver.
Все запросы последовательные (один хост за раз), 401/403/429 прерывают источник без повторов.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import threading
import time
import urllib.parse
from datetime import datetime

from jobradar.config import DATA
from jobradar.util import HttpError, atomic_write_text, get_json, html_to_text, parse_date, post_json
from jobradar.sources.common import job, monthly_usd, salary_str
from jobradar.sources import throttle
from jobradar.sources.throttle import FetchResult

log = logging.getLogger("jobradar.apis")

KEYWORDS = ["junior developer", "intern", "entry level", "trainee", "graduate developer", "support engineer",
            "junior qa", "frontend", "backend", "fullstack", "python", "javascript", "react", "node"]

# Лимиты на один вызов функции (бесплатные тарифы)
ADZUNA_MAX_REQUESTS = 40   # при паузе 2.5 с это <= 24 запросов/мин
ADZUNA_PAUSE = 2.5
JOOBLE_MAX_REQUESTS = 40   # бесплатно 100 запросов/сутки на ключ: оставляем запас на повторные запуски
JOOBLE_PAUSE = 1.0
CAREERJET_MAX_REQUESTS = 40
CAREERJET_PAUSE = 1.0
FATAL = (401, 403, 429)

# Суточные счётчики запросов (как scrapebadger_budget.json): переживают перезапуск и несколько прогонов в сутки.
BUDGET_PATH = DATA / "api_budget.json"
DAILY_LIMIT = {"jooble": 90, "careerjet": 150, "adzuna": 200}  # у Jooble бесплатно 100/сутки на ключ: запас 10
_budget_lock = threading.Lock()


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def _now() -> float:
    return time.time()


def _load_budget() -> dict:
    try:
        d = json.loads(BUDGET_PATH.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save_budget(allb: dict) -> None:
    try:
        atomic_write_text(BUDGET_PATH, json.dumps(allb, ensure_ascii=False))
    except OSError:
        pass


def budget_left(name: str) -> int:
    with _budget_lock:
        d = _load_budget().get(name) or {}
        return DAILY_LIMIT[name] - (d.get("n", 0) if d.get("day") == _today() else 0)


def _spend(name: str, n: int = 1) -> None:
    """Списать запрос ДО его отправки: упавший по сети запрос всё равно мог уйти и быть засчитан сервисом."""
    throttle.count_request(n)
    with _budget_lock:
        allb = _load_budget()
        d = allb.get(name) or {}
        cur = d.get("n", 0) if d.get("day") == _today() else 0
        allb[name] = {**d, "day": _today(), "n": cur + n}  # прочие поля (disabled_until) сохраняем
        _save_budget(allb)


def _exhaust(name: str) -> None:
    """429/лимит от сервиса: до конца суток источник не трогаем."""
    with _budget_lock:
        allb = _load_budget()
        allb[name] = {**(allb.get(name) or {}), "day": _today(), "n": DAILY_LIMIT[name]}
        _save_budget(allb)


# ---------------------------------------------------------------- автоотключение источника (403 «проверка IP» и т.п.)
DISABLE_S = 24 * 3600


def disabled_until(name: str) -> float:
    with _budget_lock:
        return float((_load_budget().get(name) or {}).get("disabled_until") or 0)


def _disable(name: str, seconds: float = DISABLE_S, reason: str = "") -> float:
    until = _now() + seconds
    with _budget_lock:
        allb = _load_budget()
        d = dict(allb.get(name) or {})
        d["disabled_until"], d["disabled_reason"] = until, reason
        allb[name] = d
        _save_budget(allb)
    return until


def _disabled_result(name: str):
    """Источник отключён: не опрашиваем, отдаём пометку cooldown (в статистике это не ошибка)."""
    until = disabled_until(name)
    if until <= _now():
        return None
    return throttle.cooling(f"{name}: отключён до {datetime.fromtimestamp(until):%Y-%m-%d %H:%M}", until)


# ---------------------------------------------------------------- отдача на запрос (приоритизация при суточном лимите)
YIELD_WINDOW = 7          # сколько последних прогонов помним
DEAD_REPROBE_S = 7 * 86400  # запрос с нулевой отдачей пробуем снова не чаще раза в неделю
UNTRIED_SCORE = 1.0       # новый запрос идёт после проверенных хороших, но до нулевых


def _yield_hist(name: str) -> dict:
    return (_load_budget().get("_yield") or {}).get(name) or {}


def plan_queries(name: str, queries: list[tuple[str, tuple]], cap: int) -> list[tuple[str, tuple]]:
    """queries: [(ключ, данные)]. Лучшие по средней отдаче первыми. «Мёртвые» (YIELD_WINDOW прогонов подряд
    без новых вакансий) уходят в конец; если их больше половины остатка (cap), то не тратим на них запас совсем,
    кроме одного пробного раз в неделю."""
    with _budget_lock:
        hist = _yield_hist(name)
    now = _now()

    def info(key):
        h = hist.get(key) or {}
        vals = (h.get("h") or [])[-YIELD_WINDOW:]
        dead = len(vals) >= YIELD_WINDOW and sum(vals) == 0
        score = (sum(vals) / len(vals)) if vals else UNTRIED_SCORE
        return score, dead, h.get("t", 0)

    meta = {k: info(k) for k, _ in queries}
    live = [q for q in queries if not meta[q[0]][1]]
    dead = [q for q in queries if meta[q[0]][1]]
    live.sort(key=lambda q: -meta[q[0]][0])  # sort стабильный: равные остаются в исходном порядке
    if len(dead) * 2 > cap:
        dead = [q for q in dead if now - meta[q[0]][2] >= DEAD_REPROBE_S]
    return live + dead


def record_yield(name: str, key: str, new: int) -> None:
    """Запомнить, сколько новых вакансий дал запрос (последние YIELD_WINDOW значений)."""
    with _budget_lock:
        allb = _load_budget()
        y = allb.setdefault("_yield", {}).setdefault(name, {})
        h = y.setdefault(key, {"h": []})
        h["h"] = (h.get("h") or [])[-(YIELD_WINDOW - 1):] + [int(new)]
        h["t"] = _now()
        _save_budget(allb)


def _count_new(urls: list[str]) -> int:
    """Сколько из urls ещё нет в базе (read-only SELECT). Ошибка базы: считаем все новыми."""
    if not urls:
        return 0
    try:
        from jobradar import db
        return len(set(urls) - set(db.known_urls(urls)))
    except Exception:
        return len(urls)


def _stop_reason(name: str, e: HttpError) -> str:
    if e.status == 429:
        _exhaust(name)
    elif e.status == 403 and name == "careerjet":
        # Careerjet отвечает 403, когда не проходит проверка IP/партнёра. Обходить нельзя: молча выключаем на сутки.
        _disable(name, DISABLE_S, "403")
        return "HTTP 403: Careerjet не принял IP/ключ, источник отключён на 24 ч"
    return f"HTTP {e.status}: источник остановлен"


def _fail_result(out: list, why: str, new: int | None = None):
    r = FetchResult(out)
    r.error = why
    r.new_count = new
    return r


def _ok_result(out: list, new: int):
    r = FetchResult(out)
    r.new_count = new
    return r


def _yield_step(name: str, key: str, out: list, start: int) -> int:
    """Итог запроса: новые (не из базы) вакансии, добавленные им в out с позиции start. Пишет отдачу в бюджет."""
    new = _count_new([j["url"] for j in out[start:]])
    record_yield(name, key, new)
    return new

# Adzuna: коды стран из списка поддерживаемых (https://developer.adzuna.com): Европа + US/CA; "worldwide" у них нет
ADZUNA_COUNTRIES = ["gb", "de", "nl", "pl", "fr", "es", "it", "at", "ch", "be", "us", "ca"]
# Jooble: location обязателен; "Remote" и страны
JOOBLE_LOCATIONS = ["Remote", "Europe", "Germany", "Netherlands", "Poland", "United Kingdom", "United States", "Canada"]
# Careerjet: locale_code вида язык_СТРАНА
CAREERJET_LOCALES = ["en_GB", "en_IE", "de_DE", "nl_NL", "pl_PL", "en_US", "en_CA"]
CAREERJET_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"


def _sleep(sec: float) -> None:
    time.sleep(sec)


def _remote(*texts: str) -> bool | None:
    t = " ".join(x or "" for x in texts).lower()
    return True if ("remote" in t or "удал" in t or "work from home" in t) else None


# ---------------------------------------------------------------- Adzuna
def adzuna(want) -> list[dict]:
    app_id, app_key = os.environ.get("ADZUNA_APP_ID"), os.environ.get("ADZUNA_APP_KEY")
    if not app_id or not app_key:
        return []
    if os.environ.get("ADZUNA_PAID") != "1":
        return []  # пробный аккаунт: всего 25 вызовов, автопоиск сжёг бы их за пару прогонов. После оплаты плана: ADZUNA_PAID=1
    out, seen, n, newn = [], set(), 0, 0
    cap = min(ADZUNA_MAX_REQUESTS, budget_left("adzuna"))
    # запрос «remote <ключевое слово>» + обычное слово, по странам; страницы 1 (пагинация: номер в пути)
    for _key, (kw, country) in plan_queries("adzuna", [(f"{k}|{c}", (k, c)) for k in KEYWORDS for c in ADZUNA_COUNTRIES], cap):
        if n >= cap:
            return _ok_result(out, newn)
        if n:
            _sleep(ADZUNA_PAUSE)
        n += 1
        _spend("adzuna")
        start = len(out)
        params = {"app_id": app_id, "app_key": app_key, "results_per_page": 50,
                  "what": f"{kw} remote", "max_days_old": 30, "sort_by": "date",
                  "content-type": "application/json"}
        url = f"https://api.adzuna.com/v1/api/jobs/{country}/search/1?" + urllib.parse.urlencode(params)
        try:
            data = get_json(url, retries=0)
        except HttpError as e:
            if e.status in FATAL:
                return _fail_result(out, _stop_reason("adzuna", e), newn)
            continue
        except Exception:
            continue
        for j in data.get("results") or []:
            try:
                title = j.get("title") or ""
                link = (j.get("redirect_url") or "").strip()
                if not link or link in seen or not want(title):
                    continue
                seen.add(link)
                lo, hi = j.get("salary_min"), j.get("salary_max")
                predicted = str(j.get("salary_is_predicted")) in ("1", "True", "true")
                cur = {"gb": "GBP", "us": "USD", "ca": "CAD", "ch": "CHF", "pl": "PLN"}.get(country, "EUR")
                loc = (j.get("location") or {}).get("display_name") or ""
                desc = html_to_text(j.get("description"))
                out.append(job(url=link, company=(j.get("company") or {}).get("display_name"), title=title,
                               source="adzuna", location=loc, description=desc,
                               posted_at=parse_date(j.get("created")),
                               salary=None if predicted else salary_str(lo, hi, cur, "annual"),
                               salary_min_usd=None if predicted else monthly_usd(lo, cur, "annual"),
                               seniority_hint=j.get("contract_time"), remote=_remote(title, desc, loc)))
            except Exception:
                continue
        newn += _yield_step("adzuna", _key, out, start)
    return _ok_result(out, newn)


# ---------------------------------------------------------------- Jooble
def _jooble_link(link: str) -> str:
    """https://jooble.org/desc/<id>?ckey=...&rgn=...&pos=... -> https://jooble.org/desc/<id>: query меняется от запроса
    к запросу, и одна вакансия попадала в базу несколько раз. Ссылки на чужие сайты не трогаем."""
    link = link.strip()
    sp = urllib.parse.urlsplit(link)
    if sp.netloc.lower().endswith("jooble.org"):
        return urllib.parse.urlunsplit(("https", sp.netloc.lower(), sp.path, "", ""))
    return link


def jooble(want) -> list[dict]:
    key = os.environ.get("JOOBLE_KEY")
    if not key:
        return []
    out, seen, n, newn = [], set(), 0, 0
    url = f"https://jooble.org/api/{key}"
    cap = min(JOOBLE_MAX_REQUESTS, budget_left("jooble"))
    if cap <= 0:
        log.info("jooble: суточный лимит %s исчерпан", DAILY_LIMIT["jooble"])
        return FetchResult()
    # лучшие по исторической отдаче запросы первыми: суточный лимит тратится на то, что реально даёт новое
    for _key, (kw, loc) in plan_queries("jooble", [(f"{k}|{l}", (k, l)) for k in KEYWORDS for l in JOOBLE_LOCATIONS], cap):
        if n >= cap:
            return _ok_result(out, newn)
        if n:
            _sleep(JOOBLE_PAUSE)
        n += 1
        _spend("jooble")
        start = len(out)
        try:
            data = post_json(url, {"keywords": f"{kw} remote" if loc != "Remote" else kw,
                                   "location": loc, "page": 1}, retries=0)
        except HttpError as e:
            if e.status in FATAL:
                return _fail_result(out, _stop_reason("jooble", e), newn)
            continue
        except Exception:
            continue
        for j in data.get("jobs") or []:
            try:
                title = j.get("title") or ""
                link = _jooble_link(j.get("link") or "")
                if not link or link in seen or not want(title):
                    continue
                seen.add(link)
                jl = j.get("location") or ""
                desc = html_to_text(j.get("snippet"))
                sal = (j.get("salary") or "").strip() or None  # строка в свободной форме
                out.append(job(url=link, company=j.get("company"), title=title, source="jooble",
                               location=jl, description=desc, posted_at=parse_date(j.get("updated")),
                               salary=sal, seniority_hint=j.get("type") or None,
                               remote=_remote(title, desc, jl, loc)))
            except Exception:
                continue
        newn += _yield_step("jooble", _key, out, start)
    return _ok_result(out, newn)


# ---------------------------------------------------------------- Careerjet
_CJ_PERIOD = {"Y": "annual", "M": "month", "W": "week", "D": "day", "H": "hour"}


def careerjet(want) -> list[dict]:
    key = os.environ.get("CAREERJET_KEY")
    if not key:
        return []
    off = _disabled_result("careerjet")  # 403 «проверка IP» был недавно: сутки не стучимся
    if off is not None:
        return off
    # v4: Basic auth, логин = ключ, пароль пустой; user_ip и user_agent обязательны (конечный пользователь)
    auth = {"Authorization": "Basic " + base64.b64encode(f"{key}:".encode()).decode()}
    ref = os.environ.get("CAREERJET_REFERER")  # сайт, указанный при регистрации партнёра (как -e в их примере curl)
    if ref:
        auth["Referer"] = ref
    user_ip = (os.environ.get("CAREERJET_USER_IP") or "").strip()
    if not user_ip or user_ip.startswith("127.") or user_ip in ("::1", "0.0.0.0"):
        # v4 требует настоящий IP конечного пользователя; подставлять 127.0.0.1 значит нарушать условия API
        log.warning("careerjet отключён: задайте CAREERJET_USER_IP (публичный IP пользователя) в .env")
        return FetchResult()
    out, seen, n, newn = [], set(), 0, 0
    cap = min(CAREERJET_MAX_REQUESTS, budget_left("careerjet"))
    if cap <= 0:
        log.info("careerjet: суточный лимит %s исчерпан", DAILY_LIMIT["careerjet"])
        return FetchResult()
    for _key, (kw, loc) in plan_queries("careerjet", [(f"{k}|{l}", (k, l)) for k in KEYWORDS for l in CAREERJET_LOCALES], cap):
        if n >= cap:
            return _ok_result(out, newn)
        if n:
            _sleep(CAREERJET_PAUSE)
        n += 1
        _spend("careerjet")
        start = len(out)
        params = {"locale_code": loc, "keywords": f"{kw} remote", "sort": "date", "page": 1, "page_size": 50,
                  "fragment_size": 400, "user_ip": user_ip, "user_agent": CAREERJET_UA}
        url = "https://search.api.careerjet.net/v4/query?" + urllib.parse.urlencode(params)
        try:
            data = get_json(url, headers=auth, retries=0)
        except HttpError as e:
            if e.status in FATAL:
                return _fail_result(out, _stop_reason("careerjet", e), newn)
            continue
        except Exception:
            continue
        if data.get("type") != "JOBS":  # LOCATIONS и пр.: поиска не было
            continue
        for j in data.get("jobs") or []:
            try:
                title = j.get("title") or ""
                link = (j.get("url") or "").strip()
                if not link or link in seen or not want(title):
                    continue
                seen.add(link)
                jl = j.get("locations") or ""
                desc = html_to_text(j.get("description"))
                per = _CJ_PERIOD.get(j.get("salary_type") or "", "annual")
                cur = j.get("salary_currency_code") or None
                lo, hi = j.get("salary_min") or None, j.get("salary_max") or None
                out.append(job(url=link, company=j.get("company"), title=title, source="careerjet",
                               location=jl, description=desc, posted_at=parse_date(j.get("date")),
                               salary=salary_str(lo, hi, cur, per),
                               salary_min_usd=monthly_usd(lo, cur, per),
                               remote=_remote(title, desc, jl)))
            except Exception:
                continue
        newn += _yield_step("careerjet", _key, out, start)
    return _ok_result(out, newn)
