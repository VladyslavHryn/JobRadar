"""Вакансии Djinni: открытые RSS-ленты (работают без входа) и официальный MCP, когда человек подключил Djinni в «Профиле».

Лента отдаёт до 100 свежих вакансий на набор фильтров вместе с описанием. Компании и стран в ней нет:
для новых вакансий, прошедших правила, берём их из разметки JobPosting на открытой странице вакансии."""
from __future__ import annotations

import html
import json
import logging
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET

from jobradar import mcp
from jobradar.config import load_settings
from jobradar.db import known_urls
from jobradar.sources import rotation, throttle
from jobradar.sources.common import job
from jobradar.util import HttpError, cancelled, html_to_text, http_get, parse_date, polite

log = logging.getLogger("jobradar")
PAGES, DETAILS = 10, 40  # до 200 вакансий на запрос и не больше 40 полных описаний за прогон
RSS = "https://djinni.co/jobs/rss/?"
KEYWORDS = ("Support", "QA", "QA Automation", "JavaScript", "Node.js", "Fullstack", "Python", "PHP", ".NET", "Java", "DevOps",
            "Sysadmin", "SEO", "Data Analyst", "Unity", "Marketing", "Lead Generation", "Design", "HR", "Project Manager", "Business Analyst", "ML AI", "No Code",
            "Technical Writing", "Content Manager", "Content Writing", "Other")  # имена как в самой ленте: на чужое имя Djinni отдаёт общий список
RSS_SECONDS = 75
GAP = 1.0           # не чаще запроса в секунду


def _level() -> str:
    return (load_settings().get("filters") or {}).get("level") or "open"


def _remote_only() -> bool:
    f = load_settings().get("filters") or {}
    return not (f.get("cities") or f.get("office"))


def _place(remote: bool, countries: list[str]) -> str:
    if not remote:
        return f"Office, {', '.join(countries) or 'Ukraine'}"
    ours = not countries or any(c in ("UA", "UKR", "Ukraine") for c in countries)
    return "Remote: Ukraine+" if ours else f"Remote: {', '.join(countries)}"


def _get(url: str) -> bytes:
    with polite("djinni.co", concurrency=1, gap=GAP):
        return http_get(url, retries=0)


def rss_queries() -> tuple[list[str], list[str]]:
    """(ленты на каждый прогон, ленты разделов). При «до двух лет» добавляется 2y. Раздел: весь опыт одним запросом."""
    exp = {"junior": ("no_exp",), "two": ("no_exp", "1y", "2y")}.get(_level(), ("no_exp", "1y"))
    where = {"employment": "remote"} if _remote_only() else {}
    return ([urllib.parse.urlencode({"exp_level": e, **where}) for e in exp],
            [urllib.parse.urlencode({"primary_keyword": k, "exp_level": exp, **where}, doseq=True) for k in KEYWORDS])


def _page_facts(url: str) -> dict:
    """Компания и страны со страницы вакансии. Не открылась: пусто. 403/429 пробрасываем: сайт просит остановиться."""
    try:
        text = _get(url).decode("utf-8", "replace")
    except HttpError as e:
        if e.status in (403, 429):
            raise
        return {}
    except Exception:
        return {}
    for block in re.findall(r"<script[^>]*ld\+json[^>]*>(.*?)</script>", text, re.S):
        try:
            d = json.loads(block, strict=False)
        except ValueError:
            continue
        if not isinstance(d, dict) or d.get("@type") != "JobPosting":
            continue
        req = d.get("applicantLocationRequirements") or []
        places = []
        for r in req if isinstance(req, list) else [req]:
            a = (r.get("address") if isinstance(r, dict) else None) or {}
            places += [p for p in (a.get("addressCountry"), a.get("addressRegion")) if isinstance(p, str) and p]
        org = d.get("hiringOrganization")
        return {"company": html.unescape(str(org.get("name") or "")).strip() if isinstance(org, dict) else "", "places": places}
    return {}


def rss_jobs(want) -> list[dict]:
    """Новые вакансии из открытых лент. 403/429: останавливаемся и отдаём собранное с пометкой об ошибке."""
    from jobradar import filter as filters
    t0, remote = time.time(), _remote_only()
    main, extra = rss_queries()
    found: dict[str, dict] = {}
    done, error, stopped = 0, None, False
    for i, q in enumerate(main + rotation.upcoming("djinni", extra, len(extra))):
        if cancelled() or time.time() - t0 > RSS_SECONDS:
            break
        items = []
        try:
            items = list(ET.fromstring(_get(RSS + q)).iter("item"))
        except Exception as e:
            error = str(e)[:200]
            if isinstance(e, HttpError) and e.status in (403, 429):
                stopped = True
                break
        done += i >= len(main)
        name = urllib.parse.parse_qs(q).get("primary_keyword", [""])[0]
        if name and sum((it.findtext("category") or "").strip() == name for it in items) * 2 < len(items):
            error = f"раздела Djinni «{name}» больше нет: лента отдала общий список"
            continue
        for it in items:
            url = (it.findtext("link") or "").split("?")[0].strip()
            title = html.unescape(it.findtext("title") or "").strip()
            if url and url not in found and want(title):
                found[url] = job(url=url, company="?", title=title, source="djinni", location=_place(remote, []), ats="djinni",
                                 description=html_to_text(it.findtext("description"))[:15000],
                                 posted_at=parse_date(it.findtext("pubDate")), remote=remote)
    rotation.advance("djinni", extra, done)
    if error and not found:
        raise RuntimeError(f"лента Djinni не ответила: {error}")
    known, s, asked = known_urls(found), load_settings(), 0
    out = throttle.FetchResult()
    for url, j in sorted(found.items(), key=lambda x: x[1]["posted_at"] or "", reverse=True):  # свежим страницы открываем первыми
        if url in known:
            continue
        if filters.check(dict(j), s.get("max_age_days", 30), s.get("relaxed_location", True))[0]:  # отсеянным страница не нужна
            if stopped or cancelled() or asked >= DETAILS:
                continue  # без компании не узнать повтор: вакансия дойдёт в следующий прогон
            asked += 1
            try:
                facts = _page_facts(url)
            except HttpError as e:
                error, stopped = str(e)[:200], True
                continue
            j["company"] = facts.get("company") or "?"
            j["location"] = _place(remote, facts.get("places") or [])
        out.append(j)
    out.error = error
    return out


def _items(params: dict):
    cursor = None
    for _ in range(PAGES):
        r = mcp.djinni("search_jobs", {**params, "limit": 20, **({"cursor": cursor} if cursor else {})})
        yield from r.get("items") or []
        cursor = r.get("next_cursor")
        if not cursor:
            return


def mcp_jobs(want) -> list[dict]:
    if not mcp.connected("djinni"):
        return []
    base = {"experience_years": 2 if _level() == "two" else 1, **({"remote": True} if _remote_only() else {})}
    found: dict[str, dict] = {}
    for params in ({**base, "keywords": "junior | trainee | intern"}, base):
        for x in _items(params):
            if x.get("can_apply") is not False and not x.get("has_applied") and want(x.get("position") or ""):
                found.setdefault(x["url"], x)
    known = known_urls(found)
    out = []
    for url, x in [(u, x) for u, x in found.items() if u not in known][:DETAILS]:
        try:
            j = mcp.djinni("get_job", {"job_id": x["job_id"]})
        except RuntimeError as e:
            log.info("djinni %s: %s", x["job_id"], e)
            continue
        where = j.get("location") or {}
        countries = where.get("countries") or []
        remote = x.get("is_remote")
        place = _place(bool(remote), [] if where.get("accept_region") == "worldwide" else countries)
        out.append(job(url=url, company=x.get("company") or "?", title=x.get("position") or "", source="djinni", location=place,
                       description=(j.get("description") or "")[:15000], posted_at=parse_date(x.get("published_at")), ats="djinni",
                       salary=(f"${x['salary'].get('min')}–{x['salary'].get('max')}" if x.get("salary") else None), remote=bool(remote)))
    return out


def djinni_jobs(want) -> list[dict]:
    """Сначала MCP (там видны компания и зарплата), потом ленты: они достают то, до чего поиск MCP не доходит."""
    out, errors, have = throttle.FetchResult(), [], set()
    for part in (mcp_jobs, rss_jobs):
        try:
            got = part(want)
        except Exception as e:  # одна половина упала: вторая всё равно работает
            errors.append(e)
            continue
        fresh = [j for j in got if j["url"] not in have]
        have.update(j["url"] for j in fresh)
        out += fresh
        throttle.emit_partial(fresh)  # общий лимит времени не съест собранное
        out.error = getattr(got, "error", None) or out.error
    if errors and (len(errors) == 2 or not mcp.connected("djinni")):
        raise errors[-1]
    if errors:
        out.error = str(errors[0])[:200]
    return out
