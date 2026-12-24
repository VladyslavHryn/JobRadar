"""Готовые письма для верха «Моей очереди»: одно нажатие открывает сайт и сразу копирует текст.

Браузер даёт писать в буфер обмена только сразу после нажатия, поэтому письмо должно лежать готовым заранее.
Каждое письмо это вызов ИИ, поэтому впрок пишутся только AHEAD верхних и не больше A_DAY в сутки. Ничего не отправляет."""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import Future

from jobradar import db, outbox

log = logging.getLogger("jobradar")
AHEAD = 3            # столько верхних вакансий очереди ждут с готовым письмом
A_DAY = 15           # впрок за сутки; по кнопке человека не ограничено
KEEP_S = 14 * 86400  # старое письмо не нужно: вакансия уже закрыта или профиль другой
RETRY_S = 600        # ИИ не ответил: впрок не пробуем эту вакансию десять минут
_LOCK = threading.Lock()
_SLOTS = threading.Semaphore(2)
_WORK: dict[int, Future] = {}
_FAILED: dict[int, float] = {}


def ready() -> dict[int, dict]:
    """{id вакансии: черновик в том же виде, что даёт outbox.draft}."""
    return {int(k): v for k, v in db.kv_get("letters_ready", {}).items() if time.time() - v.get("ts", 0) < KEEP_S}


def writing() -> set[int]:
    with _LOCK:
        return set(_WORK)


def _put(jid: int, d: dict) -> None:
    with _LOCK:
        keep = dict(list(ready().items())[-100:])
        keep.pop(jid, None)
        db.kv_set("letters_ready", {**keep, jid: {**d, "ts": time.time()}})


def edit(jid: int, body: str) -> None:
    """Человек поправил письмо: дальше копируется его вариант."""
    d = ready().get(jid)
    if d and body.strip():
        _put(jid, {**d, "body": body})


def forget() -> None:
    """Профиль или факты поменялись: письма писались по старым."""
    db.kv_set("letters_ready", {})


def _run(jid: int, f: Future) -> None:
    try:
        with _SLOTS:
            d = outbox.draft("site", jid)
        if d.get("body"):
            _put(jid, d)
        else:
            _FAILED[jid] = time.time()
        f.set_result(d)
    except Exception as e:
        _FAILED[jid] = time.time()
        f.set_exception(e)
    finally:
        with _LOCK:
            _WORK.pop(jid, None)


def _start(jid: int) -> Future:
    with _LOCK:
        f = _WORK.get(jid)
        if f:
            return f  # уже пишется: второй вызов ИИ за то же письмо не нужен
        f = _WORK[jid] = Future()
    threading.Thread(target=_run, args=(jid, f), daemon=True).start()
    return f


def draft(jid: int) -> dict:
    """Письмо для вакансии: готовое сразу, иначе дождаться ИИ."""
    return ready().get(jid) or _start(jid).result(timeout=330)


def missing(ids: list[int]) -> list[int]:
    """Кому из верхних в очереди ещё не хватает письма (с учётом суточного предела)."""
    have, busy, now = ready(), writing(), time.time()
    todo = [i for i in ids[:AHEAD] if i not in have and i not in busy and now - _FAILED.get(i, 0) > RETRY_S]
    day = db.kv_get("letters_day", {})
    used = day.get("n", 0) if day.get("d") == time.strftime("%Y-%m-%d") else 0
    return todo[:max(0, A_DAY - used)]


def prepare(ids: list[int]) -> int:
    """Начать писать недостающие письма в фоне."""
    todo = missing(ids)
    if todo:
        day, today = db.kv_get("letters_day", {}), time.strftime("%Y-%m-%d")
        db.kv_set("letters_day", {"d": today, "n": (day.get("n", 0) if day.get("d") == today else 0) + len(todo)})
    for i in todo:
        _start(i).add_done_callback(lambda f: f.exception())  # ошибка уже учтена в _FAILED
    return len(todo)
