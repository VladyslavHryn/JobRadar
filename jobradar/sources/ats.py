"""Публичные JSON/XML доски ATS. Каждая функция: slug -> список вакансий.

want(title) отсекает заведомо лишнее до запроса деталей, чтобы не качать тысячи описаний.
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from typing import Callable

from jobradar.db import known_urls
from jobradar.util import HttpError, get_json, get_json_cond, html_to_text, http_get, parse_date, post_json
from jobradar.sources import throttle
from jobradar.sources.common import job, monthly_usd, needs_text, norm_period, salary_str
from jobradar.sources.workday import probe as _wd_probe, workday

Want = Callable[[str], bool]

GH_DETAIL_MAX = 12  # новых вакансий больше этого: проще один запрос content=true, чем N запросов деталей


def _cond_list(name: str, url: str, **kw):
    """Список вакансий с If-None-Match. -> (data | None, etag, etag_to_resend). data None = 304."""
    et = throttle.etag_for(name)
    data, new, status, _n = get_json_cond(url, et, **kw)
    return data, new, et


def _result(out: list[dict], etag: str | None):
    r = throttle.FetchResult(out)
    r.etag = etag
    return r


def greenhouse(slug: str, want: Want) -> list[dict]:
    """Лёгкий список (без описаний, ETag/304), затем детали только для новых вакансий, прошедших want.
    Известные в базе URL описаний не качают: pipeline их всё равно отбросит как дубли."""
    base = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"
    data, etag, sent = _cond_list(f"greenhouse:{slug}", base)
    if data is None:
        return throttle.not_modified(sent)
    cands = [j for j in data.get("jobs", []) if want(j.get("title", "")) and j.get("absolute_url")]
    known = known_urls(j["absolute_url"] for j in cands)
    fresh = [j for j in cands if j["absolute_url"] not in known and needs_text((j.get("location") or {}).get("name", ""))]
    full: dict = {}
    if len(fresh) > GH_DETAIL_MAX:
        try:
            full = {j["id"]: j for j in get_json(base + "?content=true").get("jobs", [])}
        except Exception:
            full = {}
    else:
        for j in fresh:
            try:
                full[j["id"]] = get_json(f"{base}/{j['id']}")
            except HttpError:
                continue  # вакансию сохраним без описания, она всё равно новая
    out = []
    company = slug
    for j in cands:
        d = full.get(j["id"]) or {}
        company = j.get("company_name") or d.get("company_name") or company
        desc = html_to_text(d.get("content", ""))
        sal = smin = None
        for m in (d.get("metadata") or j.get("metadata") or []):
            v = m.get("value")
            if isinstance(v, dict) and v.get("min_value") and re.search(r"salary|compensation|pay", m.get("name", ""), re.I):
                sal = salary_str(float(v["min_value"]), float(v.get("max_value") or 0), v.get("unit"), "annual")
                smin = monthly_usd(float(v["min_value"]), v.get("unit"), "annual")
        out.append(job(url=j["absolute_url"], company=company, title=j.get("title", ""), source="greenhouse",
                       location=(j.get("location") or {}).get("name", ""), description=desc, ats="greenhouse",
                       ats_slug=slug, ats_job_id=str(j["id"]),
                       posted_at=parse_date(j.get("first_published") or d.get("first_published") or j.get("updated_at")),
                       salary=sal, salary_min_usd=smin))
    return _result(out, etag)


def _lever(slug: str, want: Want, host: str) -> list[dict]:
    data, etag, sent = _cond_list(f"{'lever_eu' if '.eu.' in host else 'lever'}:{slug}",
                                  f"https://{host}/v0/postings/{slug}?mode=json")
    if data is None:
        return throttle.not_modified(sent)
    out = []
    for j in data:
        title = j.get("text", "")
        if not want(title):
            continue
        cats = j.get("categories") or {}
        loc = cats.get("location") or ", ".join(cats.get("allLocations") or [])
        wp = j.get("workplaceType") or ""
        if wp:
            loc = f"{loc} ({wp})" if loc else wp
        parts = [j.get("descriptionPlain") or ""]
        for lst in j.get("lists") or []:
            parts.append(lst.get("text", ""))
            parts.append(html_to_text(lst.get("content", "")))
        parts.append(j.get("additionalPlain") or "")
        sr = j.get("salaryRange") or {}
        sal = salary_str(sr.get("min"), sr.get("max"), sr.get("currency"), sr.get("interval"))
        smin = monthly_usd(sr.get("min"), sr.get("currency"), sr.get("interval") or "annual")
        out.append(job(url=j["hostedUrl"], apply_url=j.get("applyUrl"), company=slug, title=title, source="lever",
                       location=loc, description="\n".join(p for p in parts if p), ats="lever", ats_slug=slug,
                       ats_job_id=j.get("id"), posted_at=parse_date(j.get("createdAt")), salary=sal, salary_min_usd=smin))
    return _result(out, etag)


def lever(slug: str, want: Want) -> list[dict]:
    return _lever(slug, want, "api.lever.co")


def lever_eu(slug: str, want: Want) -> list[dict]:
    return _lever(slug, want, "api.eu.lever.co")


def ashby(slug: str, want: Want) -> list[dict]:
    data, etag, sent = _cond_list(f"ashby:{slug}",
                                  f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true")
    if data is None:
        return throttle.not_modified(sent)
    out = []
    for j in data.get("jobs", []):
        title = j.get("title", "")
        if not want(title) or j.get("isListed") is False:
            continue
        loc = j.get("location") or ""
        sec = [a.get("location", "") for a in j.get("secondaryLocations") or [] if isinstance(a, dict)]
        if sec:
            loc += " / " + ", ".join(sec)
        if j.get("isRemote"):
            loc += " (Remote)"
        comp = j.get("compensation") or {}
        sal = comp.get("compensationTierSummary") or comp.get("scrapeableCompensationSalarySummary")
        out.append(job(url=j.get("jobUrl"), apply_url=j.get("applyUrl"), company=slug, title=title, source="ashby",
                       location=loc, description=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml")),
                       ats="ashby", ats_slug=slug, ats_job_id=j.get("id"), posted_at=parse_date(j.get("publishedAt")),
                       salary=sal, remote=j.get("isRemote")))
    return _result(out, etag)


def workable(slug: str, want: Want) -> list[dict]:
    # v1 widget быстро отдаёт 429; v3 (POST) и v2 (детали) стабильнее. Детали качаем только для неизвестных URL.
    try:
        company = get_json(f"https://apply.workable.com/api/v1/accounts/{slug}", retries=1).get("name") or slug
    except Exception:
        company = slug
    cands, token, pages = [], None, 0
    while pages < 30:
        body = {"query": ""} | ({"token": token} if token else {})
        data = post_json(f"https://apply.workable.com/api/v3/accounts/{slug}/jobs", body)
        for j in data.get("results", []):
            if want(j.get("title", "")) and j.get("state") in (None, "published") and j.get("shortcode"):
                cands.append(j)
        token = data.get("nextPage")
        pages += 1
        if not token or not data.get("results"):
            break
    urls = {j["shortcode"]: f"https://apply.workable.com/{slug}/j/{j['shortcode']}/" for j in cands}
    known = known_urls(urls.values())
    out = []
    for j in cands:
        title = j.get("title", "")
        locs = j.get("locations") or ([j["location"]] if j.get("location") else [])
        loc = "; ".join(", ".join(x for x in (l.get("city"), l.get("country")) if x) for l in locs if not l.get("hidden"))
        if j.get("remote"):
            loc = f"{loc} (Remote)" if loc else "Remote"
        desc = ""
        if urls[j["shortcode"]] not in known and needs_text(loc, j.get("remote")):
            try:
                d = get_json(f"https://apply.workable.com/api/v2/accounts/{slug}/jobs/{j['shortcode']}")
                desc = "\n".join(html_to_text(d.get(k, "")) for k in ("description", "requirements", "benefits"))
            except Exception:
                pass
        out.append(job(url=urls[j["shortcode"]], company=company, title=title,
                       source="workable", location=loc, description=desc, ats="workable", ats_slug=slug,
                       ats_job_id=j["shortcode"], posted_at=parse_date(j.get("published")), remote=j.get("remote")))
    return out


def smartrecruiters(slug: str, want: Want) -> list[dict]:
    cands = []
    offset = 0
    while offset < 1000:
        data = get_json(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&offset={offset}")
        content = data.get("content", [])
        cands += [j for j in content if want(j.get("name", ""))]
        if len(content) < 100:
            break
        offset += 100
    known = known_urls(f"https://jobs.smartrecruiters.com/{slug}/{j['id']}" for j in cands)
    out = []
    for j in cands:
        loc = j.get("location") or {}
        loc_s = ", ".join(x for x in (loc.get("city"), (loc.get("country") or "").upper()) if x)
        if loc.get("remote"):
            loc_s += " (Remote)"
        url = f"https://jobs.smartrecruiters.com/{slug}/{j['id']}"
        desc, apply = "", None
        if url not in known and needs_text(loc_s, loc.get("remote")):
            try:
                d = get_json(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings/{j['id']}")
                sec = (d.get("jobAd") or {}).get("sections") or {}
                desc = "\n".join(html_to_text((sec.get(k) or {}).get("text", "")) for k in
                                 ("companyDescription", "jobDescription", "qualifications", "additionalInformation"))
                apply = d.get("applyUrl")
            except Exception:  # одна битая деталь не должна терять всю компанию
                pass
        out.append(job(url=url, apply_url=apply or url, company=(j.get("company") or {}).get("name") or slug,
                       title=j.get("name", ""), source="smartrecruiters", location=loc_s, description=desc,
                       ats="smartrecruiters", ats_slug=slug, ats_job_id=j.get("id"),
                       posted_at=parse_date(j.get("releasedDate")), remote=loc.get("remote")))
    return out


def recruitee(slug: str, want: Want) -> list[dict]:
    data = get_json(f"https://{slug}.recruitee.com/api/offers/")
    out = []
    for j in data.get("offers", []):
        title = j.get("title", "")
        if not want(title) or j.get("status") not in (None, "published"):
            continue
        loc = j.get("location") or ", ".join(filter(None, [j.get("city"), j.get("country")]))
        if re.fullmatch(r"(?i)remote job", loc or "") and j.get("country"):
            loc = f"{j['country']} (remote)"  # Recruitee прячет страну за словами «Remote job»
        if j.get("remote"):
            loc += " (Remote)"
        elif j.get("hybrid"):
            loc += " (Hybrid)"
        sal = j.get("salary") or {}
        sal_s = salary_str(sal.get("min"), sal.get("max"), sal.get("currency"), sal.get("period")) if isinstance(sal, dict) else None
        out.append(job(url=j.get("careers_url"), apply_url=j.get("careers_apply_url") or j.get("careers_url"),
                       company=j.get("company_name") or slug, title=title, source="recruitee", location=loc,
                       description=html_to_text((j.get("description") or "") + (j.get("requirements") or "")),
                       ats="recruitee", ats_slug=slug, ats_job_id=str(j.get("id")),
                       posted_at=parse_date(j.get("published_at") or j.get("created_at")), salary=sal_s,
                       remote=j.get("remote")))
    return out


def bamboohr(slug: str, want: Want) -> list[dict]:
    data = get_json(f"https://{slug}.bamboohr.com/careers/list")
    known = known_urls(f"https://{slug}.bamboohr.com/careers/{j['id']}" for j in data.get("result", []))
    out = []
    for j in data.get("result", []):
        title = j.get("jobOpeningName", "")
        if not want(title):
            continue
        loc = j.get("location") or {}
        loc_s = ", ".join(x for x in (loc.get("city"), loc.get("state")) if x) if isinstance(loc, dict) else str(loc)
        if j.get("isRemote") or j.get("locationType") == "1":
            loc_s = f"{loc_s} (Remote)" if loc_s else "Remote"
        desc = ""
        try:
            if not needs_text(loc_s, bool(j.get("isRemote"))) or f"https://{slug}.bamboohr.com/careers/{j['id']}" in known:
                raise LookupError
            d = get_json(f"https://{slug}.bamboohr.com/careers/{j['id']}/detail")
            jo = (d.get("result") or {}).get("jobOpening") or {}
            desc = html_to_text(jo.get("description", ""))
            posted = jo.get("datePosted")
            comp = jo.get("compensation")
        except Exception:  # вакансию сохраняем без описания, а не теряем всю компанию
            posted, comp = None, None
        out.append(job(url=f"https://{slug}.bamboohr.com/careers/{j['id']}", company=slug, title=title,
                       source="bamboohr", location=loc_s, description=desc, ats="bamboohr", ats_slug=slug,
                       ats_job_id=str(j["id"]), posted_at=parse_date(posted), salary=comp or None))
    return out


def breezy(slug: str, want: Want) -> list[dict]:
    data = get_json(f"https://{slug}.breezy.hr/json")
    known = known_urls(j.get("url") for j in data)
    out = []
    for j in data:
        title = j.get("name", "")
        if not want(title):
            continue
        loc = j.get("location") or {}
        loc_s = loc.get("name") or ", ".join(filter(None, [loc.get("city"), (loc.get("country") or {}).get("name")]))
        if loc.get("is_remote"):
            loc_s += " (Remote)"
        desc = ""
        try:
            if j["url"] in known or not needs_text(loc_s, loc.get("is_remote")):
                raise LookupError
            page = http_get(j["url"]).decode("utf-8", "replace")
            m = re.search(r'<div class="description">(.*?)</div>\s*</div>', page, re.S)
            desc = html_to_text(m.group(1) if m else page[page.find("<body"):])[:15000]
        except Exception:
            pass
        out.append(job(url=j["url"], company=(j.get("company") or {}).get("name") or slug, title=title,
                       source="breezy", location=loc_s, description=desc, ats="breezy", ats_slug=slug,
                       ats_job_id=j.get("id"), posted_at=parse_date(j.get("published_date")),
                       salary=j.get("salary") or None, remote=loc.get("is_remote")))
    return out


def personio(slug: str, want: Want) -> list[dict]:
    body = None
    host = None
    for tld in ("com", "de"):
        try:
            body = http_get(f"https://{slug}.jobs.personio.{tld}/xml?language=en", retries=0)
            host = f"https://{slug}.jobs.personio.{tld}"
            break
        except HttpError as e:
            if e.status == 429:
                raise
            continue
    if body is None:
        raise HttpError(404, slug)
    root = ET.fromstring(body)
    out = []
    for p in root.findall("position"):
        title = (p.findtext("name") or "").strip()
        if not want(title):
            continue
        pid = p.findtext("id")
        loc = p.findtext("office") or ""
        extra = [o.text for o in p.findall("additionalOffices/office") if o.text]
        if extra:
            loc += " / " + ", ".join(extra)
        desc = "\n".join(f"{(d.findtext('name') or '').strip()}\n{html_to_text(d.findtext('value'))}"
                         for d in p.findall("jobDescriptions/jobDescription"))
        out.append(job(url=f"{host}/job/{pid}", company=p.findtext("subcompany") or slug, title=title,
                       source="personio", location=loc, description=desc, ats="personio", ats_slug=slug,
                       ats_job_id=pid, posted_at=parse_date(p.findtext("createdAt"))))
    return out


def teamtailor(slug: str, want: Want) -> list[dict]:
    body = http_get(f"https://{slug}.teamtailor.com/jobs.rss")
    root = ET.fromstring(body)
    ns = {"tt": "https://teamtailor.com/locations"}
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        if not want(title):
            continue
        locs = [(l.findtext("tt:city", namespaces=ns) or "") + ", " + (l.findtext("tt:country", namespaces=ns) or "")
                for l in it.findall("tt:locations/tt:location", ns)]
        remote = (it.findtext("remoteStatus") or "").lower()
        loc = "; ".join(x.strip(", ") for x in locs if x.strip(", "))
        if remote and remote != "none":
            loc += f" (Remote: {remote})"
        link = it.findtext("link") or ""
        out.append(job(url=link, company=slug, title=title, source="teamtailor", location=loc,
                       description=html_to_text(it.findtext("description")), ats="teamtailor", ats_slug=slug,
                       ats_job_id=link.rsplit("/", 1)[-1].split("-")[0], posted_at=parse_date(it.findtext("pubDate"))))
    return out


FETCHERS = {
    "greenhouse": greenhouse, "lever": lever, "lever_eu": lever_eu, "ashby": ashby, "workable": workable,
    "smartrecruiters": smartrecruiters, "recruitee": recruitee, "bamboohr": bamboohr, "breezy": breezy,
    "personio": personio, "teamtailor": teamtailor, "workday": workday,
}

# Лёгкая проверка «жив ли слаг»: один запрос без деталей.
PROBES = {
    "greenhouse": lambda s: len(get_json(f"https://boards-api.greenhouse.io/v1/boards/{s}/jobs").get("jobs", [])),
    "lever": lambda s: len(get_json(f"https://api.lever.co/v0/postings/{s}?mode=json&limit=200")),
    "lever_eu": lambda s: len(get_json(f"https://api.eu.lever.co/v0/postings/{s}?mode=json&limit=200")),
    "ashby": lambda s: len(get_json(f"https://api.ashbyhq.com/posting-api/job-board/{s}").get("jobs", [])),
    "workable": lambda s: len(post_json(f"https://apply.workable.com/api/v3/accounts/{s}/jobs", {"query": ""}).get("results", [])),
    "smartrecruiters": lambda s: _sr_probe(s),
    "recruitee": lambda s: len(get_json(f"https://{s}.recruitee.com/api/offers/").get("offers", [])),
    "bamboohr": lambda s: len(get_json(f"https://{s}.bamboohr.com/careers/list").get("result", [])),
    "breezy": lambda s: len(get_json(f"https://{s}.breezy.hr/json")),
    "personio": lambda s: len(personio(s, lambda t: True)),
    "teamtailor": lambda s: len(teamtailor(s, lambda t: True)),
    "workday": lambda s: _wd_probe(s),
}


def _sr_probe(s: str) -> int:
    d = get_json(f"https://api.smartrecruiters.com/v1/companies/{s}/postings?limit=1")
    if d.get("totalFound", 0) == 0:
        raise HttpError(404, s)  # SmartRecruiters отдаёт 200 и для несуществующих компаний
    return d["totalFound"]

from jobradar.sources.ats_extra import EXTRA_FETCHERS, EXTRA_PROBES  # noqa: E402

FETCHERS.update(EXTRA_FETCHERS)
PROBES.update(EXTRA_PROBES)
