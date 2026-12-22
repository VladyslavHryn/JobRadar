"""Ручное добавление по ссылке: ATS по API, иначе JSON-LD JobPosting / og-теги."""
from __future__ import annotations

import json
import re
import urllib.parse

from jobradar.util import get_json, html_to_text, http_get, parse_date
from jobradar.sources import ats as A
from jobradar.sources.common import detect_ats, job


def _ld_jobposting(page: str) -> dict | None:
    for m in re.finditer(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            data = json.loads(m.group(1).strip())
        except json.JSONDecodeError:
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for it in items:
            if isinstance(it, dict) and it.get("@type") in ("JobPosting", ["JobPosting"]):
                return it
    return None


def _meta(page: str, prop: str) -> str:
    m = re.search(rf'<meta[^>]+(?:property|name)="{re.escape(prop)}"[^>]+content="([^"]*)"', page, re.I)
    return html_to_text(m.group(1)) if m else ""


def stub(url: str) -> dict:
    """Страница закрыта для программ: название и компания из самой ссылки, чтобы вакансия не потерялась."""
    u = urllib.parse.urlparse(url)
    path = [p for p in u.path.split("/") if p]
    words = lambda s: " ".join(s.replace("_", "-").split("-")).title()
    company = words(path[path.index("companies") + 1]) if "companies" in path[:-1] else u.netloc
    return job(url=url, company=company, title=words(path[-1]) if path else u.netloc, source="manual", location="", description="", ats=None)


def from_url(url: str) -> dict:
    url = url.strip()
    ats = detect_ats(url)
    u = urllib.parse.urlparse(url)
    path = [p for p in u.path.split("/") if p]
    try:
        if ats == "greenhouse" and "jobs" in path:
            slug = path[path.index("jobs") - 1] if path.index("jobs") > 0 else urllib.parse.parse_qs(u.query).get("for", [""])[0]
            jid = path[path.index("jobs") + 1]
            res = [j for j in A.greenhouse(slug, lambda t: True) if j["ats_job_id"] == jid]
            if res:
                res[0]["url"] = url
                return res[0]
        if ats == "lever" and len(path) >= 2:
            fn = A.lever_eu if ".eu." in u.netloc else A.lever
            res = [j for j in fn(path[0], lambda t: True) if j["ats_job_id"] == path[1]]
            if res:
                return res[0]
        if ats == "ashby" and len(path) >= 2:
            res = [j for j in A.ashby(path[0], lambda t: True) if j["ats_job_id"] == path[1]]
            if res:
                return res[0]
        if ats == "workable" and "j" in path:
            slug = path[0]
            code = path[path.index("j") + 1]
            res = [j for j in A.workable(slug, lambda t: True) if j["ats_job_id"] == code]
            if res:
                return res[0]
    except Exception:
        pass
    page = http_get(url, public_only=True).decode("utf-8", "replace")
    ld = _ld_jobposting(page)
    if ld:
        org = ld.get("hiringOrganization") or {}
        loc = ld.get("jobLocation") or {}
        if isinstance(loc, list):
            loc = loc[0] if loc else {}
        addr = (loc.get("address") or {}) if isinstance(loc, dict) else {}
        loc_s = ", ".join(filter(None, [addr.get("addressLocality"), addr.get("addressCountry") if isinstance(addr.get("addressCountry"), str) else (addr.get("addressCountry") or {}).get("name")]))
        if ld.get("jobLocationType") == "TELECOMMUTE":
            loc_s = f"{loc_s} (Remote)" if loc_s else "Remote"
        return job(url=url, company=org.get("name") if isinstance(org, dict) else str(org), title=ld.get("title", ""),
                   source="manual", location=loc_s, description=html_to_text(ld.get("description")),
                   posted_at=parse_date(ld.get("datePosted")), ats=ats)
    title = _meta(page, "og:title") or html_to_text((re.search(r"<title>(.*?)</title>", page, re.S | re.I) or [None, ""])[1])
    company = _meta(page, "og:site_name") or u.netloc
    return job(url=url, company=company, title=title, source="manual", location="",
               description=_meta(page, "og:description") or html_to_text(page)[:8000], ats=ats)
