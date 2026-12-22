"""Бережный сбор: лимит запросов на хост и «отдых» источников, которые не меняются.

Зачем: поиск идёт каждые 30 минут по ~1150 источникам и каждый раз качает всё заново.
1. polite(host): не больше N одновременных запросов на один хост и пауза между ними.
2. SourceState: если источник вернул тот же набор вакансий, что в прошлый раз, его следующий опрос
   откладывается (30 мин -> 1 ч -> 2 ч -> 4 ч -> 6 ч). Ошибка 429/таймаут откладывает дольше (до 12 ч).
   Изменился набор: интервал сбрасывается. Ручной запуск («Искать новые») игнорирует отсрочку.
"""
from __future__ import annotations

import hashlib
import json
import random
import threading
import time
from pathlib import Path

from jobradar.config import DATA, ROOT
from jobradar.util import atomic_write_text, polite, _host_last, _host_lock, _host_sem, _sem  # noqa: F401  (polite живёт в util: http_get использует его сам)

STATE_PATH = DATA / "source_state.json"

# Версия фильтров: при её смене отсрочка и ETag всех источников сбрасываются (новые правила должны увидеть всё).
# FILTER_VERSION_MANUAL повышайте руками, если меняете логику вне filters.py; хеш filters.py подмешивается сам.
FILTER_VERSION_MANUAL = 1


def _filters_hash() -> str:
    try:
        return hashlib.sha1((ROOT / "jobradar" / "filter" / "__init__.py").read_bytes()).hexdigest()[:8]
    except OSError:
        return "0"


FILTER_VERSION = f"{FILTER_VERSION_MANUAL}-{_filters_hash()}"

# Минимальный интервал между опросами по типу источника, секунды (поверх отсрочки за «без изменений»).
BASE_INTERVAL = {"workday": 6 * 3600}
MAX_PER_RUN = {"workday": 60}  # тенантов Workday за один прогон (самые давно не опрошенные)
JITTER = {"workday": 0.3}  # разброс интервала, чтобы тенанты не просыпались разом
UNCHANGED_STEPS = [0, 0, 3600, 7200, 14400, 21600]  # по числу подряд «без изменений»
ERROR_STEPS = [1800, 3600, 7200, 21600, 43200]       # по числу подряд ошибок
NOT_FOUND_STEP = 7 * 86400   # слаг отвечает 404: следующая проверка через неделю
DEAD_AFTER_404 = 4           # столько 404 подряд -> dead (опрос раз в DEAD_STEP)
DEAD_STEP = 30 * 86400
SLOW_KINDS = {"himalayas", "jobspy", "workable_search", "euremotejobs", "nofluff", "scrapebadger_google",
              "jooble", "careerjet", "smartrecruiters"}  # долгие: стартуют первыми, иначе не успеют до дедлайна
SLOW_SECONDS = 15  # источник, который в прошлый раз шёл дольше, тоже считается медленным


class FetchResult(list):
    """Список вакансий + служебные пометки. Обычный list тоже годится: fetch_all проверяет атрибуты через getattr."""
    etag: str | None = None
    not_modified: bool = False
    error: str | None = None   # источник отработал частично/упёрся в лимит: вакансии берём, но это НЕ успех
    nbytes: int = 0
    cooldown: str | None = None      # источник сознательно пропущен (cooldown/автоотключение): не успех и не ошибка
    cooldown_until: float = 0.0      # до какого времени (unix) не опрашивать
    new_count: int | None = None     # сколько вакансий источник дал сверх уже лежащих в базе (если знает)


def cooling(reason: str, until: float) -> FetchResult:
    r = FetchResult()
    r.cooldown, r.cooldown_until = reason, until
    return r


def not_modified(etag: str | None = None) -> FetchResult:
    r = FetchResult()
    r.not_modified, r.etag = True, etag
    return r


# ---------------------------------------------------------------- параллелизм на хост (на уровне задач сбора)
# Сколько задач одного вида могут идти одновременно. Хосты в util.HOST_LIMITS (8 потоков) для Greenhouse
# давали 429, поэтому на уровне fetch_all держим меньше. Хост не из словаря не ограничивается.
HOST_CONCURRENCY = {
    # 2026-12-22: замер вживую, 16 потоков без 429 (Greenhouse 38 запросов/с, Ashby 36); Lever медленный, ему нужно больше потоков
    "boards-api.greenhouse.io": 12, "api.lever.co": 6, "api.eu.lever.co": 4, "api.ashbyhq.com": 12,
    "api.smartrecruiters.com": 6, "apply.workable.com": 3,
}
KIND_HOST = {"greenhouse": "boards-api.greenhouse.io", "lever": "api.lever.co", "lever_eu": "api.eu.lever.co",
             "ashby": "api.ashbyhq.com", "smartrecruiters": "api.smartrecruiters.com", "workable": "apply.workable.com"}
_task_sems: dict[str, threading.Semaphore] = {}
_task_sems_lock = threading.Lock()


def task_slot(name: str):
    """Контекст на время одной задачи (name вида «greenhouse:slug»): не больше HOST_CONCURRENCY[хост] одновременно."""
    from contextlib import nullcontext
    host = KIND_HOST.get(name.split(":")[0])
    n = HOST_CONCURRENCY.get(host or "")
    if not n:
        return nullcontext()
    with _task_sems_lock:
        sem = _task_sems.get(host)
        if sem is None or getattr(sem, "_cap", None) != n:
            sem = _task_sems[host] = threading.Semaphore(n)
            sem._cap = n  # type: ignore[attr-defined]
    return sem


# ---------------------------------------------------------------- контекст прогона (на поток)
_tls = threading.local()


def count_request(n: int = 1) -> None:
    """Учёт реально отправленных запросов источника (для per_source_detail). Счётчик живёт на поток задачи."""
    _tls.reqs = getattr(_tls, "reqs", 0) + n


def take_requests() -> int:
    n = getattr(_tls, "reqs", 0)
    _tls.reqs = 0
    return n


def bind_run(state: "SourceState | None", sink=None) -> None:
    _tls.state, _tls.sink = state, sink


def etag_for(name: str) -> str | None:
    """ETag, который можно послать как If-None-Match. Только внутри fetch_all (ручные вызовы сборщиков живые)."""
    st = getattr(_tls, "state", None)
    return st.get_etag(name) if st is not None else None


def emit_partial(batch: list) -> None:
    """Отдать пачку вакансий сразу (дедлайн не потеряет купленное); fetch_all не обработает их второй раз."""
    sink = getattr(_tls, "sink", None)
    if sink and batch:
        sink(batch)


def signature(jobs: list[dict]) -> str:
    h = hashlib.sha1((FILTER_VERSION + "\n" + "\n".join(sorted(j.get("url", "") for j in jobs))).encode()).hexdigest()
    return h[:16]


class SourceState:
    def __init__(self, path: Path = STATE_PATH):
        self.path = path
        try:
            self.d = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            self.d = {}
        self.skipped = 0
        self._lock = threading.Lock()

    @staticmethod
    def _kind(name: str) -> str:
        return name.split(":")[0]

    def due(self, name: str, now: float | None = None) -> bool:
        s = self.d.get(name)
        if not s:
            return True
        if s.get("fv") != FILTER_VERSION:  # фильтры сменились (или запись старая): отсрочка не действует
            return True
        return (now or time.time()) >= s.get("next", 0)

    def is_dead(self, name: str) -> bool:
        return bool((self.d.get(name) or {}).get("dead"))

    def get_etag(self, name: str) -> str | None:
        s = self.d.get(name) or {}
        return s.get("etag") if s.get("etag_fv") == FILTER_VERSION else None

    def ok(self, name: str, jobs: list[dict], now: float | None = None, *, etag: str | None = None,
           dur: float | None = None) -> None:
        now = now or time.time()
        sig = signature(jobs)
        s = self.d.get(name) or {}
        streak = s.get("same", 0) + 1 if (s.get("sig") == sig and s.get("fv") == FILTER_VERSION) else 0
        gap = UNCHANGED_STEPS[min(streak, len(UNCHANGED_STEPS) - 1)]
        gap = max(gap, BASE_INTERVAL.get(self._kind(name), 0))
        gap *= 1 + random.uniform(-1, 1) * JITTER.get(self._kind(name), 0)
        new = {"sig": sig, "same": streak, "err": 0, "n404": 0, "last": now, "next": now + gap, "fv": FILTER_VERSION}
        if dur is not None:
            new["dur"] = round(dur, 1)
        if etag:
            new["etag"], new["etag_fv"] = etag, FILTER_VERSION
        self.d[name] = new

    def ok_unchanged(self, name: str, now: float | None = None, dur: float | None = None) -> None:
        """304 Not Modified: набор тот же (сигнатура прежняя), загрузки не было. Отсрочку по неизменному набору
        не накапливаем: запрос с ETag почти бесплатен, а изменения хочется увидеть сразу."""
        now = now or time.time()
        s = self.d.get(name) or {}
        gap = BASE_INTERVAL.get(self._kind(name), 0)
        gap *= 1 + random.uniform(-1, 1) * JITTER.get(self._kind(name), 0)
        self.d[name] = {**s, "err": 0, "n404": 0, "last": now, "next": now + gap, "fv": FILTER_VERSION,
                        **({"dur": round(dur, 1)} if dur is not None else {})}

    def fail(self, name: str, now: float | None = None, status: int | None = None, dur: float | None = None) -> None:
        now = now or time.time()
        s = self.d.get(name) or {}
        err = s.get("err", 0) + 1
        extra = {}
        if status == 404:  # слаг мёртв или переименован: раз в неделю, после N подряд -> dead
            n404 = s.get("n404", 0) + 1
            gap = NOT_FOUND_STEP
            extra["n404"] = n404
            if n404 >= DEAD_AFTER_404:
                gap, extra["dead"] = DEAD_STEP, True
        else:
            gap = ERROR_STEPS[min(err - 1, len(ERROR_STEPS) - 1)]
            extra["n404"] = 0
        if dur is not None:
            extra["dur"] = round(dur, 1)
        self.d[name] = {**s, "err": err, "last": now, "next": now + gap, "fv": FILTER_VERSION, **extra}

    def cooldown(self, name: str, until: float, now: float | None = None) -> None:
        """Источник пропущен по cooldown/автоотключению: не ошибка, следующий опрос не раньше until."""
        now = now or time.time()
        s = self.d.get(name) or {}
        self.d[name] = {**s, "last": now, "next": max(until, now), "fv": FILTER_VERSION}

    def defer(self, name: str, now: float | None = None) -> None:
        """Источник не успел стартовать до дедлайна: это не ошибка, он остаётся первым в очереди."""
        now = now or time.time()
        s = self.d.get(name)
        if s:
            s["next"] = min(s.get("next", now), now)

    def commit_etag(self, name: str, etag: str | None) -> None:
        if etag and name in self.d:
            self.d[name]["etag"], self.d[name]["etag_fv"] = etag, FILTER_VERSION

    def is_slow(self, name: str) -> bool:
        return self._kind(name) in SLOW_KINDS or (self.d.get(name) or {}).get("dur", 0) >= SLOW_SECONDS

    def order(self, tasks: list) -> list:
        """Медленные источники первыми, внутри группы самые давно не опрошенные (никогда не опрошенные раньше всех)."""
        return sorted(tasks, key=lambda t: (0 if self.is_slow(t[0]) else 1, (self.d.get(t[0]) or {}).get("last", 0)))

    def limit_per_run(self, tasks: list) -> list:
        """Не больше MAX_PER_RUN[вид] задач одного вида за прогон: те, что опрашивались давнее всех."""
        out, groups = [], {}
        for t in tasks:
            k = self._kind(t[0])
            (groups.setdefault(k, []) if k in MAX_PER_RUN else out).append(t)
        for k, g in groups.items():
            g.sort(key=lambda t: self.d.get(t[0], {}).get("last", 0))
            out += g[:MAX_PER_RUN[k]]
        return out

    def save(self) -> None:
        try:
            atomic_write_text(self.path, json.dumps(self.d, ensure_ascii=False))
        except OSError:
            pass
