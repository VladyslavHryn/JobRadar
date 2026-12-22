"""Дополнительные ATS с публичным JSON: Pinpoint, Gem, JobScore. Подача вручную (link_only)."""
from __future__ import annotations

import html as _html
import json
import re

from jobradar.util import get_json, html_to_text, http_get, parse_date, post_json
from jobradar.sources.common import job, needs_text


def pinpoint(slug: str, want) -> list[dict]:
    d = get_json(f"https://{slug}.pinpointhq.com/postings.json")
    out = []
    for j in d.get("data", []):
        title = j.get("title", "")
        if not want(title):
            continue
        loc = j.get("location") or {}
        loc_s = loc.get("name") or ", ".join(x for x in (loc.get("city"), loc.get("province"), loc.get("country")) if x) if isinstance(loc, dict) else str(loc or "")
        wp = (j.get("workplace_type") or "").replace("_", " ")
        if wp:
            loc_s = f"{loc_s} ({wp})" if loc_s else wp
        desc = "\n".join(html_to_text(j.get(k)) for k in ("description", "key_responsibilities", "skills_knowledge_expertise") if j.get(k))
        url = j.get("url") or f"https://{slug}.pinpointhq.com{j.get('path', '')}"
        out.append(job(url=url, company=(j.get("job") or {}).get("company_name") or slug, title=title, source="pinpoint",
                       location=loc_s, description=desc, ats="pinpoint", ats_slug=slug, ats_job_id=str(j.get("id")),
                       remote=True if "remote" in wp.lower() else None))
    return out


def gem(slug: str, want) -> list[dict]:
    d = get_json(f"https://api.gem.com/job_board/v0/{slug}/job_posts/")
    out = []
    for j in d if isinstance(d, list) else []:
        title = j.get("title", "")
        if not want(title):
            continue
        loc = (j.get("location") or {}).get("name", "")
        lt = j.get("location_type") or ""
        if lt:
            loc = f"{loc} ({lt})" if loc else lt
        out.append(job(url=j.get("absolute_url") or f"https://jobs.gem.com/{slug}/{j.get('id')}", company=slug, title=title,
                       source="gem", location=loc, description=j.get("content_plain") or html_to_text(j.get("content")),
                       ats="gem", ats_slug=slug, ats_job_id=str(j.get("id")),
                       posted_at=parse_date(j.get("first_published_at") or j.get("updated_at")),
                       remote=True if "remote" in lt.lower() else None))
    return out


def jobscore(slug: str, want) -> list[dict]:
    d = get_json(f"https://careers.jobscore.com/careers/{slug}/feed.json")
    out = []
    for j in d.get("jobs", []):
        title = j.get("title", "")
        if not want(title):
            continue
        loc = ", ".join(x for x in (j.get("city"), j.get("state"), j.get("country")) if x)
        if j.get("remote"):
            loc = f"{loc} (Remote)" if loc else "Remote"
        out.append(job(url=j.get("detail_url") or j.get("apply_url"), company=slug, title=title, source="jobscore",
                       location=loc, description=html_to_text(j.get("description")), apply_url=j.get("apply_url"),
                       ats="jobscore", ats_slug=slug, ats_job_id=str(j.get("id")),
                       posted_at=parse_date(j.get("opened_date")), remote=True if j.get("remote") else None))
    return out


_UA = {"User-Agent": "Mozilla/5.0"}
_JOIN_QUERY = ("query PublicJobsList($input: PublicJobsQueryInput!) { publicJobs(input: $input) { items { id title createdAt "
               "descriptionHtml workplaceType remoteType remoteRegion { name } city { cityName countryName } country { name } } "
               "pageInfo { pageCount } } }")


def _join_company_id(slug: str) -> int | None:
    page = http_get(f"https://join.com/companies/{slug}", headers=dict(_UA)).decode("utf-8", "replace")
    m = re.search(r'<script[^>]+id="(?:island-page-data|__NEXT_DATA__)"[^>]*>([\s\S]*?)</script>', page)
    if not m:
        return None
    d = json.loads(m.group(1))
    p = d.get("props", {}).get("pageProps", d)
    return ((p.get("pageData") or p.get("initialState") or {}).get("company") or {}).get("id")


def join(slug: str, want) -> list[dict]:
    cid = _join_company_id(slug)
    if not cid:
        raise ValueError(f"join: нет id компании ({slug})")
    out = []
    for page in (1, 2, 3):
        d = post_json("https://join.com/candidate-api/graphql",
                      {"query": _JOIN_QUERY, "variables": {"input": {"companyId": cid, "paginationPage": {"page": page, "pageSize": 100},
                                                                     "filters": {}}}}, headers=dict(_UA))
        data = (d.get("data") or {}).get("publicJobs")
        if data is None:
            raise ValueError(f"join: {str(d.get('errors'))[:120]}")
        for j in data.get("items") or []:
            title = j.get("title") or ""
            if not want(title):
                continue
            city = j.get("city") or {}
            loc = ", ".join(x for x in (city.get("cityName"), (j.get("country") or {}).get("name") or city.get("countryName")) if x)
            remote = str(j.get("workplaceType") or "").upper() == "REMOTE"
            if remote:
                region = (j.get("remoteRegion") or {}).get("name")
                loc = f"Remote: {region or loc or 'не указано'}"
            out.append(job(url=f"https://join.com/companies/{slug}/{j.get('id')}", company=slug, title=title, source="join", location=loc,
                           description=html_to_text(j.get("descriptionHtml")), ats="join", ats_slug=slug, ats_job_id=str(j.get("id")),
                           posted_at=parse_date(j.get("createdAt")), remote=True if remote else None))
        if page >= ((data.get("pageInfo") or {}).get("pageCount") or 1):
            break
    return out


_JAZZ_ITEM = re.compile(r'<li class="list-group-item">([\s\S]*?)</ul>\s*</li>')


def jazzhr(slug: str, want) -> list[dict]:
    page = http_get(f"https://{slug}.applytojob.com/apply", headers=dict(_UA)).decode("utf-8", "replace")
    page = re.sub(r"(?is)<(style|script)\b.*?</\1>", "", page)
    out = []
    for block in _JAZZ_ITEM.findall(page):
        link = re.search(r'<a href="(https?://[^"]+/apply/[^"]+)"[^>]*>([\s\S]*?)</a>', block)
        if not link:
            continue
        url, title = _html.unescape(link.group(1)), html_to_text(link.group(2))
        if not want(title):
            continue
        place = re.search(r"fa-map-marker[^<]*</i>\s*([^<]+)", block)
        try:  # описание только для подходящих по названию и месту
            if place and not needs_text(_html.unescape(place.group(1))):
                raise LookupError
            detail = http_get(url, headers=dict(_UA)).decode("utf-8", "replace")
            body = re.search(r'id="job-description"[^>]*>([\s\S]*?)</div>\s*</div>', detail)
            desc = html_to_text(body.group(1)) if body else ""
        except Exception:
            desc = ""
        out.append(job(url=url.replace("http://", "https://"), company=slug, title=title, source="jazzhr",
                       location=_html.unescape(place.group(1)).strip() if place else "", description=desc,
                       ats="jazzhr", ats_slug=slug, ats_job_id=url.split("/apply/")[1].split("/")[0]))
    return out


EXTRA_FETCHERS = {"pinpoint": pinpoint, "gem": gem, "jobscore": jobscore, "join": join, "jazzhr": jazzhr}
EXTRA_PROBES = {
    "pinpoint": lambda s: len(get_json(f"https://{s}.pinpointhq.com/postings.json").get("data", [])),
    "gem": lambda s: len(get_json(f"https://api.gem.com/job_board/v0/{s}/job_posts/")),
    "jobscore": lambda s: len(get_json(f"https://careers.jobscore.com/careers/{s}/feed.json").get("jobs", [])),
}
