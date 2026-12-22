"""Поиск новых слагов ATS (Greenhouse, Lever, Ashby, Recruitee, Breezy, BambooHR, SmartRecruiters, Teamtailor,
Personio) через индекс Common Crawl. Редко, мелкими порциями, с памятью. Аналог discover.py (там Workday).

Порция за вызов: до PAGES_PER_SLICE страниц индекса (по одной, пауза CC_GAP_S, цели чередуются по кругу), затем
проверка до PROBES_PER_SLICE ещё не проверенных слагов одним лёгким запросом (fetchers.ats.PROBES).
При 504/429 от Common Crawl порция останавливается, страница запоминается, повтор не раньше RETRY_HOURS часов.
Состояние: data/discover_ats_state.json. Живые слаги (>0 вакансий) дописываются в companies_discovered.yaml.
Перед первой записью делается копия data/companies_discovered_backup_ats.yaml.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import threading
import time
from urllib.parse import unquote

from jobradar.config import DATA, COMPANIES_PATH, load_yaml, update_yaml
from jobradar.util import HttpError, atomic_write_text, get_json, http_get

log = logging.getLogger("jobradar.sources.discover_ats")
STATE = DATA / "discover_ats_state.json"
DISCOVERED = COMPANIES_PATH.parent / "companies_discovered.yaml"
BACKUP = DATA / "companies_discovered_backup_ats.yaml"
CC = "https://index.commoncrawl.org"
PAGES_PER_SLICE = 3
PROBES_PER_SLICE = 60
CC_GAP_S = 3.0
PROBE_GAP_S = 0.4
RETRY_HOURS = 3
MAX_PAGE_FAILS = 3  # столько неудач подряд на одной странице (с паузой 3 ч), и страница пропускается
REPEAT_DAYS = 30

# (ats, url для CDX, matchType). Страницы индекса идут по urlkey, поэтому обход детерминирован.
TARGETS = [
    ("greenhouse", "boards.greenhouse.io/", "prefix"),
    ("greenhouse", "job-boards.greenhouse.io/", "prefix"),
    ("greenhouse", "job-boards.eu.greenhouse.io/", "prefix"),
    ("lever", "jobs.lever.co/", "prefix"),
    ("lever_eu", "jobs.eu.lever.co/", "prefix"),
    ("ashby", "jobs.ashbyhq.com/", "prefix"),
    ("recruitee", "recruitee.com", "domain"),
    ("breezy", "breezy.hr", "domain"),
    ("bamboohr", "bamboohr.com", "domain"),
    ("smartrecruiters", "jobs.smartrecruiters.com/", "prefix"),
    ("smartrecruiters", "careers.smartrecruiters.com/", "prefix"),
    ("teamtailor", "teamtailor.com", "domain"),
    ("personio", "jobs.personio.de", "domain"),
    ("personio", "jobs.personio.com", "domain"),
]

_SLUG = r"([A-Za-z0-9][A-Za-z0-9_.%-]{0,60})"
ATS_URL = [
    ("greenhouse", re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board(?:/js)?\?for=)?" + _SLUG, re.I)),
    ("lever_eu", re.compile(r"jobs\.eu\.lever\.co/" + _SLUG, re.I)),
    ("lever", re.compile(r"jobs\.lever\.co/" + _SLUG, re.I)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/" + _SLUG, re.I)),
    ("smartrecruiters", re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/" + _SLUG, re.I)),
    ("recruitee", re.compile(r"https?://([a-z0-9][a-z0-9-]{0,60})\.recruitee\.com", re.I)),
    ("breezy", re.compile(r"https?://([a-z0-9][a-z0-9-]{0,60})\.breezy\.hr", re.I)),
    ("bamboohr", re.compile(r"https?://([a-z0-9][a-z0-9-]{0,60})\.bamboohr\.com/(?:careers|jobs|hr/jobs)", re.I)),
    ("teamtailor", re.compile(r"https?://([a-z0-9][a-z0-9-]{0,60})\.teamtailor\.com", re.I)),
    ("personio", re.compile(r"https?://([a-z0-9][a-z0-9-]{0,60})\.jobs\.personio\.(?:de|com)", re.I)),
]
# Служебные «слаги», это не компании
RESERVED = {
    "embed", "api", "jobs", "www", "app", "apps", "static", "assets", "cdn", "blog", "help", "support", "docs", "status",
    "careers", "career", "login", "signin", "signup", "auth", "robots.txt", "favicon.ico", "sitemap.xml", "widget",
    "developers", "developer", "marketplace", "partners", "mail", "email", "admin", "dashboard", "demo", "test", "staging",
    "sandbox", "import", "oauth", "public", "v1", "v2", "company", "companies", "users", "user", "account", "accounts",
    "postings", "posting", "job", "board", "boards", "search", "legal", "privacy", "terms", "about", "pricing", "go",
    "resources", "learn", "community", "news", "press", "store", "shop", "webhooks", "integrations", "connect",
    "customers", "customer", "feedback", "events", "en", "de", "fr", "es", "nl", "sv", "pt", "it", "ua", "uk",
}


def _load() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(s: dict) -> None:
    atomic_write_text(STATE, json.dumps(s, ensure_ascii=False))


def _latest_collection() -> str:
    return get_json(f"{CC}/collinfo.json", timeout=30, retries=1)[0]["id"]


def _clean(ats: str, raw: str) -> str | None:
    slug = unquote(raw).strip().strip(".-_")
    if len(slug) < 2 or len(slug) > 60 or slug.lower() in RESERVED or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", slug):
        return None
    if ats in ("greenhouse", "lever", "lever_eu", "recruitee", "breezy", "bamboohr", "teamtailor", "personio"):
        slug = slug.lower()  # Ashby и SmartRecruiters чувствительны к регистру в URL: оставляем как есть
    return slug


def extract_slugs(urls) -> dict[str, set[str]]:
    """Список URL (строки или JSON-строки CDX с полем url) -> {ats: {slug}}. Регистр схлопывается там, где он не важен."""
    out: dict[str, dict[str, str]] = {}
    for u in urls:
        if isinstance(u, str) and u.startswith("{"):
            try:
                u = json.loads(u)["url"]
            except Exception:
                continue
        for ats, rx in ATS_URL:
            m = rx.search(u or "")
            if not m:
                continue
            slug = _clean(ats, m.group(1))
            if slug:
                out.setdefault(ats, {}).setdefault(slug.lower(), slug)
            break  # lever_eu стоит раньше lever, первая подошедшая выигрывает
    return {a: set(d.values()) for a, d in out.items()}


def _existing() -> dict[str, set[str]]:
    """Все слаги, которые уже есть в companies.yaml и companies_discovered.yaml (в нижнем регистре)."""
    have: dict[str, set[str]] = {}
    for path in (COMPANIES_PATH, DISCOVERED):
        try:
            data = load_yaml(path, {}) or {}
            items = data.items()
        except Exception as e:  # битый/пустой YAML: пропускаем файл
            log.warning("YAML %s не читается: %s", path.name, e)
            continue
        for ats, block in items:
            groups = block.values() if isinstance(block, dict) else [block]
            for g in groups:
                for slug in g or []:
                    have.setdefault(ats, set()).add(str(slug).strip().lower())
    return have


def _remember(found: dict[str, list[str]]) -> int:
    """Дописать живые слаги в companies_discovered.yaml без дублей. Возвращает число реально добавленных."""
    if not found:
        return 0
    if DISCOVERED.exists() and not BACKUP.exists():
        shutil.copy2(DISCOVERED, BACKUP)
    have = _existing()
    counter = {"added": 0}

    def add(data):
        for ats, slugs in found.items():
            cur = data.setdefault(ats, [])
            seen = have.get(ats, set()) | {str(x).lower() for x in cur}
            for slug in slugs:
                if slug.lower() not in seen:
                    cur.append(slug)
                    seen.add(slug.lower())
                    counter["added"] += 1
    try:
        update_yaml(DISCOVERED, add)
    except Exception as e:  # файл битый: не затираем, порция пропустит запись
        log.warning("companies_discovered.yaml не обновлён: %s", e)
        return 0
    return counter["added"]


def _harvest_local() -> dict[str, set[str]]:
    """Слаги из ссылок и описаний, уже лежащих в базе вакансий: без единого запроса в сеть."""
    try:
        from jobradar import db
        urls = []
        with db.db() as con:
            for r in con.execute("SELECT url, apply_url FROM jobs"):
                urls += [x for x in r if x]
        return extract_slugs(urls)
    except Exception:
        return {}


def _merge(a: dict[str, list], b: dict[str, set]) -> dict[str, list]:
    for ats, slugs in b.items():
        cur = a.setdefault(ats, [])
        seen = {x.lower() for x in cur}
        for sl in sorted(slugs):
            if sl.lower() not in seen:
                cur.append(sl)
                seen.add(sl.lower())
    return a


def _key(t) -> str:
    return f"{t[0]}|{t[1]}"


def _probe(ats: str, slug: str) -> tuple[str, int]:
    """('ok', n) | ('dead', 0) | ('retry', 0): временная ошибка, слаг не помечаем проверенным."""
    from jobradar.sources.ats import PROBES
    fn = PROBES.get(ats)
    if not fn:
        return "dead", 0
    try:
        return "ok", int(fn(slug))
    except HttpError as e:
        code = getattr(e, "code", None) or getattr(e, "status", None)
        if code is None:
            m = re.search(r"\b(\d{3})\b", str(e))
            code = int(m.group(1)) if m else 0
        return ("retry", 0) if code in (0, 408, 429) or code >= 500 else ("dead", 0)
    except Exception:
        return "dead", 0  # нечитаемый ответ: считаем неживым


_RUN = threading.Lock()  # две порции одновременно не идут: вторая тихо выходит


def discover_ats_slice(force: bool = False) -> dict:
    """Одна порция. Возвращает {'phase','pages','found','probed','alive','added','errors',...}.
    Если порция уже идёт (другой поток), тихо выходит с {'phase': 'idle'}."""
    if not _RUN.acquire(blocking=False):
        return {"phase": "idle"}
    try:
        return _discover_ats_slice(force)
    finally:
        _RUN.release()


def _discover_ats_slice(force: bool) -> dict:
    s = _load()
    now = time.time()
    if s.get("done_at") and not force and now - s["done_at"] < REPEAT_DAYS * 86400:
        return {"phase": "idle"}
    if s.get("done_at"):  # новый круг: известное не проверяем заново
        s = {"known": s.get("known", []), "slugs": {}}
    s.setdefault("slugs", {})
    s.setdefault("known", [])
    s.setdefault("targets", {})
    s.setdefault("cursor", 0)
    res = {"phase": "", "pages": 0, "probed": 0, "alive": 0, "added": 0, "errors": []}
    s["slugs"] = _merge(s["slugs"], _harvest_local())
    cc_blocked = s.get("retry_after", 0) > now and not force
    if cc_blocked:
        res["cc_wait_min"] = round((s["retry_after"] - now) / 60)
    else:
        if "collection" not in s:
            try:
                s["collection"] = _latest_collection()
            except Exception as e:
                res["errors"].append(f"collinfo: {str(e)[:80]}")
                s["retry_after"] = now + RETRY_HOURS * 3600
        # 1) страницы индекса: одна за раз, цели по кругу
        fetched = 0
        stop = "collection" not in s
        while not stop and fetched < PAGES_PER_SLICE:
            live = [t for t in TARGETS if not s["targets"].get(_key(t), {}).get("done")]
            if not live:
                break
            t = live[s["cursor"] % len(live)]
            ts = s["targets"].setdefault(_key(t), {"page": 0})
            base = (f"{CC}/{s['collection']}-index?url={t[1]}&matchType={t[2]}&output=json&fl=url"
                    "")
            try:
                if "pages" not in ts:
                    ts["pages"] = int(get_json(base + "&showNumPages=true", timeout=60, retries=0)["pages"])
                    time.sleep(CC_GAP_S)
                if ts["page"] >= ts["pages"]:
                    ts["done"] = True
                    continue
                body = http_get(f"{base}&page={ts['page']}", timeout=120, retries=0).decode("utf-8", "replace")
            except Exception as e:
                msg = f"{t[1]} page={ts.get('page')}: {str(e)[:80]}"
                log.warning("CC %s", msg)
                res["errors"].append(msg)
                s["retry_after"] = now + RETRY_HOURS * 3600  # 504/429: стоп, повтор через 3 часа
                ts["fails"] = ts.get("fails", 0) + 1
                if ts["fails"] >= MAX_PAGE_FAILS:  # «больная» страница индекса: пропускаем, чтобы не застрять навсегда
                    ts.setdefault("skipped", []).append(ts["page"])
                    ts["page"] += 1
                    ts["fails"] = 0
                    if ts["page"] >= ts["pages"]:
                        ts["done"] = True
                stop = True
                break
            s["slugs"] = _merge(s["slugs"], extract_slugs(body.splitlines()))
            ts["page"] += 1
            if ts["page"] >= ts["pages"]:
                ts["done"] = True
            ts["fails"] = 0
            s["cursor"] += 1
            fetched += 1
            res["pages"] += 1
            time.sleep(CC_GAP_S)
    # 2) проверка порции найденных
    have = _existing()
    known = set(s["known"])
    todo = []
    for ats, slugs in s["slugs"].items():
        for slug in slugs:
            k = f"{ats}/{slug.lower()}"
            if k not in known and slug.lower() not in have.get(ats, set()):
                todo.append((ats, slug))
    # уже имеющиеся в списках не проверяем, но помечаем известными
    for ats, slugs in s["slugs"].items():
        for slug in slugs:
            if slug.lower() in have.get(ats, set()):
                known.add(f"{ats}/{slug.lower()}")
    alive: dict[str, list[str]] = {}
    for ats, slug in todo[:PROBES_PER_SLICE]:
        st, n = _probe(ats, slug)
        if st == "retry":
            res["errors"].append(f"probe {ats}/{slug}: временная ошибка, остановка проверки")
            break
        known.add(f"{ats}/{slug.lower()}")
        res["probed"] += 1
        if st == "ok" and n > 0:
            alive.setdefault(ats, []).append(slug)
            res["alive"] += 1
        time.sleep(PROBE_GAP_S)
    res["added"] = _remember(alive)
    s["known"] = sorted(known)
    res["found"] = {a: len(v) for a, v in sorted(s["slugs"].items())}
    res["found_total"] = sum(res["found"].values())
    res["alive_by_ats"] = {a: len(v) for a, v in alive.items()}
    pending = sum(1 for ats, slugs in s["slugs"].items() for sl in slugs if f"{ats}/{sl.lower()}" not in known)
    res["pending"] = pending
    all_done = all(s["targets"].get(_key(t), {}).get("done") for t in TARGETS)
    if all_done and not pending:
        s["done_at"] = now
        res["phase"] = "done"
    else:
        res["phase"] = "cc_wait" if (s.get("retry_after", 0) > now) else ("pages" if not all_done else "probe")
    _save(s)
    return res


# ---------- разовый импорт из открытых наборов данных на GitHub ----------

def import_lists(ats: str, slugs, probe: bool = True, limit: int = 60) -> dict:
    """Разовый импорт списка слагов (из файла, лицензия которого проверена вручную). Проверка так же лёгкая."""
    have = _existing().get(ats, set())
    cand = []
    seen = set()
    for raw in slugs:
        sl = _clean(ats, str(raw))
        if sl and sl.lower() not in have and sl.lower() not in seen:
            seen.add(sl.lower())
            cand.append(sl)
    alive = []
    probed = 0
    for sl in cand[:limit]:
        if probe:
            st, n = _probe(ats, sl)
            probed += 1
            if st == "ok" and n > 0:
                alive.append(sl)
            time.sleep(PROBE_GAP_S)
        else:
            alive.append(sl)
    return {"candidates": len(cand), "probed": probed, "alive": len(alive), "added": _remember({ats: alive})}


OPEN_JOBS_DATA = "https://raw.githubusercontent.com/ConorsCode/open-jobs-data/main/companies.json"  # лицензия MIT (LICENSE проверен 2026-12-20)
_PLATFORM = {"greenhouse": "greenhouse", "lever": "lever", "ashby": "ashby", "recruitee": "recruitee", "breezy": "breezy",
             "bamboohr": "bamboohr", "smartrecruiters": "smartrecruiters", "teamtailor": "teamtailor", "personio": "personio"}


def import_open_jobs_data(limit: int = PROBES_PER_SLICE, fetch=get_json) -> dict:
    """Разовый импорт слагов из ConorsCode/open-jobs-data (MIT, публичный список компаний на ATS). До `limit` проверок за вызов."""
    rows = fetch(OPEN_JOBS_DATA, timeout=30, retries=1)
    by: dict[str, list[str]] = {}
    for r in rows:
        ats = _PLATFORM.get(str(r.get("platform", "")).lower())
        if ats and r.get("slug"):
            by.setdefault(ats, []).append(str(r["slug"]))
    st = _load()
    known = set(st.get("known", []))
    have = _existing()
    alive: dict[str, list[str]] = {}
    res = {"in_file": sum(len(v) for v in by.values()), "probed": 0, "alive": 0, "added": 0}
    for ats, slugs in by.items():
        for raw in slugs:
            sl = _clean(ats, raw)
            if not sl or sl.lower() in have.get(ats, set()) or f"{ats}/{sl.lower()}" in known:
                continue
            if res["probed"] >= limit:
                break
            status, n = _probe(ats, sl)
            if status == "retry":
                continue
            known.add(f"{ats}/{sl.lower()}")
            res["probed"] += 1
            if status == "ok" and n > 0:
                alive.setdefault(ats, []).append(sl)
                res["alive"] += 1
            time.sleep(PROBE_GAP_S)
    res["added"] = _remember(alive)
    st["known"] = sorted(known)
    _save(st)
    return res
