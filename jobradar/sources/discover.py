"""Поиск новых компаний на Workday через индекс Common Crawl. Редко, мелкими порциями, с памятью.

Порция за вызов: до PAGES_PER_SLICE страниц индекса (пауза CC_GAP_S между запросами), затем проверка до
PROBES_PER_SLICE найденных тенантов одним лёгким запросом. Состояние в data/discover_state.json: прогон
можно прерывать в любой момент. Когда индекс пройден, следующий круг не раньше чем через REPEAT_DAYS.
Живые сайты (есть вакансии) дописываются в companies_discovered.yaml (ключ workday).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time

from jobradar.config import DATA, update_yaml, COMPANIES_PATH
from jobradar.sources import workday as wd
from jobradar.util import HttpError, atomic_write_text, get_json, http_get

log = logging.getLogger("jobradar.sources.discover")
STATE = DATA / "discover_state.json"
DISCOVERED = COMPANIES_PATH.parent / "companies_discovered.yaml"
CC = "https://index.commoncrawl.org"
PAGES_PER_SLICE = 3
PROBES_PER_SLICE = 60
CC_GAP_S = 3.0
REPEAT_DAYS = 14

_URL = re.compile(r"https?://([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Za-z]{2}/)?([^/?#\s]+)", re.I)
PROBE_FAILS_MAX = 3  # тенант, который 3 раза подряд не ответил (таймаут/5xx), считаем проверенным (не вечный цикл)
_RUN = threading.Lock()  # две порции одновременно не идут: вторая тихо выходит
_SKIP_SITES = {"wday", "assets", "favicon.ico", "robots.txt", "login", "fonts", "static"}


def _load() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(s: dict) -> None:
    atomic_write_text(STATE, json.dumps(s, ensure_ascii=False))


def _latest_collection() -> str:
    info = get_json(f"{CC}/collinfo.json", timeout=30, retries=1)
    return info[0]["id"]


def extract_slugs(lines) -> set[str]:
    out = set()
    for ln in lines:
        try:
            u = json.loads(ln)["url"]
        except Exception:
            continue
        m = _URL.match(u)
        if m and m[3].lower() not in _SKIP_SITES and not re.fullmatch(r"[a-z]{2}-[A-Za-z]{2}", m[3]):
            out.add(f"{m[1].lower()}.{m[2].lower()}/{m[3]}")
    seen, uniq = set(), set()
    for x in sorted(out):  # «Search» и «search» — один сайт
        if x.lower() not in seen:
            seen.add(x.lower())
            uniq.add(x)
    return uniq


def _remember(slugs: list[str]) -> None:
    def add(data):
        cur = data.setdefault("workday", [])
        for s in slugs:
            if s not in cur:
                cur.append(s)
    update_yaml(DISCOVERED, add)


def _fail(s: dict, fails: dict, slug: str, res: dict) -> None:
    fails[slug] = fails.get(slug, 0) + 1
    if fails[slug] >= PROBE_FAILS_MAX:
        s["known"].append(slug)
        fails.pop(slug, None)
        res["probed"] += 1


def _harvest_local(s: dict) -> dict:
    """Тенанты Workday из ссылок и описаний, которые уже лежат в базе."""
    from jobradar import db
    lines = []
    try:
        with db.db() as con:
            for r in con.execute("SELECT url, apply_url, description FROM jobs WHERE url LIKE '%myworkdayjobs%' "
                                 "OR apply_url LIKE '%myworkdayjobs%' OR description LIKE '%myworkdayjobs.com%'"):
                lines += [json.dumps({"url": x}) for x in (r[0], r[1]) if x]
                lines += [json.dumps({"url": m}) for m in re.findall(r"https?://[a-z0-9-]+\.wd\d+\.myworkdayjobs\.com/[^\s\"')<]+", r[2] or "")]
    except Exception:
        return {}
    return {"slugs": sorted(set(s.get("slugs", [])) | extract_slugs(lines))}


def discover_slice(force: bool = False) -> dict:
    """Одна порция работы. Возвращает {'phase', 'pages', 'tenants', 'probed', 'added'}.
    Если порция уже идёт (другой поток), тихо выходит с {'phase': 'idle'}."""
    if not _RUN.acquire(blocking=False):
        return {"phase": "idle"}
    try:
        return _discover_slice(force)
    finally:
        _RUN.release()


def _discover_slice(force: bool) -> dict:
    s = _load()
    now = time.time()
    if s.get("done_at") and not force and now - s["done_at"] < REPEAT_DAYS * 86400:
        return {"phase": "idle"}
    if s.get("done_at") and (force or now - s["done_at"] >= REPEAT_DAYS * 86400):
        s = {"known": s.get("known", []), "slugs": []}  # новый круг: известное не проверяем заново
    res = {"phase": "", "pages": 0, "probed": 0, "added": 0}
    s.update(_harvest_local(s))  # ссылки Workday из уже собранных вакансий: без единого запроса в сеть
    if s.get("retry_after", 0) > now and not force:  # Common Crawl недавно отказал: не долбим
        return {"phase": "cc_wait", "retry_in_min": round((s["retry_after"] - now) / 60)}
    s.setdefault("slugs", [])
    s.setdefault("known", [])
    s.setdefault("page", 0)
    if "collection" not in s:
        s["collection"] = _latest_collection()
    # 1) страницы индекса
    base = f"{CC}/{s['collection']}-index?url=myworkdayjobs.com&matchType=domain&output=json&fl=url&filter=!url:robots"
    if "pages" not in s:
        s["pages"] = int(get_json(base + "&showNumPages=true", timeout=60, retries=1)["pages"])
    found = set(s["slugs"])
    for _ in range(PAGES_PER_SLICE):
        if s["page"] >= s["pages"]:
            break
        try:
            body = http_get(f"{base}&page={s['page']}", timeout=90, retries=1).decode("utf-8", "replace")
        except Exception as e:
            log.warning("CC страница %s: %s", s["page"], e)
            res["error"] = str(e)[:100]
            s["retry_after"] = now + 3600 * 3  # CC часто отдаёт 504: пауза 3 часа
            break
        found |= extract_slugs(body.splitlines())
        s["page"] += 1
        res["pages"] += 1
        time.sleep(CC_GAP_S)
    s["slugs"] = sorted(found)
    # 2) проверка порции найденных
    known = set(s["known"])
    todo = [x for x in s["slugs"] if x not in known][:PROBES_PER_SLICE]
    alive = []
    fails = s.setdefault("fails", {})
    for slug in todo:
        try:
            total = wd.probe(slug)
        except wd.Throttled:
            res["throttled"] = True  # Workday просит помедлить: порцию прерываем, тенант НЕ помечаем проверенным
            break
        except HttpError as e:
            if e.status == 404:
                s["known"].append(slug)  # сайта нет: окончательно
                res["probed"] += 1
            elif e.status == 429:
                res["throttled"] = True
                break
            else:
                _fail(s, fails, slug, res)
            continue
        except Exception:  # таймаут, сеть, битый ответ: не знаем, жив ли; даём ещё попытки в следующих порциях
            _fail(s, fails, slug, res)
            continue
        if total > 0:
            alive.append(slug)
        s["known"].append(slug)  # ответ получен: 0 вакансий = мёртвый сайт
        res["probed"] += 1
    if alive:
        _remember(alive)
    res["added"] = len(alive)
    res["tenants"] = len(s["slugs"])
    pending = [x for x in s["slugs"] if x not in set(s["known"])]
    if s["page"] >= s["pages"] and not pending:
        s["done_at"] = now
        res["phase"] = "done"
    else:
        res["phase"] = "pages" if s["page"] < s["pages"] else "probe"
        res["pending"] = len(pending)
    _save(s)
    return res
