"""Прогон: собрать -> отфильтровать -> проверить ИИ -> найти форму -> откликнуться -> прочитать почту -> итог."""
from __future__ import annotations

import concurrent.futures as cf
import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

from jobradar import db, filter as filters, telegram as notify
from jobradar.config import load_env, load_profile, load_settings
from jobradar.filter import scoring
from jobradar.sources import BOARDS, fetch_all, registry, uafriendly
from jobradar.util import check_public_url, NO_NETWORK, STOP, norm_company, now_iso

log = logging.getLogger("jobradar")

# у этих систем нет открытой формы: нужен аккаунт на сайте работодателя
ACCOUNT_ATS = {"workday", "icims", "jobvite", "linkedin", "wellfound", "join"}
# эти сайты не пускают автоматический браузер: подать может только человек
MANUAL_ATS = {"smartrecruiters", "dover"}
FIT_PER_RUN = 80      # сколько вакансий за прогон проверяет ИИ (свежие первыми), остальные ждут следующего
FRESH_FIRST = "(COALESCE(posted_at, found_at) >= datetime('now','-3 days')) DESC"
_FIT_LOCK = threading.Lock()


def _apply_fit(j: dict, r: dict | None, res: dict) -> None:
    """Применить решение ИИ. Условно: только если вакансия всё ещё unchecked (иначе её уже тронул кто-то другой)."""
    if r is None:
        with _FIT_LOCK:
            res["waiting"] += 1
        return
    reasons = json.loads(j.get("score_reasons") or "[]")
    why = r.get("reason", "")
    if r["apply"]:
        reasons.append(f"ИИ: подходит. {why}")
        status, note, ev = "queued", "", ("pass", None)
    elif r.get("maybe"):  # не хватает данных о месте или уровне: решает человек одной кнопкой
        reasons.append(f"ИИ: не уверен. {why}")
        status, note, ev = "link_only", f"ИИ не уверен: {why}"[:300], ("stuck", "ИИ не уверен")
    else:
        status, note, ev = "filtered", f"ИИ: {why or 'не подходит'}"[:300], ("reject", f"ИИ: {why}")
    with db.db() as con:
        cur = con.execute("UPDATE jobs SET score_reasons=?, status=?, status_reason=?, updated_at=? WHERE id=? AND status='unchecked'",
                          (json.dumps(reasons, ensure_ascii=False), status, note, now_iso(), j["id"]))
        if cur.rowcount:
            db.log_event(con, j["id"], "ai_fit", *ev)
    if cur.rowcount:
        with _FIT_LOCK:
            res["checked"] += 1
            res["yes" if r["apply"] else "maybe" if r.get("maybe") else "no"] += 1


def _safe_fit_check(j: dict):
    from jobradar.profile.answerer import fit_check
    if STOP.is_set():
        return None
    try:
        return fit_check(j)
    except Exception as e:
        log.warning("fit_check %s: %s", j.get("id"), e)
        return None


def fit_gate(progress=None, limit: int = FIT_PER_RUN) -> dict:
    """ИИ решает по каждой вакансии, прошедшей правила. ИИ недоступен: вакансия ждёт следующего прогона.
    Свежие (до 3 дней) первыми, потом по баллам."""
    with db.db() as con:
        todo = [dict(r) for r in con.execute(f"SELECT * FROM jobs WHERE status='unchecked' ORDER BY {FRESH_FIRST}, score DESC LIMIT ?", (limit,))]
        for j in todo:
            j["_places"] = db.role_places(con, j["company"], j["title"], j["url"])
    res = {"checked": 0, "yes": 0, "maybe": 0, "no": 0, "waiting": 0}
    with cf.ThreadPoolExecutor(4) as ex:
        futs = {ex.submit(_safe_fit_check, j): j for j in todo}
        for k, f in enumerate(cf.as_completed(futs), 1):
            try:
                _apply_fit(futs[f], f.result(), res)
            except Exception as e:
                log.warning("apply_fit %s: %s", futs[f].get("id"), e)
            if progress:
                progress(f"ИИ проверяет вакансии: {k} из {len(todo)}, подходит {res['yes']}")
    return res


class Ingest:
    """Приём пачек вакансий от сборщиков: дубли, правила, баллы, запись в базу. Потокобезопасен."""

    def __init__(self, s: dict, profile: dict):
        self.s, self.profile, self.lock = s, profile, threading.Lock()
        self.new = self.passed = self.filtered = self.dup = self.seen = 0
        self.links: list[str] = []

    def __call__(self, batch: list[dict]) -> None:
        with self.lock, db.db() as con:
            for j in batch:
                self.seen += 1
                try:
                    self._one(con, j)
                except Exception as e:  # одна кривая вакансия не должна ронять всю пачку
                    log.warning("ingest: %s: %s", (j.get("url") if isinstance(j, dict) else "?"), e)

    def _one(self, con, j: dict) -> None:
        if not j.get("url") or not j.get("title"):
            return
        if db.is_duplicate(con, j["url"], j["company"], j["title"], j):
            self.dup += 1
            return
        if j.get("source") not in ("greenhouse", "lever", "ashby"):
            self.links.append(j.get("apply_url") or "")
        j["role_type"] = filters.role_type(j["title"])
        j["_ua_friendly"] = uafriendly.is_friendly(j["company"])
        j["_places"] = db.role_places(con, j["company"], j["title"], j["url"])
        ok, why = filters.check(j, self.s.get("max_age_days", 30), self.s.get("relaxed_location", True))
        if ok and db.is_blocked(j):
            ok, why = False, "компания в чёрном списке"
        if ok and db.already_applied(con, j["company"], j["title"], j["url"]):
            ok, why = False, "на эту роль уже подано"
        if ok:  # видно станет только после ИИ-проверки «подходит ли пользователю»
            j["score"], j["score_reasons"] = scoring.score(j, self.profile)
            j["status"], j["status_reason"] = "unchecked", ""
        else:
            j["status"], j["status_reason"] = "filtered", why
            j["description"] = (j.get("description") or "")[:3000]  # отсеянным полный текст не нужен: база не пухнет
        if db.insert_job(con, {k: v for k, v in j.items() if not k.startswith("_") and k not in ("seniority_hint", "remote")}):
            self.new += 1
            if ok:
                self.passed += 1
            else:
                self.filtered += 1


def _discover_bg() -> None:
    """Поиск новых компаний: фоном, мелкими порциями."""
    try:
        from jobradar.sources.discover import discover_slice
        discover_slice()
        uafriendly.build()
        uafriendly.resolve_boards()
        from jobradar.sources.discover_ats import discover_ats_slice
        discover_ats_slice()
        from jobradar.sources import anywhereroles
        anywhereroles.harvest()
    except Exception as e:
        log.warning("discover: %s", e)


def recheck_rules(s: dict) -> int:
    """Правила могли поменяться: перепроверить тех, кого ИИ ещё не одобрил."""
    n = 0
    with db.db() as con:
        for r in con.execute("SELECT * FROM jobs WHERE status='unchecked'").fetchall():
            d = dict(r)
            d["_ua_friendly"] = uafriendly.is_friendly(d["company"])
            d["_places"] = db.role_places(con, d["company"], d["title"], d["url"])
            ok, why = filters.check(d, s.get("max_age_days", 30), s.get("relaxed_location", True))
            if not ok:
                db.set_job_status(con, r["id"], "filtered", why)
                n += 1
    return n


def find_forms(progress=None, links: list[str] | None = None) -> dict:
    """Для вакансий с агрегаторов найти настоящую форму работодателя. Не нашлась: убрать из основного списка (no_form)."""
    from jobradar.sources.redirects import unwrap_google
    from jobradar.sources.resolver import harvest_links, resolve_queued
    res = {"found": 0, "new_companies": 0}
    if progress:
        progress("Ищу формы работодателей…")
    for name, fn in (("found", resolve_queued), ("google", lambda: unwrap_google(progress)), ("new_companies", lambda: harvest_links(links or []))):
        if STOP.is_set():
            break
        try:
            res[name] = fn()
        except Exception as e:
            log.warning("%s: %s", name, e)
    try:
        res["himalayas"] = himalayas_forms()
    except Exception as e:
        log.warning("himalayas: %s", e)
    res["no_form"] = settle_forms()
    return res


def himalayas_forms(limit: int = 20) -> int:
    """Вход на Himalayas выполнен: заменить их страницу прямой ссылкой на анкету работодателя."""
    from jobradar import mcp
    from jobradar.sources.manual import detect_ats
    if not mcp.connected("himalayas") or mcp.outdated("himalayas"):
        return 0  # без права на ссылки не дёргаем сервер: в панели написано «переподключи»
    with db.db() as con:
        rows = [dict(r) for r in con.execute("SELECT id, url, apply_url, status FROM jobs WHERE status IN ('queued','no_form','link_only') "
                                             "AND apply_url LIKE '%himalayas.app%' ORDER BY id DESC LIMIT ?", (limit,))]
    found = 0
    for r in rows:
        if STOP.is_set():
            break
        link = mcp.himalayas_apply_url(r["apply_url"])
        if not link:
            continue
        check_public_url(link)
        with db.db() as con:
            con.execute("UPDATE jobs SET apply_url=?, ats=?, updated_at=? WHERE id=?", (link, detect_ats(link), now_iso(), r["id"]))
            if r["status"] != "queued":
                db.set_job_status(con, r["id"], "queued", "нашлась форма работодателя")
        found += 1
    return found


OVER_LIMIT = "в эту компанию уже хватит откликов"


def apply_company_limit() -> int:
    """Убрать из очереди вакансии компаний, куда уже ушло per_company_total откликов. Поднял лимит: они возвращаются."""
    s = load_settings()
    total = int(s.get("per_company_total") or 0)
    n = 0
    with db.db() as con:
        rows = con.execute("SELECT * FROM jobs WHERE status IN ('queued','link_only','review','no_form','captcha','manual_only') "
                           "OR (status='skipped' AND status_reason=?)", (OVER_LIMIT,)).fetchall()
        for r in rows:
            over = bool(total) and db.sent_to_company(con, r, 36500) >= total
            if over and r["status"] != "skipped" and not (r["status_reason"] or "").startswith("добавил ты"):
                db.set_job_status(con, r["id"], "skipped", OVER_LIMIT)
                n += 1
            elif not over and r["status"] == "skipped":
                db.set_job_status(con, r["id"], "queued", "лимит на компанию позволяет")
    return n


SAME_COMPANY_WAITING = 3  # одна компания выкладывает десятки похожих ролей: очередь ими не забиваем


def settle_forms() -> int:
    """Развести одобренные вакансии: есть форма -> очередь; нужен аккаунт или DOU -> к человеку; только агрегатор -> no_form."""
    apply_company_limit()
    n = 0
    dou = "отклик на DOU под твоим аккаунтом"
    with db.db() as con:
        for r in con.execute("SELECT id, company, ats, source, url, apply_url, status, status_reason FROM jobs "
                             "WHERE status IN ('queued','link_only') OR (status='no_form' AND source='dou')").fetchall():
            if r["source"] == "dou" and db.is_aggregator(r["apply_url"] or r["url"]):  # на DOU откликаются там же: это не тупик
                if r["status"] != "link_only":
                    db.set_job_status(con, r["id"], "link_only", dou)
            elif r["ats"] == "djinni":  # отклик на Djinni отправляет только человек: письмо и ответы он видит заранее
                if r["status"] == "queued":
                    db.set_job_status(con, r["id"], "link_only", "Djinni: проверь письмо и отправь")
            elif r["ats"] in db.BY_CONTACT:  # формы нет: пишут по контактам из объявления
                if r["status"] == "queued":
                    db.set_job_status(con, r["id"], "link_only", "напиши по контактам из объявления")
            elif r["ats"] in ACCOUNT_ATS:
                if r["status"] == "queued":
                    db.set_job_status(con, r["id"], "link_only", "нужен аккаунт на сайте работодателя")
            elif r["ats"] in MANUAL_ATS:
                if r["status"] == "queued":
                    db.set_job_status(con, r["id"], "link_only", "сайт не пускает программу: подай сам, это 2 минуты")
            elif "//jobs.workable.com/view/" in (r["apply_url"] or r["url"] or ""):  # анкета прямо на странице: программа заполняет её сама
                waiting = con.execute("SELECT COUNT(*) FROM jobs WHERE company=? AND id<>? AND status IN ('queued','review','link_only')",
                                      (r["company"], r["id"])).fetchone()[0]
                if waiting >= SAME_COMPANY_WAITING:
                    db.set_job_status(con, r["id"], "no_form", "в очереди уже есть роли этой компании, начни с них")
                    n += 1
            elif db.is_aggregator(r["apply_url"] or r["url"]) and not (r["status_reason"] or "").startswith("добавил ты"):
                db.set_job_status(con, r["id"], "no_form", "форма работодателя не найдена, есть только объявление на агрегаторе")
                n += 1
    return n


AGG_EVERY = 30 * 60  # сайты вакансий (агрегаторы) медленные: опрашиваем не чаще раза в полчаса, в основном из фона


FAST_EVERY, FAST_SOURCES = 10 * 60, 3  # лучшие сайты вакансий: отдельно и чаще остальных


def best_sources() -> list[str]:
    """Сайты вакансий, давшие больше всего откликов и подходящих вакансий. Пока истории нет: те, где больше junior."""
    off = load_settings().get("sources") or {}
    with db.db() as con:
        got = dict(con.execute("SELECT source, COUNT(*) FROM jobs WHERE status IN ('submitted','queued','link_only','review','unconfirmed') "
                               "GROUP BY source").fetchall())
    names = [n for n in BOARDS if off.get(n, True)]
    start = ("djinni", "dou", "himalayas")
    return sorted(names, key=lambda n: (-got.get(n, 0), start.index(n) if n in start else len(start)))[:FAST_SOURCES]


def fast_due() -> bool:
    return time.time() - float(db.kv_get("fast_at", 0) or 0) >= FAST_EVERY


def fast_only() -> dict:
    """Частый опрос лучших источников. Отдельно от остальных: в общем заходе они не успевали ответить и пропадали."""
    load_env()
    ingest = Ingest(load_settings(), load_profile())
    db.kv_set("fast_at", time.time())
    best = best_sources()
    only = {**{n: n in best for n in BOARDS}, "hn": False, "ats": False}
    fstats = fetch_all(filters.title_candidate, only, FAST_SOURCES, 240, None, ingest, True)[1]
    return {"sources": best, "new": ingest.new, "passed": ingest.passed, "errors": fstats.get("errors") or {}}


def aggregators_due() -> bool:
    return time.time() - float(db.kv_get("aggregators_at", 0) or 0) >= AGG_EVERY


def gather(progress=None, *, boards_s: float = 240, aggregators: bool = True, force: bool = False, stale: float | None = None) -> dict:
    """Только сбор: доски компаний и (если пора) сайты вакансий. Без ИИ и форм."""
    db.init()
    load_env()  # ключи платных и бесплатных API нужны сборщикам до первого запроса
    s, t0 = load_settings(), time.time()
    ingest = Ingest(s, load_profile())
    want = filters.title_candidate
    registry.sync()
    fstats: dict = {"ok": 0, "errors": {}, "per_source": {}}
    if aggregators:
        db.kv_set("aggregators_at", time.time())  # в начале: параллельный запуск не пойдёт за тем же самым
    if progress:
        progress("Собираю вакансии…")
    with cf.ThreadPoolExecutor(2) as ex:
        a = ex.submit(fetch_all, want, {**s.get("sources", {}), "ats": False}, 24, min(240, max(90, boards_s)), None, ingest, force) if aggregators else None
        b = ex.submit(registry.crawl, want, ingest, progress, boards_s, **({"stale": stale} if stale else {})) if s.get("sources", {}).get("ats", True) else None
        crawl = {}
        if b:
            try:
                crawl = b.result()
            except Exception as e:
                log.exception("crawl")
                crawl = {"error": str(e)[:200]}
        if a:
            if progress and not a.done():
                progress("Дочитываю сайты вакансий…")
            try:
                fstats = a.result()[1]
            except Exception as e:
                log.exception("fetch_all")
                fstats["errors"]["fetch_all"] = str(e)[:200]
    crawl.pop("links", None)
    return {"ingest": ingest, "boards": crawl, "fstats": fstats, "t0": t0}


def check_new(progress=None, links: list[str] | None = None, fit: int = FIT_PER_RUN) -> dict:
    """Проверить собранное: правила, ИИ, формы работодателей."""
    s = load_settings()
    recheck_rules(s)
    verdicts = fit_gate(progress, fit)
    return {"fit": verdicts, "forms": find_forms(progress, links or [])}


def _record_search(g: dict, checked: dict) -> dict:
    ingest, fstats = g["ingest"], g["fstats"]
    stats = {"fetched": ingest.seen, "new": ingest.new, "passed_rules": ingest.passed, "filtered": ingest.filtered, "duplicates": ingest.dup,
             "fit": checked.get("fit"), "forms": checked.get("forms"), "boards": g["boards"], "sources_ok": fstats["ok"],
             "per_source": fstats["per_source"], "errors": fstats["errors"], "seconds": round(time.time() - g["t0"])}
    with db.db() as con:
        con.execute("INSERT INTO runs(kind,started,finished,stats) VALUES('search',?,?,?)",
                    (datetime.fromtimestamp(g["t0"], timezone.utc).isoformat(), now_iso(), json.dumps(stats, ensure_ascii=False)))
    return stats


def collect(progress=None, *, boards_s: float = 240, aggregators: bool = True, force: bool = False, fit: int = FIT_PER_RUN) -> dict:
    """Сбор и проверка без откликов. boards_s: сколько секунд идти по доскам компаний."""
    g = gather(progress, boards_s=boards_s, aggregators=aggregators, force=force)
    return _record_search(g, check_new(progress, g["ingest"].links, fit))


def queue(limit: int = 100) -> list[dict]:
    s = load_settings()
    with db.db() as con:
        rows = con.execute("SELECT * FROM jobs WHERE status='queued' AND score>=? ORDER BY " + FRESH_FIRST + ", score DESC LIMIT ?",
                           (s["score_threshold"], limit)).fetchall()
    return [dict(r) for r in rows]


def select_ready(con, threshold: int, limit: int = 500) -> list[dict]:
    """Заполненные ранее вакансии (review), которые автоотклик вправе взять повторно.
    Не берём: уже поданные, с нажатой кнопкой отправки (неподтверждённые), где нужен ответ человека,
    где не нашлась кнопка отправки / нет подтверждения, и всё, где уже >=2 попыток."""
    rows = con.execute(
        "SELECT j.* FROM jobs j WHERE j.status='review' AND COALESCE(j.score,0) >= ? "
        "AND COALESCE(j.status_reason,'') NOT LIKE '%нужен ответ%' "
        "AND COALESCE(j.status_reason,'') NOT LIKE '%приложи файл%' "
        "AND COALESCE(j.status_reason,'') NOT LIKE '%отправку я не увидел%' "
        "AND COALESCE(j.status_reason,'') NOT LIKE '%кнопка отправки не найдена%' "
        "AND COALESCE(j.status_reason,'') NOT LIKE '%после отправки нет подтверждения%' "
        "AND (SELECT COUNT(*) FROM applications a WHERE a.job_id=j.id) < 2 "
        "AND NOT EXISTS (SELECT 1 FROM applications a WHERE a.job_id=j.id AND a.submitted_at IS NOT NULL) "
        "AND NOT EXISTS (SELECT 1 FROM applications a WHERE a.job_id=j.id AND a.notes LIKE 'submit_clicked_at=%') "
        "ORDER BY j.score DESC LIMIT ?", (threshold, limit)).fetchall()
    return [dict(r) for r in rows]


def reset_stuck_filling(minutes: int = 30) -> int:
    """Вакансии, зависшие в filling дольше N минут (процесс упал): вернуть в review.
    Если по ним уже нажималась кнопка отправки, то в unconfirmed: автоповтора не будет."""
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
    n = 0
    with db.db() as con:
        for r in con.execute("SELECT id FROM jobs WHERE status='filling' AND (updated_at IS NULL OR updated_at < ?)", (cutoff,)).fetchall():
            clicked = con.execute("SELECT 1 FROM applications WHERE job_id=? AND notes LIKE 'submit_clicked_at=%'", (r["id"],)).fetchone()
            if clicked:
                db.set_job_status(con, r["id"], "unconfirmed", "прервано после нажатия отправки: проверь вручную")
            else:
                db.set_job_status(con, r["id"], "review", "прервано, нужен повтор")
            n += 1
    return n


def preview_filters(chosen: dict, sample: int = 3000) -> dict:
    """«Что изменится»: прогнать случайную выборку вакансий за неделю по нынешним и по новым правилам. Ничего не меняет."""
    from jobradar.filter import prefs
    s = load_settings()
    since = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    with db.db() as con:
        total = con.execute("SELECT COUNT(*) FROM jobs WHERE found_at >= ?", (since,)).fetchone()[0]
        rows = [dict(r) for r in con.execute("SELECT * FROM jobs WHERE found_at >= ? ORDER BY random() LIMIT ?", (since, sample))]

    def passes() -> list[dict]:
        return [r for r in rows if filters.check(dict(r), s.get("max_age_days", 30), s.get("relaxed_location", True))[0]]
    now = {r["id"] for r in passes()}
    with prefs.trial(chosen):
        new = passes()
    scale = total / len(rows) if rows else 0
    added = [r for r in new if r["id"] not in now]
    return {"now": round(len(now) * scale), "new": round(len(new) * scale),
            "examples": [f"{r['title']} | {r['company']} | {r['location'] or ''}"[:120] for r in added[:6]]}


def requeue_filtered(days: int = 14) -> dict:
    """Отсеянные эвристиками вакансии прогнать через свежие правила: прошедшие вернуть в unchecked (на ИИ-проверку).
    Не трогаем: ИИ-отказы («ИИ: …»), tracker, поданные из таблицы."""
    s = load_settings()
    profile = load_profile()
    res = {"scanned": 0, "returned": 0}
    with db.db() as con:
        rows = [dict(r) for r in con.execute(
            "SELECT * FROM jobs WHERE status='filtered' AND COALESCE(source,'') <> 'tracker' "
            "AND COALESCE(status_reason,'') NOT LIKE 'ИИ:%' AND COALESCE(status_reason,'') NOT LIKE '%уже подано%' "
            "AND COALESCE(status_reason,'') NOT LIKE 'компания%' AND COALESCE(status_reason,'') NOT LIKE 'оригинал%' "
            "AND COALESCE(status_reason,'') NOT LIKE 'мусорный%' AND COALESCE(status_reason,'') NOT LIKE '%закрыт%' "
            # описание отсеянных обрезано до 3000 знаков: требование из конца текста уже не увидеть, такие не возвращаем
            "AND found_at >= ? AND COALESCE(description,'')<>'' AND length(description) < 3000",
            ((datetime.now(timezone.utc) - timedelta(days=days)).isoformat(),)).fetchall()]
        for d in rows:
            res["scanned"] += 1
            try:
                d["_ua_friendly"] = uafriendly.is_friendly(d["company"])
                d["_places"] = db.role_places(con, d["company"], d["title"], d["url"])
                ok, _ = filters.check(d, s.get("max_age_days", 30), s.get("relaxed_location", True))
                if not ok or db.is_blocked(d) or db.already_applied(con, d["company"], d["title"], d["url"]):
                    continue
                sc, reasons = scoring.score(d, profile)
                con.execute("UPDATE jobs SET status='unchecked', status_reason=?, score=?, score_reasons=?, updated_at=? "
                            "WHERE id=? AND status='filtered'",
                            ("", sc, json.dumps(reasons, ensure_ascii=False), now_iso(), d["id"]))
                res["returned"] += 1
            except Exception as e:
                log.warning("requeue %s: %s", d.get("id"), e)
    return res


def autoapply(progress=None, mode: str | None = None, tried: set | None = None) -> dict:
    """tried: id вакансий, за которые в этом запуске уже брались; пополняется и не берётся второй раз."""
    from jobradar.apply import apply_job
    s = load_settings()
    mode = mode or s["mode"]
    if mode == "search":
        return {"skipped": "режим «только поиск»"}
    res = {"submitted": 0, "review": 0, "captcha": 0, "manual_only": 0, "failed": 0, "filled": 0, "unconfirmed": 0, "limit_hit": False}
    seen_companies: set[str] = set()
    cands = queue()
    skipped: dict[str, int] = {}  # почему вакансии не взяты: чтобы «ничего не произошло» всегда имело объяснение
    with db.db() as con:
        below = con.execute("SELECT COUNT(*) FROM jobs WHERE status='queued' AND COALESCE(score,0) < ?", (s["score_threshold"],)).fetchone()[0]
        waiting_h = con.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('review','captcha','manual_only')").fetchone()[0]
    if below:
        skipped[f"ниже порога {s['score_threshold']} баллов"] = below
    if mode == "auto":  # «на всё, что подходит»: и уже заполненные без вопросов, и новые
        with db.db() as con:
            ready = select_ready(con, s["score_threshold"])
        cands = ready + [c for c in cands if c["id"] not in {r["id"] for r in ready}]
    pool = cf.ThreadPoolExecutor(3)  # не больше 3 окон всего: 2 заполняются (BG_SEM) и 1 ждёт пользователя (капча, код из письма)
    futs = []
    rlock = threading.Lock()
    n_done = [0]

    def run_one(j):
        if STOP.is_set():
            return
        if progress:
            progress(f"Откликаюсь {n_done[0] + 1} из {len(futs)}: {j['company']}, {j['title']}")
        try:  # сбой на одной вакансии не останавливает очередь
            r = apply_job(j, mode=mode, background=True)
        except Exception as e:
            log.exception("apply %s", j["id"])
            with db.db() as con:
                db.set_job_status(con, j["id"], "failed", f"сбой программы: {str(e)[:200]}")
            r = {"status": "failed"}
        if r["status"] == "failed":  # до нажатия «Отправить» дело не дошло: одна повторная попытка в следующий прогон
            with db.db() as con:
                if con.execute("SELECT COUNT(*) FROM applications WHERE job_id=?", (j["id"],)).fetchone()[0] < 2:
                    db.set_job_status(con, j["id"], "queued", "сбой при заполнении, повторю в следующий запуск")
        n_done[0] += 1
        if r["status"] == "busy":
            return  # вакансию уже взял другой поток
        key = {"submitted": "submitted", "review": "review", "captcha": "captcha", "manual_only": "manual_only",
               "filled": "filled", "unconfirmed": "unconfirmed"}.get(r["status"], "failed")
        with rlock:
            res[key] += 1

    from jobradar.filter.agent import load as load_eval
    tried = set() if tried is None else tried
    cands = [c for c in cands if c["id"] not in tried]
    for j in cands:
        if STOP.is_set():
            break
        if (load_eval(j["id"]) or {}).get("verdict") == "skip":
            skipped["ИИ-агент не советует"] = skipped.get("ИИ-агент не советует", 0) + 1
            continue
        with db.db() as con:
            if mode == "auto" and s["daily_limit"] and db.sent_today(con) + len([f for f in futs if not f.done()]) >= s["daily_limit"]:  # 0 = без лимита
                res["limit_hit"] = True
                break
            # единый ключ компании + алиасы; нажатые без подтверждения считаются отправленными; кулдаун из настроек
            lim = db.company_limit_reasons(con, j, s)
            if lim:
                skipped[lim[0]] = skipped.get(lim[0], 0) + 1
                continue
            cks = db.canon_keys(con, db.company_keys(j)) or {j["dedup_key"].split("|")[0]}
        if s.get("per_company_day", 1) and cks & seen_companies:
            skipped["вторая роль той же компании в этом прогоне"] = skipped.get("вторая роль той же компании в этом прогоне", 0) + 1
            continue  # не больше одной роли на компанию за прогон
        seen_companies |= cks
        tried.add(j["id"])
        futs.append(pool.submit(run_one, j))
    cf.wait(futs)
    pool.shutdown()
    if res["limit_hit"]:
        skipped["дневной лимит"] = 1
    if skipped:
        res["skipped"] = skipped
    if waiting_h:
        res["ждут_тебя_review_captcha"] = waiting_h
    if not futs:
        reasons = "; ".join(f"{k}: {v}" for k, v in skipped.items()) or "очередь пуста"
        res["note"] = f"никого не взято. Причины: {reasons}"
    return res


def crawl_only(stop=lambda: False, seconds: int = 240) -> dict:
    """Фоновая порция: доски компаний -> правила -> база. Без ИИ, форм и отправки. Прерывается, когда stop() вернёт True."""
    ingest = Ingest(load_settings(), load_profile())
    st = registry.crawl(filters.title_candidate, ingest, None, seconds, workers=12, stop=stop)
    return {"answered": st["answered"], "new": ingest.new, "passed": ingest.passed}


def aggregate_only() -> dict:
    """Фоновый опрос сайтов вакансий по расписанию: чтобы запуск по кнопке их не ждал."""
    s = load_settings()
    load_env()
    ingest = Ingest(s, load_profile())
    db.kv_set("aggregators_at", time.time())
    fstats = fetch_all(filters.title_candidate, {**s.get("sources", {}), "ats": False}, 12, 120, None, ingest, False)[1]
    return {"ok": fstats.get("ok", 0), "new": ingest.new, "passed": ingest.passed}


def sent_total(con) -> int:
    return con.execute("SELECT COUNT(DISTINCT job_id) FROM applications WHERE submitted_at IS NOT NULL").fetchone()[0]


WAITING = ("link_only", "manual_only", "captcha", "review", "unconfirmed", "failed")


def waiting_count(con) -> int:
    """Сколько вакансий ждут человека. Ровно то, что видно в «Моей очереди»: на автопилоте неподтверждённые там не показываются."""
    st = [x for x in WAITING if not (x == "unconfirmed" and load_settings().get("autopilot"))]
    return con.execute(f"SELECT COUNT(*) FROM jobs WHERE status IN ({','.join('?' * len(st))})", st).fetchone()[0]


def has_news(res: dict, prev: dict) -> bool:
    """Стоит ли писать об итоге прогона по расписанию. То, о чём уже сказал прошлый прогон, не новость."""
    old = {p.split(":")[0] for p in prev.get("problems") or []}
    return bool(res["sent"] or res["found"] or res["questions"] > (prev.get("questions") or 0)
                or (res.get("ai_down") and not prev.get("ai_down")) or any(p.split(":")[0] not in old for p in res["problems"]))


def network_problem(g: dict) -> str | None:
    """Поиск сорвался из-за связи: без этой строки «новых вакансий 0» читается как «вакансий нет»."""
    b, f = g.get("boards") or {}, g.get("fstats") or {}
    asked, alive = b.get("asked", 0), b.get("answered", 0) + b.get("dead", 0)
    tried = alive + b.get("failed", 0)
    ok, errors = f.get("ok", 0), f.get("errors") or {}
    silent = sum(bool(NO_NETWORK.search(str(e))) for e in errors.values())
    if asked >= 10:  # досок много, по ним видно точнее; обычно не отвечает меньше трёх из ста
        bad = not alive or b.get("offline", 0) * 5 >= tried
    else:
        bad = silent >= 3 and silent > ok
    if not bad:
        return None
    parts = [f"компаний {alive} из {tried if alive else asked}"] if asked else []
    if ok or errors:
        parts.append(f"сайтов вакансий {ok} из {ok + len(errors)}")
    return f"Поиск сорвался: похоже, пропадал интернет. Ответило: {', '.join(parts)}. Когда связь появится, запусти поиск ещё раз."


def summary(res: dict) -> str:
    """Итог прогона одной строкой: для панели и Telegram."""
    parts = [f"Отправлено {res['sent']}", f"подходящих найдено {res['found']}", f"новых вакансий {res['new']}"]
    if res.get("questions"):
        parts.append(f"вопросов к тебе {res['questions']}")
    if res.get("waiting"):
        parts.append(f"ждут тебя {res['waiting']}")
    if res.get("ai_down"):
        parts.append(f"ИИ не отвечает (возможно, исчерпан лимит), ждут проверки {res['ai_down']}")
    if res.get("all_read"):
        parts.append("все сайты недавно прочитаны: загляни через несколько часов")
    return ("Остановлено. " if res.get("stopped") else "") + ", ".join(parts)


def _merge_apply(a: dict | None, b: dict | None) -> dict | None:
    """Итоги двух заходов откликов одного запуска."""
    if not a or not b:
        return a or b
    out = dict(a)
    for k, v in b.items():
        if isinstance(v, bool):
            out[k] = bool(out.get(k)) or v
        elif isinstance(v, int):
            out[k] = out.get(k, 0) + v if k != "ждут_тебя_review_captcha" else v
        elif isinstance(v, dict):
            out[k] = {**out.get(k, {}), **v}
    if out.get("submitted") or out.get("review") or out.get("failed"):
        out.pop("note", None)
    return out


PULSE_S = 15          # пока идёт сбор: как часто забирать найденное на проверку
DEEP_FIT = 200        # долгий поиск проверяет больше вакансий, чем фоновый прогон
DEEP_S, DEEP_STALE = 10 * 60, 30 * 60  # кнопка поиска: читать до 10 минут, не трогая прочитанное меньше получаса назад


def run(progress=lambda m: None, *, apply: bool = True, boards_s: float = 90, deep: bool = False, scheduled: bool = False) -> dict:
    """Кнопка «Найти и откликнуться»: весь путь. Ошибка одного шага не отменяет остальные.
    scheduled: запустил планировщик, а не человек. Тогда итог приходит, только если есть новости."""
    db.init()
    STOP.clear()
    started = now_iso()
    problems: list[str] = []

    def step(name, fn, always: bool = False):
        if STOP.is_set() and not always:
            return None
        try:
            return fn()
        except Exception as e:
            log.exception(name)
            problems.append(f"{name}: {str(e)[:160]}")
            return None
    step("Незавершённые формы", reset_stuck_filling)
    with db.db() as con:
        before = sent_total(con)
    # Сбор идёт параллельно: сначала проверяем и откликаемся по тому, что уже накоплено в фоне, потом по свежесобранному.
    free = threading.Event()  # пока главный поток занят, строка состояния показывает его, а не сбор
    gathered: list = []

    def gather_progress(msg):
        if free.is_set():
            progress(msg)
    collector = threading.Thread(target=lambda: gathered.append(step("Поиск", lambda: gather(gather_progress, boards_s=DEEP_S if deep else boards_s,
                                                                                        aggregators=deep or aggregators_due(),
                                                                                        stale=DEEP_STALE if deep else None))), daemon=True)
    collector.start()
    tried: set = set()
    budget = DEEP_FIT if deep else FIT_PER_RUN

    def newest_unchecked() -> int:
        with db.db() as con:
            return con.execute("SELECT COALESCE(MAX(rowid),0) FROM jobs WHERE status='unchecked'").fetchone()[0]

    def apply_ready():
        if not apply:
            return None
        from jobradar.profile.drafts import settle
        step("Ответы на вопросы", settle)
        out = step("Отклики", lambda: autoapply(progress, mode="auto", tried=tried))
        back = step("Ответы на вопросы", settle)  # вопросы, которые всплыли в только что открытых формах
        if back:
            tried.difference_update(back)
            out = _merge_apply(out, step("Отклики", lambda: autoapply(progress, mode="auto", tried=tried)))
        return out
    checks: list = []

    def check(links: list[str] | None = None):
        left = max(0, budget - sum((c.get("fit") or {}).get("checked", 0) for c in checks))
        out = step("Отбор", lambda: check_new(progress, links or [], left)) or {}
        checks.append(out)
        return out
    seen = newest_unchecked()
    check()
    ap = apply_ready()
    free.set()
    if collector.is_alive():
        progress("Дособираю новые вакансии…")
    # Найденное оцениваем и отправляем, не дожидаясь конца сбора: подходящие появляются в панели сразу.
    while collector.is_alive():
        collector.join(PULSE_S)
        if not collector.is_alive() or STOP.is_set() or newest_unchecked() <= seen:
            continue
        seen = newest_unchecked()
        free.clear()
        check()
        ap = _merge_apply(ap, apply_ready())
        free.set()
    collector.join()
    g = gathered[0] if gathered else None
    free.clear()
    second = check(g["ingest"].links if g else [])

    def closed():
        from jobradar.sources.liveness import sweep
        progress("Убираю закрытые вакансии…")
        return sweep(progress)["closed"]
    step("Проверка закрытых", closed)
    ap = _merge_apply(ap, apply_ready())
    yes = sum((x.get("fit") or {}).get("yes", 0) for x in checks)
    st = {"new": g["ingest"].new if g else 0, "fit": {"yes": yes}}
    if g:
        offline = None if STOP.is_set() else network_problem(g)
        if offline:
            problems.append(offline)
        step("Журнал поиска", lambda: _record_search(g, {"fit": second.get("fit"), "forms": second.get("forms")}))

    def mail():
        from jobradar import mail as gmail
        if not gmail.TOKEN_PATH.exists():
            return None
        progress("Читаю ответы в почте…")
        return gmail.sync()
    step("Почта", mail)

    def housekeeping():
        from jobradar.retention import cleanup_from_settings
        cleanup_from_settings()
    step("Уборка старых файлов", housekeeping, always=True)
    from jobradar.profile.answers_bank import question_queue
    with db.db() as con:
        res = {"new": st.get("new", 0), "found": (st.get("fit") or {}).get("yes", 0), "sent": sent_total(con) - before,
               "waiting": waiting_count(con),
               "questions": sum(1 for q in question_queue(con) if not q["done"]),
               "apply": ap, "problems": problems, "stopped": STOP.is_set()}
        # нули после недавнего запуска без объяснения читаются как поломка
        fits = [c.get("fit") or {} for c in checks]
        res["ai_down"] = 0 if any(f.get("checked") for f in fits) else max((f.get("waiting", 0) for f in fits), default=0)
        res["all_read"] = not res["new"] and (st.get("boards") or {}).get("asked") == 0
        res["text"] = summary(res)
        last = con.execute("SELECT stats FROM runs WHERE kind='go' ORDER BY id DESC LIMIT 1").fetchone()
        con.execute("INSERT INTO runs(kind,started,finished,stats) VALUES('go',?,?,?)", (started, now_iso(), json.dumps(res, ensure_ascii=False)))
    if not scheduled or has_news(res, json.loads(last["stats"]) if last else {}):
        step("Уведомление", lambda: notify.run_summary(res), always=True)
    if apply:
        threading.Thread(target=_discover_bg, daemon=True).start()
    return res


def _going_in_circles(con, job_id: int) -> bool:
    """Форму уже открывали четыре раза, или два раза подряд она встала на одном и том же: сама она не пройдёт.
    Без этой проверки вопрос, на который в банке «есть ответ», а форма его не принимает, гонял вакансию по кругу."""
    rows = [r["blockers"] for r in con.execute("SELECT blockers FROM applications WHERE job_id=? ORDER BY id DESC LIMIT 4", (job_id,))]
    return len(rows) >= 4 or (len(rows) >= 2 and rows[0] == rows[1] and rows[0] not in (None, "", "[]"))


def requeue_answered() -> int:
    """После ответа на вопрос вакансии, у которых не осталось вопросов без ответа, снова идут в отклик."""
    from jobradar.profile.answers_bank import question_queue
    with db.db() as con:
        blocked = {jid for q in question_queue(con) if not q["done"] for jid in q["job_ids"]}
        n = 0
        for r in con.execute("SELECT id FROM jobs WHERE status='review' AND status_reason LIKE '%нужен ответ%' AND status_reason NOT LIKE '%отправку я не увидел%' AND status_reason NOT LIKE '%приложи файл%'").fetchall():
            if r["id"] not in blocked and not _going_in_circles(con, r["id"]):
                db.set_job_status(con, r["id"], "queued", "ответ получен, отправлю сам")
                n += 1
    return n
