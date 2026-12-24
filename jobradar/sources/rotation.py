"""Очередь запросов по кругу: за прогон часть длинного списка, в следующий раз с места остановки.

Так все разделы обходятся за несколько прогонов, а сайт получает не больше запроса в секунду."""
from __future__ import annotations

import json
import threading
import time

from jobradar.config import DATA
from jobradar.util import atomic_write_text

PATH = DATA / "rotation.json"
EVERY = 25 * 60  # лучшие сайты опрашиваются каждые 10 минут: длинный список при этом повторяем реже, каждый раз только главное
_lock = threading.Lock()


def _read() -> dict:
    try:
        d = json.loads(PATH.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def upcoming(name: str, items: list, n: int) -> list:
    """Следующие n элементов (с переходом через конец). Место сдвигает только advance; раньше EVERY секунд после него: пусто."""
    d = _read()
    if not items or 0 <= time.time() - float(d.get(name + "@", 0)) < EVERY:
        return []
    start = int(d.get(name, 0)) % len(items)
    return [items[(start + i) % len(items)] for i in range(min(n, len(items)))]


def advance(name: str, items: list, done: int) -> None:
    """done: сколько элементов действительно опросили; остальные придут первыми в следующий раз."""
    if not items or not done:
        return
    with _lock:
        d = _read()
        d[name], d[name + "@"] = (int(d.get(name, 0)) + done) % len(items), time.time()
        try:
            atomic_write_text(PATH, json.dumps(d))
        except OSError:
            pass
