"""Найти настоящую форму работодателя для вакансий с бордов (Himalayas, Jobicy, WWR…) через публичные API ATS.

Страницы бордов в автоматическом браузере закрыты Cloudflare, обходить его мы не будем.
Вместо этого по названию компании ищем её доску на ATS и вакансию с тем же заголовком.
Найденные доски копятся в companies_discovered.yaml и попадают в обычный сбор.
"""
from __future__ import annotations

import html
import json
import re
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from jobradar import db
from jobradar.config import DATA, ROOT, load_yaml, save_yaml, update_yaml
from jobradar.sources import ats as A
from jobradar.sources.common import detect_ats
from jobradar.util import get_json, http_get, post_json, title_similarity

DISCOVERED = ROOT / "companies_discovered.yaml"
BOARD_SOURCES = ("himalayas", "jobicy", "wwr", "remotive", "remoteok", "euremotejobs", "workingnomads", "arbeitnow",
                 "hn_jobs", "landing", "nofluff", "jobspresso", "nodesk", "remotefirstjobs", "vibehackers", "scrapebadger_google")


def _variants(company: str) -> list[str]:
    n = re.sub(r"\(.*?\)", "", company.lower()).replace("&", "and")
    n = re.sub(r"\b(inc|llc|ltd|limited|gmbh|corp|s\.a\.|sa|bv)\b\.?", "", n).strip()
    base = re.sub(r"[^a-z0-9]+", "", n)
    hy = re.sub(r"[^a-z0-9]+", "-", n).strip("-")
    first = re.sub(r"[^a-z0-9]+", "", n.split()[0]) if n.split() else base
    return list(dict.fromkeys(v for v in (base, hy, first, base + "hq") if len(v) > 1))


MIN_SIM = 0.85
TRIED_PATH = DATA / "resolve_tried.json"  # негативный кэш: {job_id: unix-время последней попытки}
RETRY_DAYS = 7


def _same_title(a: str, b: str) -> bool:
    return title_similarity(a, b) >= MIN_SIM


def _best(cands, title: str):
    """cands: (заголовок, результат). Берём лучшее совпадение, а не первое подходящее."""
    best, best_s = None, MIN_SIM - 1e-9
    for t, val in cands:
        sc = title_similarity(t or "", title)
        if sc > best_s:
            best, best_s = val, sc
    return best


def _light(ats_name: str, slug: str, title: str):
    """Один лёгкий запрос к доске; (ats_job_id, apply_url) если нашлась вакансия с тем же заголовком (лучшее совпадение)."""
    if ats_name == "greenhouse":
        d = get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", retries=0, timeout=10).get("jobs", [])
        return _best(((j.get("title", ""), (str(j["id"]), j["absolute_url"])) for j in d), title)
    elif ats_name in ("lever", "lever_eu"):
        host = "api.eu.lever.co" if ats_name == "lever_eu" else "api.lever.co"
        d = get_json(f"https://{host}/v0/postings/{slug}?mode=json", retries=0, timeout=15)
        return _best(((j.get("text", ""), (j["id"], j.get("applyUrl") or j["hostedUrl"])) for j in d), title)
    elif ats_name == "ashby":
        d = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", retries=0, timeout=10).get("jobs", [])
        return _best(((j.get("title", ""), (j["id"], j.get("applyUrl") or j.get("jobUrl"))) for j in d), title)
    elif ats_name == "workable":
        d = post_json(f"https://apply.workable.com/api/v3/accounts/{slug}/jobs", {"query": title[:60]}, retries=0, timeout=10)
        return _best(((j.get("title", ""), (j["shortcode"], f"https://apply.workable.com/{slug}/j/{j['shortcode']}/"))
                      for j in d.get("results", [])), title)
    elif ats_name == "smartrecruiters":
        d = get_json(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?"
                     + urllib.parse.urlencode({"q": title[:60], "limit": 50}), retries=0, timeout=10)
        return _best(((j.get("name", ""), (str(j["id"]), f"https://jobs.smartrecruiters.com/{(j.get('company') or {}).get('identifier') or slug}/{j['id']}"))
                      for j in d.get("content", [])), title)
    elif ats_name == "recruitee":
        d = get_json(f"https://{slug}.recruitee.com/api/offers/", retries=0, timeout=10).get("offers", [])
        return _best(((j.get("title", ""), (str(j["id"]), j.get("careers_apply_url") or j.get("careers_url"))) for j in d), title)
    elif ats_name == "breezy":
        d = get_json(f"https://{slug}.breezy.hr/json", retries=0, timeout=10) or []
        return _best(((j.get("name", ""), (j.get("id") or j.get("friendly_id"), j.get("url"))) for j in d), title)
    return None


ATS_ORDER = ("greenhouse", "ashby", "lever", "workable", "smartrecruiters", "recruitee", "breezy")


def find_on_ats(company: str, title: str, extra_slugs: list[str] | None = None) -> dict | None:
    slugs = list(dict.fromkeys([*(extra_slugs or []), *_variants(company)]))
    for slug in slugs:
        for ats_name in ATS_ORDER:
            try:
                hit = _light(ats_name, slug, title)
            except Exception:
                continue
            if hit:
                jid, url = hit
                return {"_board": (ats_name, slug), "ats": "lever" if ats_name == "lever_eu" else ats_name,
                        "ats_job_id": jid, "apply_url": url}
    return None


def remember(ats_name: str, slug: str) -> None:
    def _add(data):
        lst = data.setdefault(ats_name, [])
        if slug not in lst:
            lst.append(slug)
        return data
    update_yaml(DISCOVERED, _add)


def _load_tried() -> dict:
    try:
        return json.loads(TRIED_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def resolve_queued(limit: int = 250) -> int:
    tried = _load_tried()
    now = time.time()
    with db.db() as con:
        rows = [dict(r) for r in con.execute(
            "SELECT id, company, title, url FROM jobs WHERE status IN ('queued','link_only') AND source IN (%s) "
            "AND (ats IS NULL OR ats IN ('himalayas','other','hn','jobicy')) ORDER BY score DESC LIMIT ?"
            % ",".join("?" * len(BOARD_SOURCES)), (*BOARD_SOURCES, limit)).fetchall()]
    rows = [r for r in rows if now - tried.get(str(r["id"]), 0) >= RETRY_DAYS * 86400]  # не чаще раза в 7 дней
    found = 0

    def work(r):
        m = re.search(r"himalayas\.app/companies/([a-z0-9-]+)/", r.get("url") or "")  # слаг компании на Himalayas
        extra = [m.group(1), m.group(1).replace("-", "")] if m else []
        return r, page_form(r.get("url") or "") or find_on_ats(r["company"], r["title"], extra)

    with ThreadPoolExecutor(8) as ex:
        for r, j in ex.map(work, rows):
            tried[str(r["id"])] = now
            if not j:
                continue
            ats_name, slug = j["_board"]
            if slug:
                remember(ats_name, slug)
            with db.db() as con:
                same = con.execute("SELECT status, status_reason FROM jobs WHERE ats=? AND ats_job_id=? AND id<>? AND status IN ('filtered','skipped','submitted') "
                                   "AND COALESCE(status_reason,'') NOT LIKE 'старше%'", (j["ats"], j["ats_job_id"], r["id"])).fetchone()
                if same:  # эта же вакансия уже проверена на сайте работодателя, там условия точнее, чем на доске
                    db.set_job_status(con, r["id"], "filtered", "уже подано" if same["status"] == "submitted" else same["status_reason"] or "уже отсеяна")
                    continue
                con.execute("UPDATE jobs SET apply_url=?, ats=?, ats_slug=?, ats_job_id=?, status='queued', "
                            "status_reason=? WHERE id=? AND status IN ('queued','link_only')",
                            (j["apply_url"], j["ats"], slug, j["ats_job_id"], f"форма найдена на {ats_name}" if slug else "форма найдена на сайте работодателя", r["id"]))
            found += 1
    try:
        tried = {k: v for k, v in tried.items() if now - v < 30 * 86400}
        TRIED_PATH.parent.mkdir(parents=True, exist_ok=True)
        TRIED_PATH.write_text(json.dumps(tried), encoding="utf-8")
    except Exception:
        pass
    return found


ATS_LINK = [
    ("greenhouse", re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([a-z0-9_-]+)", re.I)),
    ("lever_eu", re.compile(r"jobs\.eu\.lever\.co/([a-z0-9_.-]+)", re.I)),
    ("lever", re.compile(r"jobs\.lever\.co/([a-z0-9_.-]+)", re.I)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([a-z0-9_.%-]+)", re.I)),
    ("workable", re.compile(r"apply\.workable\.com/([a-z0-9_-]+)", re.I)),
]


_JP_APPLY = re.compile(r'<a[^>]*href="([^"]+)"[^>]*>\s*Apply for job', re.I)
_JOB_ID = re.compile(r"/jobs/(\d+)|/([0-9a-f]{8}-[0-9a-f-]{27})|/j/([A-Z0-9]+)", re.I)


def page_form(url: str) -> dict | None:
    """Jobspresso даёт прямую ссылку на анкету работодателя на странице вакансии."""
    if not re.match(r"https://(?:www\.)?jobspresso\.co/job/", url):
        return None
    try:
        m = _JP_APPLY.search(http_get(url, retries=1, timeout=20).decode("utf-8", "replace"))
    except Exception:
        return None
    link = re.sub(r"[?&]utm_[a-z]+=[^&]*", "", html.unescape(m.group(1))) if m else ""
    if "?" not in link:
        link = link.replace("&", "?", 1)
    if not link.startswith("http") or db.is_aggregator(link):
        return None
    for ats_name, rx in ATS_LINK:
        b, i = rx.search(link), _JOB_ID.search(link)
        if b and i:
            return {"_board": (ats_name, b.group(1)), "ats": "lever" if ats_name == "lever_eu" else ats_name,
                    "ats_job_id": next(filter(None, i.groups())), "apply_url": link}
    return {"_board": ("other", None), "ats": detect_ats(link), "ats_job_id": None, "apply_url": link}


def known_boards() -> set[tuple[str, str]]:
    from jobradar.config import COMPANIES_PATH
    out = set()
    for path in (COMPANIES_PATH, DISCOVERED):
        for ats_name, block in (load_yaml(path, {}) or {}).items():
            for g in (block.values() if isinstance(block, dict) else [block]):
                out.update((ats_name, str(x).lower()) for x in g or [])
    return out


def _board_alive(ats_name: str, slug: str) -> bool:
    try:
        if ats_name == "greenhouse":
            return "jobs" in get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", retries=0, timeout=10)
        if ats_name in ("lever", "lever_eu"):
            host = "api.eu.lever.co" if ats_name == "lever_eu" else "api.lever.co"
            return isinstance(get_json(f"https://{host}/v0/postings/{slug}?mode=json", retries=0, timeout=10), list)
        if ats_name == "ashby":
            return "jobs" in get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", retries=0, timeout=10)
        if ats_name == "workable":
            return "results" in post_json(f"https://apply.workable.com/api/v3/accounts/{slug}/jobs", {"query": ""}, retries=0, timeout=10)
    except Exception:
        return False
    return False


def harvest_links(links: list[str]) -> int:
    """Новые доски ATS из ссылок (HN, описания вакансий): проверить и добавить в companies_discovered.yaml."""
    have = known_boards()
    cand = set()
    for link in links:
        for ats_name, rx in ATS_LINK:
            m = rx.search(link or "")
            if m:
                slug = m.group(1).lower().strip(".-")
                if len(slug) > 1 and slug not in ("embed", "api", "jobs") and (ats_name, slug) not in have:
                    cand.add((ats_name, slug))
                break
    added = 0
    with ThreadPoolExecutor(8) as ex:
        for (ats_name, slug), ok in zip(cand, ex.map(lambda c: _board_alive(*c), cand)):
            if ok:
                remember(ats_name, slug)
                added += 1
    return added
