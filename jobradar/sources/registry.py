"""Доски компаний на ATS: свои списки + открытый реестр career-ops (46 тысяч компаний).
Данные реестра: Santiago Fernández de Valderrama и участники career-ops, лицензия CC BY 4.0.

Состояние каждой доски лежит в таблице boards. Как часто проверяем:
  hot     на доске недавно была вакансия с подходящим местом (или компания из своего списка): каждый час
  normal  вакансии есть, но не наши: раз в день
  empty   подходящих названий нет: раз в 3 дня
  dead    доски нет (404): через 10 дней, потом раз в месяц
Доска, до которой не дошла очередь, остаётся просроченной и идёт первой в следующий раз: пропусков нет."""
import concurrent.futures as cf
import glob
import json
import logging
import random
import re
import threading
import time
from pathlib import Path

from jobradar import db
from jobradar.config import load_settings
from jobradar.config import DATA
from jobradar.util import NO_NETWORK, STOP, atomic_write_text, bind_cancel

log = logging.getLogger(__name__)
BOARDS_FILE = DATA / "registry_boards.tsv"   # ats<TAB>slug
SUPPORTED = ("greenhouse", "lever", "ashby", "workable", "smartrecruiters", "recruitee", "breezy", "personio", "teamtailor", "pinpoint", "join", "jazzhr", "workday")
# порядок внутри одного срока: сначала ATS, где форма отправляется автоматически
WITH_FORM = ("greenhouse", "ashby", "lever", "lever_eu", "workable", "recruitee", "breezy", "personio", "teamtailor", "bamboohr", "smartrecruiters", "jazzhr", "join")

DAY = 86400
INTERVAL = {"hot": DAY / 24,  # горячие каждый час (было 19 ч): джуновские вакансии уходят за сутки, а 700 запросов с ETag почти бесплатны
             "normal": DAY, "empty": 3 * DAY}
HOT_KEEP = 21 * DAY          # сколько доска остаётся «горячей» после последней подходящей вакансии
DEAD_STEPS = (10 * DAY, 30 * DAY)
ERROR_STEPS = (3 * 3600, 12 * 3600, DAY, 3 * DAY)


def build(src: Path) -> int:
    """Собрать компактный список из папки career-ops/employers/boards. Порядок перемешан, но постоянен."""
    pairs = set()
    for f in glob.glob(str(Path(src) / "*" / "*.ndjson")):
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                j = json.loads(line)
                ats, slug = j.get("ats"), str(j.get("board") or "").strip()
                if ats == "workday":  # реестр: tenant/wd1/Site, у нас: tenant.wd1/Site
                    part = slug.split("/")
                    if len(part) != 3 or j.get("workday_host", "jobs") != "jobs":
                        continue
                    slug = f"{part[0]}.{part[1]}/{part[2]}"
                if ats == "lever" and j.get("region") == "eu":
                    ats = "lever_eu"
                if slug and "\t" not in slug and (ats in SUPPORTED or ats == "lever_eu"):
                    pairs.add((ats, slug))
    out = sorted(pairs)
    random.Random(1).shuffle(out)
    atomic_write_text(BOARDS_FILE, "".join(f"{a}\t{s}\n" for a, s in out))
    return len(out)


def sync(own=None) -> int:
    """Внести в таблицу новые компании из своих списков и реестра. Уже известные не трогает."""
    from jobradar.sources import company_list
    own = company_list() if own is None else own
    with db.db() as con:
        before = con.total_changes
        con.executemany("INSERT INTO boards(ats,slug,origin) VALUES(?,?,'own') ON CONFLICT(ats,slug) DO UPDATE SET origin='own' "
                        "WHERE origin<>'own'", own)
        if BOARDS_FILE.exists():
            rows = [l.split("\t", 1) for l in BOARDS_FILE.read_text(encoding="utf-8").splitlines() if "\t" in l]
            if con.execute("SELECT COUNT(*) FROM boards WHERE origin='registry'").fetchone()[0] < len(rows) - len(own):
                con.executemany("INSERT OR IGNORE INTO boards(ats,slug) VALUES(?,?)", rows)
        return con.total_changes - before


def _wanted() -> str:
    """Условие SQL: свои компании всегда, из общего реестра всё, кроме систем из skip_ats."""
    skip = ",".join(f"'{a}'" for a in load_settings().get("skip_ats") or [] if re.fullmatch(r"[a-z_]+", str(a)))
    return f"(origin='own' OR ats NOT IN ({skip}))" if skip else "1=1"


def due(limit: int | None = None, now: float | None = None, kinds=None, stale: float | None = None) -> list[dict]:
    """Просроченные доски: горячие, потом ни разу не проверенные, потом самые давние. Внутри срока сначала ATS с автоформой.
    stale: человек нажал поиск и готов ждать, берём и те компании с вакансиями, что читались больше stale секунд назад."""
    now = now or time.time()
    form = ",".join(f"'{a}'" for a in WITH_FORM)
    early = f" OR (tier IN ('hot','normal') AND fails=0 AND last_check<={now - stale:.0f})" if stale else ""
    q = (f"SELECT ats, slug, tier, etag, last_match, fails, origin FROM boards WHERE (next_check<=?{early}) AND {_wanted()} "
         f"ORDER BY CASE WHEN tier='hot' THEN 0 WHEN origin='own' THEN 1 WHEN ats IN ({form}) THEN 2 ELSE 3 END, next_check LIMIT ?")
    with db.db() as con:
        return [dict(r) for r in con.execute(q, (now, limit or -1)) if not kinds or r["ats"] in kinds]


def _interleave(rows: list[dict]) -> list[dict]:
    """Чередуем ATS, чтобы один медленный хост не занимал все потоки."""
    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(r["ats"], []).append(r)
    total = {a: len(g) for a, g in groups.items()}
    keyed = [((i + 0.5) / total[a], r) for a, g in groups.items() for i, r in enumerate(g)]
    return [r for _, r in sorted(keyed, key=lambda x: x[0])]


def next_state(row: dict, *, found: int = 0, matched: bool = False, status: int | None = None, error: str | None = None,
               unchanged: bool = False, now: float | None = None) -> dict:
    """Чистая функция: новое состояние доски после проверки."""
    now = now or time.time()
    jitter = 1 + random.uniform(-0.08, 0.08)
    if error is not None:
        fails = (row.get("fails") or 0) + 1
        if status in (404, 410):
            return {"tier": "dead", "fails": fails, "last_check": now, "next_check": now + DEAD_STEPS[min(fails, len(DEAD_STEPS)) - 1] * jitter, "error": error}
        return {"tier": row["tier"], "fails": fails, "last_check": now, "next_check": now + ERROR_STEPS[min(fails, len(ERROR_STEPS)) - 1] * jitter, "error": error}
    last = now if matched else row.get("last_match")
    if last and now - last < HOT_KEEP:
        tier = "hot"
    elif unchanged and row["tier"] in ("normal", "empty"):
        tier = row["tier"]
    else:
        tier = "normal" if found else "empty"
    out = {"tier": tier, "fails": 0, "last_check": now, "last_ok": now, "last_match": last, "next_check": now + INTERVAL[tier] * jitter, "error": None}
    if not unchanged:
        out["found"] = found
    return out


def _save(updates: list[tuple[dict, dict]]) -> None:
    if not updates:
        return
    with db.db() as con:
        for row, st in updates:
            cols = ", ".join(f"{k}=?" for k in st)
            con.execute(f"UPDATE boards SET {cols} WHERE ats=? AND slug=?", (*st.values(), row["ats"], row["slug"]))


def _matches(jobs) -> bool:
    from jobradar.filter import location_ok
    return any(location_ok(j.get("location", ""), j.get("description", ""), j.get("remote"), True)[0] for j in jobs)


class _Etag:
    """ETag прошлой проверки для throttle.etag_for."""
    def __init__(self, etag):
        self.etag = etag

    def get_etag(self, _name):
        from jobradar.sources.throttle import FILTER_VERSION
        v, _, e = (self.etag or "").partition("|")
        return e if e and v == FILTER_VERSION else None


def crawl(want, on_batch=None, progress=None, deadline_s: float = 240, workers: int = 64, limit: int | None = None, kinds=None, stop=lambda: False,
          stale: float | None = None) -> dict:
    """Проверить просроченные доски, сколько успеем за deadline_s."""
    from jobradar.sources import FETCHERS, throttle
    batch = _interleave([r for r in due(limit, kinds=kinds, stale=stale) if r["ats"] in FETCHERS])
    st = {"asked": len(batch), "answered": 0, "unchanged": 0, "with_jobs": 0, "jobs": 0, "failed": 0, "offline": 0, "dead": 0, "per_ats": {}, "links": []}
    if not batch:
        return st
    cancel, t0 = threading.Event(), time.time()

    def run(row):
        if cancel.is_set():
            return None
        bind_cancel(cancel)
        throttle.bind_run(_Etag(row["etag"]))
        try:
            with throttle.task_slot(f"{row['ats']}:{row['slug']}"):
                if cancel.is_set():
                    return None
                return FETCHERS[row["ats"]](row["slug"], want)
        finally:
            throttle.bind_run(None)

    ex = cf.ThreadPoolExecutor(max_workers=workers)
    futs = {ex.submit(run, r): r for r in batch}
    pending, updates, done = set(futs), [], 0
    try:
        while pending and time.time() - t0 < deadline_s and not STOP.is_set() and not stop():
            ready, pending = cf.wait(pending, timeout=1, return_when=cf.FIRST_COMPLETED)
            for f in ready:
                row = futs[f]
                done += 1
                try:
                    res = f.result()
                except Exception as e:
                    code = getattr(e, "status", None)
                    st["dead" if code in (404, 410) else "failed"] += 1
                    st["offline"] += bool(NO_NETWORK.search(str(e)))
                    updates.append((row, next_state(row, status=code, error=str(e)[:160])))
                    continue
                if res is None:
                    continue
                st["answered"] += 1
                if getattr(res, "cooldown", None):
                    updates.append((row, {"next_check": max(time.time() + 3600, getattr(res, "cooldown_until", 0) or 0)}))
                    continue
                if getattr(res, "not_modified", False):
                    st["unchanged"] += 1
                    updates.append((row, next_state(row, unchanged=True)))
                    continue
                if res:
                    st["with_jobs"] += 1
                    st["jobs"] += len(res)
                    st["per_ats"][row["ats"]] = st["per_ats"].get(row["ats"], 0) + len(res)
                    if on_batch:
                        try:
                            on_batch(list(res))
                        except Exception as e:  # вакансии не сохранились: доску проверим снова скоро
                            log.warning("registry on_batch: %s", e)
                            updates.append((row, next_state(row, error=f"не сохранено: {e}"[:160])))
                            continue
                s = next_state(row, found=len(res), matched=_matches(res))
                if getattr(res, "etag", None):
                    s["etag"] = f"{throttle.FILTER_VERSION}|{res.etag}"
                updates.append((row, s))
            if len(updates) >= 100:
                _save(updates)
                updates = []
            if progress:
                progress(f"Проверяю компании: {min(int(time.time() - t0), int(deadline_s))} из {int(deadline_s)} с, проверено {done}")
    finally:
        cancel.set()
        ex.shutdown(wait=False, cancel_futures=True)
        _save(updates)
    st["seconds"] = round(time.time() - t0)
    st["left"] = len(batch) - done
    return st


def coverage() -> dict:
    """Для панели: сколько компаний всего, проверено за 3 дня, горячих, мёртвых."""
    now = time.time()
    with db.db() as con:
        r = con.execute("SELECT COUNT(*) total, SUM(last_check>=?) fresh, SUM(tier='hot') hot, SUM(tier='dead') dead, SUM(next_check<=?) due FROM boards WHERE " + _wanted(),
                        (now - 3 * DAY, now)).fetchone()
    return {k: r[k] or 0 for k in r.keys()}
