"""Запуск всех сборщиков параллельно."""
from __future__ import annotations

import concurrent.futures as cf
import logging
import threading
import time as _t

from jobradar.db import is_blocked as db_is_blocked
from concurrent.futures import ThreadPoolExecutor, as_completed

from jobradar.config import COMPANIES_PATH, load_yaml
from jobradar.util import STOP, bind_cancel
from jobradar.sources import throttle
from jobradar.sources.ats import FETCHERS, PROBES
from jobradar.sources.boards import BOARDS
from jobradar.sources.hn import hn
from jobradar.sources.throttle import SourceState

log = logging.getLogger("jobradar.fetch")

_last_companies: list[tuple[str, str]] = []  # последний удачно прочитанный список: пустой/битый YAML его не обнуляет


def company_list() -> list[tuple[str, str]]:
    """[(ats, slug)] из companies.yaml. Формат: ats: {категория: [slug, ...]} или ats: [slug, ...].
    Пустой или битый YAML (например, файл пишется в этот момент) не роняет сбор: берём что прочиталось
    из другого файла или прошлый удачный список."""
    global _last_companies
    items, ok_files = [], 0
    for path in (COMPANIES_PATH, COMPANIES_PATH.parent / "companies_discovered.yaml"):
        try:
            data = load_yaml(path, {}) or {}
            if not isinstance(data, dict):
                raise ValueError("корень YAML не словарь")
            if not data and path == COMPANIES_PATH:
                raise ValueError("основной список пуст")  # обычно это файл, который пишется в этот момент
            items += list(data.items())
            ok_files += 1
        except Exception as e:
            log.warning("%s не прочитан: %s", path.name, e)
    out = []
    for ats, block in items:
        if ats not in FETCHERS:
            continue
        groups = block.values() if isinstance(block, dict) else [block]
        for g in groups:
            for slug in g or []:
                slug = str(slug).strip()
                if slug and not slug.startswith("#"):
                    out.append((ats, slug))
    res = sorted(set(out))
    if ok_files < 2 and _last_companies and len(res) < len(_last_companies) * 0.5:
        return list(_last_companies)  # один из файлов не прочитался и список сильно усох: не теряем компании
    if res:
        _last_companies = res
        return res
    return list(_last_companies)


def fetch_all(want, sources: dict, workers: int = 40, deadline_s: int = 360, progress=None, on_batch=None, force: bool = False) -> tuple[list[dict], dict]:
    """deadline_s: общий лимит. Источник, который завис дольше, пропускается, поиск не висит вечно.
    Не успевшие стартовать до дедлайна не считаются упавшими (остаются первыми в очереди), долгие источники
    получают сигнал отмены (util.cancelled), чтобы потоки не висели после дедлайна."""
    tasks = []  # борды первыми: они долгие, а в конце очереди не успевали стартовать до лимита
    for name, fn in BOARDS.items():
        if sources.get(name, True):
            tasks.append((name, fn, (want,)))
    if sources.get("hn", True):
        tasks.append(("hn", hn, (want,)))
    if sources.get("ats", True):
        tasks += [(f"{ats}:{slug}", FETCHERS[ats], (slug, want)) for ats, slug in company_list()
                  if not db_is_blocked({"ats_slug": slug})]
    state = SourceState()
    if not force:  # источники, которые не менялись или падали, отдыхают (см. throttle.py)
        total = len(tasks)
        tasks = state.limit_per_run([t for t in tasks if state.due(t[0])])
        state.skipped = total - len(tasks)
    tasks = state.order(tasks)  # медленные первыми, внутри группы самые давно не опрошенные
    jobs, stats = [], {"ok": 0, "errors": {}, "per_source": {}, "skipped_resting": state.skipped,
                       "not_modified": 0, "deferred": 0,
                       "cooldown": {}, "per_source_detail": {}}
    cancel = threading.Event()
    flushed: dict[str, set] = {}  # name -> url, уже отданные через throttle.emit_partial

    def run(name, fn, args):
        bind_cancel(cancel)
        fl = flushed.setdefault(name, set())

        def sink(batch):
            fl.update(j.get("url") for j in batch)
            if on_batch:
                on_batch(batch)
        throttle.bind_run(state, sink)
        throttle.take_requests()  # обнулить счётчик запросов этого потока
        t = _t.time()
        try:
            with throttle.task_slot(name):  # не больше N одновременных задач на хост (Greenhouse/Lever 429)
                res = fn(*args)
            return res, _t.time() - t, throttle.take_requests()
        except Exception as e:
            e.dur = _t.time() - t  # длительность нужна и упавшим: так медленные узнаются и стартуют первыми
            e.reqs = throttle.take_requests()
            raise

    ex = ThreadPoolExecutor(max_workers=workers)
    futs = {ex.submit(run, name, fn, args): name for name, fn, args in tasks}
    done_n, t0 = 0, _t.time()
    try:
        for f in as_completed(futs, timeout=deadline_s):
            name = futs[f]
            done_n += 1
            if STOP.is_set():
                break
            if progress and done_n % 25 == 0:
                progress(f"Собираю вакансии: {done_n} из {len(futs)} источников")
            try:
                res, dur, reqs = f.result()
                res = res if res is not None else []
                cool = getattr(res, "cooldown", None)
                if cool:  # cooldown/автоотключение: источник пропущен намеренно, это не ошибка и не успех
                    stats["cooldown"][name] = str(cool)[:200]
                    state.cooldown(name, getattr(res, "cooldown_until", 0.0))
                    continue
                err = getattr(res, "error", None)
                etag = getattr(res, "etag", None)
                if getattr(res, "not_modified", False):  # 304: набор тот же, ничего не качали
                    stats["not_modified"] += 1
                    stats["ok"] += 1
                    state.ok_unchanged(name, dur=dur)
                    continue
                if err:  # упёрся в лимит/частичный результат: вакансии берём, но это не успех
                    stats["errors"][name] = str(err)[:200]
                    state.fail(name, dur=dur)
                else:
                    stats["ok"] += 1
                    state.ok(name, res, etag=etag, dur=dur)
                if res:
                    src = name.split(":")[0]
                    stats["per_source"][src] = stats["per_source"].get(src, 0) + len(res)
                if reqs or getattr(res, "new_count", None) is not None:
                    # отдача на запрос: requests известны у источников с учётом запросов (API, Workday),
                    # new_after_dedup (нет в базе) считает сам источник; у остальных поля нет
                    src = name.split(":")[0]
                    d = stats["per_source_detail"].setdefault(src, {"jobs": 0, "requests": 0, "new_after_dedup": None})
                    d["jobs"] += len(res)
                    d["requests"] += reqs
                    nc = getattr(res, "new_count", None)
                    if nc is not None:
                        d["new_after_dedup"] = (d["new_after_dedup"] or 0) + nc
                jobs.extend(res)
                new = [j for j in res if j.get("url") not in flushed.get(name, ())]
                if on_batch and new:  # обработать сразу: вакансии появляются по ходу поиска
                    try:
                        on_batch(new)
                    except Exception as e:
                        log.warning("on_batch %s: %s", name, e)
            except Exception as e:  # один упавший источник не роняет прогон
                stats["errors"][name] = str(e)[:200]
                state.fail(name, status=getattr(e, "status", None), dur=getattr(e, "dur", None))
                if getattr(e, "reqs", 0):
                    d = stats["per_source_detail"].setdefault(name.split(":")[0], {"jobs": 0, "requests": 0, "new_after_dedup": None})
                    d["requests"] += e.reqs
                log.debug("fetch fail %s: %s", name, e)
    except cf.TimeoutError:
        cancel.set()  # долгие источники увидят отмену и закончатся сами
        hung = []
        for f, n in futs.items():
            if f.done():
                continue
            if f.cancel():  # ещё не стартовал: не ошибка, остаётся первым в очереди
                state.defer(n)
                stats["deferred"] += 1
            else:
                hung.append(n)
                stats["errors"][n] = f"не ответил за {deadline_s} с"
                state.fail(n)
        log.warning("сбор: %d источников не ответили за %d с (не успели стартовать: %d): %s",
                    len(hung), deadline_s, stats["deferred"], hung[:10])
    finally:
        cancel.set()  # после прогона отменяем всё, что ещё работает (hung-потоки)
        ex.shutdown(wait=False, cancel_futures=True)  # зависшие потоки не держат поиск
    state.save()
    stats["seconds_fetch"] = round(_t.time() - t0)
    return jobs, stats


def check_companies(workers: int = 24) -> dict:
    """{'ats:slug': число вакансий | 'dead: ...'}"""
    res = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(PROBES[ats], slug): f"{ats}:{slug}" for ats, slug in company_list()}
        for f in as_completed(futs):
            try:
                res[futs[f]] = f.result()
            except Exception as e:
                res[futs[f]] = f"dead: {str(e)[:80]}"
    return res
