"""Вакансии Djinni через их официальный MCP. Работает, когда человек подключил Djinni в «Профиле»; без этого молчит."""
from __future__ import annotations

import logging

from jobradar import mcp
from jobradar.config import load_settings
from jobradar.db import known_urls
from jobradar.sources.common import job
from jobradar.util import parse_date

log = logging.getLogger("jobradar")
PAGES, DETAILS = 10, 40  # до 200 вакансий на запрос и не больше 40 полных описаний за прогон


def _items(params: dict):
    cursor = None
    for _ in range(PAGES):
        r = mcp.djinni("search_jobs", {**params, "limit": 20, **({"cursor": cursor} if cursor else {})})
        yield from r.get("items") or []
        cursor = r.get("next_cursor")
        if not cursor:
            return


def djinni_jobs(want) -> list[dict]:
    if not mcp.connected("djinni"):
        return []
    f = load_settings().get("filters") or {}
    base = {"experience_years": 2 if f.get("level") == "two" else 1}
    base.update({} if (f.get("cities") or f.get("office")) else {"remote": True})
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
        anywhere = where.get("accept_region") == "worldwide" or not countries or "UKR" in countries
        place = ("Remote: Ukraine+" if anywhere else f"Remote: {', '.join(countries)}") if remote else f"Office, {', '.join(countries) or 'Ukraine'}"
        out.append(job(url=url, company=x.get("company") or "?", title=x.get("position") or "", source="djinni", location=place,
                       description=(j.get("description") or "")[:15000], posted_at=parse_date(x.get("published_at")), ats="djinni",
                       salary=(f"${x['salary'].get('min')}–{x['salary'].get('max')}" if x.get("salary") else None), remote=bool(remote)))
    return out
