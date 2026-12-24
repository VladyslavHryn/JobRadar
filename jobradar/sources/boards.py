"""Ремоут-борды: Himalayas, RemoteOK, Jobicy, We Work Remotely, euremotejobs."""
from __future__ import annotations

import html
import json
import re
import urllib.parse
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

from jobradar.config import DATA, load_settings
from jobradar.util import (HttpError, atomic_write_text, cancelled, get_json, html_to_text, http_get, parse_date, polite)
from jobradar.sources import rotation, throttle
from jobradar.sources.common import job, monthly_usd, salary_str

QUERIES = ["junior", "intern", "internship", "trainee", "graduate", "entry level", "werkstudent",
           "working student", "junior developer", "junior engineer", "junior qa", "technical support",
           "developer", "software engineer", "frontend", "backend", "full stack", "qa engineer", "tester",
           "support engineer", "customer support", "python", "javascript", "typescript", "react", "node",
           "php", "data analyst", "seo", "wordpress", "web developer", "automation",
           "support specialist", "no-code", "n8n", "unity", "content", "link building", "ppc", "ai engineer",
           "claude", "LLM", "AI automation", "AI agents", "ai developer", "prompt", "founding engineer"]


BOARD_BUDGET = 90  # секунд на один борд: дальше отдаём то, что успели собрать


def _over(t0: float, budget: int = BOARD_BUDGET) -> bool:
    return time.time() - t0 > budget or cancelled()  # дедлайн сбора отменяет и долгие борды


HIMALAYAS_GAP = 1.3     # без ключа сайт даёт около 60 запросов в минуту на всех: идём медленнее, иначе 429 обрезает выдачу
_himalayas_last = [0.0]
HIMALAYAS_BUDGET = 190   # меньше общих 240 секунд сбора: иначе обрывали раньше, чем запомнится место в списке слов, и хвост списка не искался
HIMALAYAS_MIN_NEW = 3   # страница слова, принёсшая <= 2 новых ссылок, останавливает слово: дальше листать нечего


def himalayas(want) -> list[dict]:
    t0 = time.time()
    out, seen_all, seen = throttle.FetchResult(), set(), set()
    words = rotation.upcoming("himalayas", QUERIES, len(QUERIES))  # не успели до конца списка: в следующий раз начнём с этого места
    # 1) все Entry-level, открытые для Украины (до 40 страниц); 2) запросы по ключевым словам
    sweeps = [({"seniority": "Entry-level"}, 40)] + [({"q": q}, 5) for q in words]
    done = sent = 0
    for n, (params, pages) in enumerate(sweeps):
        throttle.emit_partial(out[sent:])  # общий лимит времени не съест собранное
        sent = len(out)
        for page in range(1, pages + 1):
            if _over(t0, HIMALAYAS_BUDGET):
                break
            url = "https://himalayas.app/jobs/api/search?" + urllib.parse.urlencode(
                {**params, "country": "UA", "sort": "recent", "page": page})
            time.sleep(max(0.0, HIMALAYAS_GAP - (time.time() - _himalayas_last[0])))
            _himalayas_last[0] = time.time()
            try:
                jobs = get_json(url).get("jobs", [])
            except Exception as e:
                out.error = str(e)[:200]
                if isinstance(e, HttpError) and e.status in (403, 429):
                    rotation.advance("himalayas", QUERIES, done)
                    if not seen_all:
                        raise
                    return out  # лимит: отдаём собранное, источник помечается ошибкой и отдыхает
                break
            fresh = 0
            for j in jobs:
                link = (j.get("applicationLink") or j.get("guid") or "").split("?")[0]
                if not link:
                    continue
                if link not in seen_all:
                    seen_all.add(link)
                    fresh += 1
                if link in seen or not want(j.get("title", "")):
                    continue
                seen.add(link)
                locs = j.get("locationRestrictions") or []
                loc = "Worldwide" if not locs else ("Ukraine+" if "Ukraine" in locs and len(locs) > 5 else ", ".join(locs[:8]))
                out.append(job(url=link, company=j.get("companyName"), title=j.get("title"), source="himalayas",
                               location=f"Remote: {loc}", description=html_to_text(j.get("description")),
                               posted_at=parse_date(j.get("pubDate")),
                               salary=salary_str(j.get("minSalary"), j.get("maxSalary"), j.get("currency"), j.get("salaryPeriod")),
                               salary_min_usd=monthly_usd(j.get("minSalary"), j.get("currency"), j.get("salaryPeriod")),
                               seniority_hint=",".join(j.get("seniority") or []), remote=True))
            if not jobs or (n and fresh < HIMALAYAS_MIN_NEW):  # неполная страница ещё не конец: так сказано в описании API
                break
        else:
            done += n > 0
            continue
        if _over(t0, HIMALAYAS_BUDGET):
            break
        done += n > 0
    rotation.advance("himalayas", QUERIES, done)
    return out


def remoteok(want) -> list[dict]:
    data = get_json("https://remoteok.com/api")
    out = []
    for j in data[1:]:
        title = j.get("position") or ""
        if not want(title):
            continue
        smin = j.get("salary_min") or None
        out.append(job(url=j.get("url") or f"https://remoteok.com/remote-jobs/{j.get('id')}",
                       apply_url=j.get("apply_url") or j.get("url"), company=j.get("company"), title=title,
                       source="remoteok", location=f"Remote: {j.get('location') or 'Worldwide'}",
                       description=html_to_text(j.get("description")), posted_at=parse_date(j.get("epoch") or j.get("date")),
                       salary=salary_str(smin, j.get("salary_max"), "USD", "annual"),
                       salary_min_usd=monthly_usd(smin, "USD", "annual"), remote=True))
    return out


JOBICY_TTL = 3600  # Jobicy просит не чаще раза в час


def jobicy(want) -> list[dict]:
    cp = DATA / "jobicy_cache.json"
    try:
        cache = json.loads(cp.read_text(encoding="utf-8"))
    except Exception:
        cache = {"ts": 0, "jobs": []}
    raw = cache.get("jobs") or []
    if time.time() - cache.get("ts", 0) >= JOBICY_TTL or not raw:
        fresh, ok_n = [], 0
        for params in ({"count": 100, "industry": "dev"}, {"count": 100, "industry": "tech-support"},
                       {"count": 100, "industry": "qa"}, {"count": 100, "level": "entry"},
                       *({"count": 100, "industry": i} for i in ("marketing", "copywriting", "admin", "supporting") if _beyond_it(want))):
            if cancelled():
                break
            try:
                data = get_json("https://jobicy.com/api/jobs?" + urllib.parse.urlencode(params))
            except HttpError:
                continue
            ok_n += 1
            fresh += data.get("jobs", [])
        if ok_n:
            raw = fresh
            try:
                atomic_write_text(cp, json.dumps({"ts": time.time(), "jobs": raw}, ensure_ascii=False))
            except OSError:
                pass
    out, seen = [], set()
    for j in raw:
        url = j.get("url")
        title = j.get("jobTitle", "")
        if not url or url in seen or not want(title):
            continue
        seen.add(url)
        out.append(job(url=url, company=j.get("companyName"), title=title, source="jobicy",
                       location=f"Remote: {j.get('jobGeo') or ''}",
                       description=html_to_text(j.get("jobDescription") or j.get("jobExcerpt")),
                       posted_at=parse_date(j.get("pubDate")),
                       salary=salary_str(j.get("salaryMin") or j.get("annualSalaryMin"),
                                         j.get("salaryMax") or j.get("annualSalaryMax"),
                                         j.get("salaryCurrency"), j.get("salaryPeriod") or "annual"),
                       seniority_hint=j.get("jobLevel"), remote=True))
    return out


def _rss(url: str):
    root = ET.fromstring(http_get(url))
    return root.iter("item")


def _beyond_it(want) -> bool:
    """В фильтрах включены направления вне IT (контент, маркетинг, ассистент)? Иначе эти разделы не качаем: всё равно отсеются."""
    return any(want(t) for t in ("Marketing Assistant", "Content Manager", "Virtual Assistant", "Copywriter"))


def wwr(want) -> list[dict]:
    out = []
    for cat in ("remote-programming-jobs", "remote-full-stack-programming-jobs", "remote-front-end-programming-jobs",
                "remote-back-end-programming-jobs", "remote-customer-support-jobs", "remote-devops-sysadmin-jobs",
                *(("remote-sales-and-marketing-jobs", "all-other-remote-jobs") if _beyond_it(want) else ())):
        try:
            items = list(_rss(f"https://weworkremotely.com/categories/{cat}.rss"))
        except Exception:
            continue
        for it in items:
            raw = it.findtext("title") or ""
            company, _, title = raw.partition(":")
            title = title.strip() or raw
            if not want(title):
                continue
            out.append(job(url=it.findtext("link") or "", company=company.strip(), title=title, source="wwr",
                           location=f"Remote: {it.findtext('region') or ''}",
                           description=html_to_text(it.findtext("description")), posted_at=parse_date(it.findtext("pubDate")),
                           remote=True))
    return out


EUR_H = {"User-Agent": "JobRadar/1.0 (personal job search)"}  # с маскировкой под Chrome сайт отвечает 520


def euremotejobs(want) -> list[dict]:
    """EU Remote Jobs (WP Job Manager): RSS сломан, берём список через jm-ajax по джуновским словам,
    у подходящих по заголовку открываем страницу: описание и прямая ссылка на форму работодателя."""
    import html as _h
    import re as _re
    from concurrent.futures import ThreadPoolExecutor
    from jobradar.sources.common import detect_ats
    t0 = time.time()
    seen, cand = set(), []
    for kw in ("junior", "trainee", "graduate", "entry level"):  # поиск полнотекстовый: широкие слова тянут сеньоров
        for page in range(1, 6):
            if _over(t0):
                break
            try:
                d = get_json("https://euremotejobs.com/jm-ajax/get_listings/?"
                             + urllib.parse.urlencode({"per_page": 50, "page": page, "search_keywords": kw}), retries=1,
                             headers=EUR_H)
            except Exception:
                break
            for li in _re.findall(r'<li[^>]*job_listing[^>]*>(.*?)</li>', d.get("html") or "", _re.S):
                href = _re.search(r'href="(https://euremotejobs\.com/job/[^"]+)"', li)
                title = _re.search(r'job_listing-title">([^<]+)<', li)
                if not href or not title or href.group(1) in seen:
                    continue
                seen.add(href.group(1))
                title = _h.unescape(title.group(1)).strip()
                if not want(title):
                    continue
                comp = _re.search(r'job_listing-company">\s*<strong>([^<]*)<', li)
                loc = _re.search(r'google_map_link"[^>]*>([^<]*)<', li) or _re.search(r'job_listing-location[^>]*>\s*([^<]+)<', li)
                cand.append({"url": href.group(1), "title": title, "company": _h.unescape(comp.group(1)).strip() if comp else "?",
                             "location": _h.unescape(loc.group(1)).strip() if loc else ""})
            if page >= int(d.get("max_num_pages") or 1):
                break

    def detail(c):
        try:
            html = http_get(c["url"], timeout=10, retries=0, headers=EUR_H).decode("utf-8", "replace")
        except Exception:
            return None
        m = _re.search(r'<a href="([^"]+)"[^>]*application_button_link', html)
        apply = _h.unescape(m.group(1)).split("?utm_")[0] if m else None
        body = _re.sub(r"(?is)<(style|script)\b.*?</\1>", " ", html)  # иначе селектор из <style> принимается за описание
        dm = _re.search(r'class="[^"]*job_listing-description[^"]*"[^>]*>(.*?)</div>\s*</div>', body, _re.S)
        desc = html_to_text(dm.group(1) if dm else "")
        dt = _re.search(r'"datePosted"\s*:\s*"([^"]+)"', html)
        a = detect_ats(apply) if apply else None
        return job(url=c["url"], apply_url=apply, ats=a, company=c["company"], title=c["title"], source="euremotejobs",
                   location=f"Remote: {c['location'] or 'Europe'}", description=desc,
                   posted_at=parse_date(dt.group(1)) if dt else None, remote=True)

    with ThreadPoolExecutor(8) as ex:
        return [j for j in ex.map(detail, cand[:60]) if j]


def workingnomads(want) -> list[dict]:
    out = []
    for j in get_json("https://www.workingnomads.com/api/exposed_jobs/"):
        if not want(j.get("title", "")):
            continue
        out.append(job(url=j["url"], company=j.get("company_name"), title=j.get("title"), source="workingnomads",
                       location=f"Remote: {j.get('location') or ''}", description=html_to_text(j.get("description")),
                       posted_at=parse_date(j.get("pub_date")), remote=True))
    return out


def arbeitnow(want) -> list[dict]:
    t0 = time.time()
    out = []
    for page in range(1, 6):
        if _over(t0):
            break
        try:
            data = get_json(f"https://www.arbeitnow.com/api/job-board-api?page={page}")
        except HttpError:
            break
        for j in data.get("data", []):
            if not j.get("remote") or not want(j.get("title", "")):
                continue
            out.append(job(url=j["url"], company=j.get("company_name"), title=j.get("title"), source="arbeitnow",
                           location=f"Remote: {j.get('location') or ''}", description=html_to_text(j.get("description")),
                           posted_at=parse_date(j.get("created_at")), remote=True))
        if not (data.get("links") or {}).get("next"):
            break
    return out


def hn_jobs(want) -> list[dict]:
    """Вакансии YC-стартапов (тег job на HN): заголовок «X (YC S24) is hiring a Y in Z»."""
    import re as _re
    out = []
    data = get_json("https://hn.algolia.com/api/v1/search_by_date?tags=job&hitsPerPage=200")
    for h in data.get("hits", []):
        raw = h.get("title") or ""
        m = _re.match(r"(.+?)\s*(?:\(YC [^)]*\))?\s+(?:is|are)\s+hiring\s+(?:an?\s+|for\s+)?(.+?)(?:\s+(?:in|at|–|-)\s+(.+))?$", raw, _re.I)
        if not m:
            continue
        company, title, loc = m.group(1).strip(), m.group(2).strip(), (m.group(3) or "").strip()
        if not want(title) or not h.get("url"):
            continue
        out.append(job(url=h["url"], company=company, title=title, source="hn_jobs", location=loc or "",
                       description=html_to_text(h.get("story_text") or ""), posted_at=parse_date(h.get("created_at")),
                       remote=bool(_re.search(r"remote", raw, _re.I))))
    return out


def landing(want) -> list[dict]:
    out = []
    for offset in (0, 50, 100, 150):
        try:
            data = get_json(f"https://landing.jobs/api/v1/jobs?limit=50&offset={offset}")
        except HttpError:
            break
        for j in data:
            if not j.get("remote") or not want(j.get("title", "")):
                continue
            desc = "\n".join(html_to_text(j.get(k) or "") for k in ("role_description", "main_requirements", "nice_to_have"))
            out.append(job(url=j["url"], company=(j.get("url", "").split("/at/")[-1].split("/")[0]), title=j["title"],
                           source="landing", location="Remote: " + ", ".join(l.get("country_code", "") for l in j.get("locations") or []),
                           description=desc, posted_at=parse_date(j.get("published_at")),
                           salary=salary_str(j.get("gross_salary_low"), j.get("gross_salary_high"), j.get("currency_code"), "annual"),
                           salary_min_usd=monthly_usd(j.get("gross_salary_low"), j.get("currency_code"), "annual"), remote=True))
        if len(data) < 50:
            break
    return out


def nofluff(want) -> list[dict]:
    """NoFluffJobs (Польша): удалённые junior/trainee. Подача через их сайт, поэтому только ссылкой."""
    t0 = time.time()
    from jobradar.util import post_json
    out = []
    postings = []
    for page in range(1, 16):
        if _over(t0):
            break
        body = {"criteriaSearch": {"seniority": ["junior", "trainee"], "city": ["remote"]}, "page": page}
        try:
            data = post_json(f"https://nofluffjobs.com/api/search/posting?page={page}&salaryCurrency=PLN&salaryPeriod=month&region=pl&language=en-GB", body)
        except Exception:
            if not postings:
                raise  # первая же страница не открылась: это ошибка источника, а не «пусто»
            break  # дальше страницы не идут: берём собранное
        postings += data.get("postings", [])
        if page >= (data.get("totalPages") or 1):
            break
    for p in postings:
        title = p.get("title", "")
        if not want(title):
            continue
        loc = p.get("location") or {}
        countries = sorted({(pl.get("country") or {}).get("name", "") for pl in loc.get("places", []) if pl.get("country")})
        sal = p.get("salary") or {}
        out.append(job(url=f"https://nofluffjobs.com/job/{p.get('url') or p['id']}", company=p.get("name"), title=title,
                       source="nofluff", location=("Remote" if loc.get("fullyRemote") else "Hybrid") + (": " + ", ".join(countries) if countries else ""),
                       description=f"{title}. {p.get('technology') or ''}. Seniority: {', '.join(p.get('seniority') or [])}",
                       posted_at=parse_date((p.get("renewed") or p.get("posted") or 0) / 1000 if (p.get("renewed") or p.get("posted")) else None),
                       salary=salary_str(sal.get("from"), sal.get("to"), sal.get("currency"), "month") if sal else None,
                       salary_min_usd=monthly_usd(sal.get("from"), sal.get("currency"), "month") if sal else None,
                       seniority_hint="junior", remote=bool(loc.get("fullyRemote"))))
    return out


def _rss_board(name: str, url: str, want) -> list[dict]:
    out = []
    for it in _rss(url):
        raw = it.findtext("title") or ""
        company, title = "", raw
        for sep in (" at ", ": ", " | ", " – "):
            if sep in raw:
                a, b = raw.split(sep, 1)
                title, company = (a, b) if sep == " at " else (b, a)
                break
        for ch in it:
            if ch.tag.endswith("company") and ch.text:
                company = ch.text
        if not want(title.strip()):
            continue
        out.append(job(url=it.findtext("link") or "", company=company.strip() or "?", title=title.strip(), source=name,
                       location="Remote", description=html_to_text(it.findtext("description")),
                       posted_at=parse_date(it.findtext("pubDate")), remote=True))
    return out


DOU_CATEGORIES = ("Support", "QA", "Front End", "Node.js", "Python", "DevOps", "SEO", ".NET", "PHP", "Java", "Android", "iOS/macOS", "Analyst",
                  "Data Science", "Data Engineer", "AI/ML", "SysAdmin", "Golang", "C++", "Unity", "Project Manager", "Design", "Marketing",
                  "No-code", "ERP/CRM", "Assistant", "Copywriter", "Technical Writer", "Security", "Unreal Engine", "Flutter", "React Native",
                  "Ruby", "Rust", "Salesforce", "DBA", "Embedded", "Blockchain", "Product Manager", "HR", "Sales", "Animator", "Artist", "Other")
DOU_PER_RUN = 44  # лент разделов за прогон; при двух уровнях опыта весь круг за два прогона
DOU_GAP = 1.0     # не чаще запроса в секунду


def _dou_feeds() -> tuple[list[str], list[str]]:
    """(общие ленты на каждый прогон, ленты разделов по кругу). Лента отдаёт только 25 свежих, поэтому нужны разделы."""
    level = (load_settings().get("filters") or {}).get("level")
    exp = ("0-1",) if level == "junior" else ("0-1", "1-3")
    return [f"exp={e}&remote" for e in exp], [f"exp={e}&remote&category={urllib.parse.quote_plus(c)}" for c in DOU_CATEGORIES for e in exp]


def dou(want) -> list[dict]:
    """DOU: удалённые вакансии для начинающих. Заголовок «Роль в Компания, $800–1200, Киев, віддалено».
    Откликаются на самом DOU под своим аккаунтом, поэтому такие вакансии идут в очередь «подай на сайте»."""
    t0, out, seen = time.time(), throttle.FetchResult(), set()
    main, extra = _dou_feeds()
    done = 0
    for i, q in enumerate(main + rotation.upcoming("dou", extra, DOU_PER_RUN)):
        if i and _over(t0):
            break
        try:
            with polite("jobs.dou.ua", concurrency=1, gap=DOU_GAP):
                items = list(_rss("https://jobs.dou.ua/vacancies/feeds/?" + q))
        except Exception as e:
            if not i:
                raise  # не отвечает сам DOU: это ошибка источника, а не одного раздела
            out.error = str(e)[:200]
            if isinstance(e, HttpError) and e.status in (403, 429):
                break  # сайт просит остановиться: отдаём собранное
            items = []
        done += i >= len(main)
        for it in items:
            link = (it.findtext("link") or "").split("?")[0]
            raw = html.unescape(it.findtext("title") or "").replace("\xa0", " ").strip()
            title, _, rest = raw.partition(" в ")
            if not link or link in seen or not rest or not want(title.strip()):
                continue
            seen.add(link)
            parts = [p.strip() for p in rest.split(", ")]
            money = next((p for p in parts[1:] if "$" in p), "")
            out.append(job(url=link, company=parts[0], title=title.strip(), source="dou", location="Remote, Ukraine", salary=money or None,
                           description=html_to_text(it.findtext("description")), posted_at=parse_date(it.findtext("pubDate")), remote=True))
    rotation.advance("dou", extra, done)
    return out


def realworkfromanywhere(want) -> list[dict]:
    """Удалёнка из любой страны. XML у них бывает битым, поэтому разбираем по блокам, а не парсером."""
    raw = http_get("https://www.realworkfromanywhere.com/rss.xml")
    raw = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)

    def tag(block, name):
        m = re.search(rf"<{name}[^>]*>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</{name}>", block, re.S)
        return html.unescape(m.group(1)).strip() if m else ""

    out = []
    for block in re.findall(r"<item>(.*?)</item>", raw, re.S):
        title, _, company = tag(block, "title").rpartition(" at ")
        link = tag(block, "link")
        if not title or not link or not want(title.strip()):
            continue
        out.append(job(url=link, company=company.strip() or "?", title=title.strip(), source="realworkfromanywhere", location="Remote, Worldwide",
                       description=html_to_text(tag(block, "description")), posted_at=parse_date(tag(block, "pubDate")), remote=True))
    return out


def jobspresso(want):
    """В ленте есть всё: компания и страна в поле автора («Supabase<br>⚲ United States»), полное описание в content:encoded."""
    out = []
    for it in _rss("https://jobspresso.co/feed/?post_type=job_listing"):
        title = (it.findtext("title") or "").strip()
        if not want(title):
            continue
        by = {ch.tag.rsplit("}", 1)[-1]: ch.text or "" for ch in it}
        company, _, place = by.get("creator", "").partition("⚲")
        place = html_to_text(place).replace("\xa0", " ").strip()
        out.append(job(url=it.findtext("link") or "", company=html_to_text(company).strip() or "?", title=title, source="jobspresso",
                       location=f"Remote: {place}" if place else "Remote", description=html_to_text(by.get("encoded") or by.get("description")),
                       posted_at=parse_date(it.findtext("pubDate")), remote=True))
    return out


def nodesk(want):
    return _rss_board("nodesk", "https://nodesk.co/remote-jobs/index.xml", want)


def remotefirstjobs(want):
    return _rss_board("remotefirstjobs", "https://remotefirstjobs.com/rss/jobs.rss", want)


def workable_search(want) -> list[dict]:
    """Обёртка: Workable банит за частые запросы (429), поэтому живой опрос не чаще раза в 6 часов,
    между ними и при блокировке отдаём прошлый результат из кэша. Кэш пишется только после полного обхода."""
    cp = DATA / "workable_cache.json"
    try:
        cache = json.loads(cp.read_text(encoding="utf-8"))
    except Exception:
        cache = {"ts": 0, "jobs": []}
    if time.time() - cache.get("ts", 0) < 6 * 3600 and cache.get("jobs"):
        return [j for j in cache["jobs"] if want(j.get("title", ""))]
    fresh, complete = _workable_live(want)
    if fresh and complete:
        atomic_write_text(cp, json.dumps({"ts": time.time(), "jobs": fresh}, ensure_ascii=False))
        return fresh
    if cache.get("jobs"):  # блок/таймаут: кэш не трогаем, повтор примерно через час
        cache["ts"] = time.time() - 5 * 3600
        atomic_write_text(cp, json.dumps(cache, ensure_ascii=False))
    seen = {j["url"] for j in fresh}
    return fresh + [j for j in cache.get("jobs", []) if want(j.get("title", "")) and j.get("url") not in seen]


WORKABLE_ROLES = ("python developer", "full stack developer", "frontend developer", "backend developer", "react developer", "software engineer",
                  "AI engineer", "automation engineer", "integration engineer", "QA engineer", "web developer", "technical support engineer")
WORKABLE_BUDGET = 200  # 18 запросов по нескольку страниц с паузой; меньше общих 240 секунд сбора, иначе всё пропадёт


def _workable_live(want) -> tuple[list[dict], bool]:
    """Общий поиск Workable (jobs.workable.com): всё с локацией Украина, remote по джуновским словам и свежие remote по ролям.
    Возвращает (вакансии, полный_ли_обход): 429, таймаут бюджета и отмена делают обход неполным."""
    t0 = time.time()
    out, seen = [], set()
    complete = True
    # day_range считает сайт: без него обход уходил в вакансии старше месяца и не укладывался в срок
    sweeps = [{"location": "Ukraine"}] + [{"query": q, "workplace": "remote", "day_range": 14} for q in
              ("junior", "intern", "trainee", "graduate", "entry level")]
    # Роли без слова junior: уровень часто назван только в тексте. Окно короче, обход каждые 6 часов
    sweeps += [{"query": q, "workplace": "remote", "day_range": 4} for q in WORKABLE_ROLES]
    for params in sweeps:
        token = None
        for _ in range(25):
            if _over(t0, WORKABLE_BUDGET):
                return out, False
            q = dict(params, **({"pageToken": token} if token else {}))
            try:
                data = get_json("https://jobs.workable.com/api/v1/jobs?" + urllib.parse.urlencode(q), retries=0)
            except HttpError as e:
                if getattr(e, "status", 0) == 429:
                    return out, False  # блок: не долбим дальше
                complete = False
                break
            time.sleep(1.0)
            for j in data.get("jobs", []):
                url = j.get("url") or ""
                if not url or url in seen or not want(j.get("title", "")):
                    continue
                seen.add(url)
                locs = [x for x in (j.get("locations") or []) if x != "TELECOMMUTE"]
                remote = j.get("workplace") == "remote" or "TELECOMMUTE" in (j.get("locations") or [])
                desc = " ".join(html_to_text(j.get(k) or "") for k in ("description", "requirementsSection", "benefitsSection"))
                out.append(job(url=url, company=(j.get("company") or {}).get("title"), title=j.get("title"),
                               source="workable_search", location=("Remote: " if remote else "") + ", ".join(locs[:6]),
                               description=desc, posted_at=parse_date(j.get("created")), remote=remote))
            token = data.get("nextPageToken")
            if not token or not data.get("jobs"):
                break
    return out, complete


def vuejobs(want):
    return _rss_board("vuejobs", "https://vuejobs.com/feed", want)


def cryptocurrencyjobs(want):
    return _rss_board("cryptocurrencyjobs", "https://cryptocurrencyjobs.co/index.xml", want)


def golangprojects(want):
    return _rss_board("golangprojects", "https://www.golangprojects.com/rss.xml", want)


def pythonorg(want):
    return _rss_board("pythonorg", "https://www.python.org/jobs/feed/rss/", want)


def authenticjobs(want):
    return _rss_board("authenticjobs", "https://authenticjobs.com/feed/", want)


def devitjobs(want):
    return _rss_board("devitjobs", "https://devitjobs.com/rss", want)


# vuejobs / pythonorg / golangprojects отключены 2026-12-20: в RSS нет компании и места, всё подписано как Remote
BOARDS = {"workable_search": workable_search, "cryptocurrencyjobs": cryptocurrencyjobs,
          "workingnomads": workingnomads, "arbeitnow": arbeitnow, "hn_jobs": hn_jobs, "landing": landing,
          "nofluff": nofluff, "jobspresso": jobspresso, "nodesk": nodesk, "remotefirstjobs": remotefirstjobs,
"himalayas": himalayas, "remoteok": remoteok, "jobicy": jobicy, "wwr": wwr,
          "euremotejobs": euremotejobs}

from jobradar.sources.apis import careerjet, jooble  # noqa: E402  (без ключа в .env возвращают [])

BOARDS.update({"jooble": jooble, "careerjet": careerjet})
from jobradar.sources.djinni_mcp import djinni_jobs  # noqa: E402  (без подключения Djinni возвращает [])

BOARDS["djinni"] = djinni_jobs
BOARDS["dou"] = dou
BOARDS["realworkfromanywhere"] = realworkfromanywhere
from jobradar.sources.community import n8n_jobs, vibehackers  # noqa: E402

BOARDS.update({"n8n_jobs": n8n_jobs, "vibehackers": vibehackers})

try:  # Indeed/JobSpy: условия Indeed запрещают скрейпинг, поэтому только по явному "enable_jobspy": true в settings.json
    if load_settings().get("enable_jobspy"):
        from jobradar.sources.jobspy_src import jobspy_jobs  # noqa: E402  (нужен python-jobspy)

        BOARDS["jobspy"] = jobspy_jobs
except Exception:  # настройки не прочитались: источник остаётся выключенным
    pass

from jobradar.sources.scrapebadger import scrapebadger_google  # noqa: E402  (платный; без SCRAPEBADGER_API_KEY молчит)

BOARDS["scrapebadger_google"] = scrapebadger_google
