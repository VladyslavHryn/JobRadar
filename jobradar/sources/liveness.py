"""Проверка, открыта ли ещё вакансия. Идея из career-ops (check-liveness), код свой.
Закрытой считаем только при явном признаке; любая ошибка сети, 403 или защита = «не знаю», вакансию не трогаем."""
import logging
import re
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from jobradar import db

log = logging.getLogger(__name__)

ACTIVE = ("queued", "review", "captcha", "link_only", "manual_only")
CLOSED_TEXT = re.compile(
    r"this (?:job|position|role|posting|vacancy) (?:is|has been) (?:no longer (?:available|open|accepting)|closed|filled|expired)|"
    r"no longer accepting applications|the job you are looking for is no longer open|this job post(?:ing)? has expired", re.I)


def verdict(status: int, url: str, final_url: str, text: str) -> str | None:
    """Причина «закрыта» или None."""
    if status in (404, 410):
        return f"страница вакансии отдаёт {status}"
    if "greenhouse.io" in final_url and "error=true" in final_url and "error=true" not in url:
        return "Greenhouse перенаправил на список: вакансии больше нет"
    visible = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
    m = CLOSED_TEXT.search(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", visible)))
    return f"на странице: «{m.group(0)}»" if m else None


def check_url(url: str, timeout: int = 15) -> str | None:
    if not url.startswith("http") or "google.com/goto" in url:
        return None  # редирект Google без браузера не раскрыть
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return verdict(r.status, url, r.geturl(), r.read(600_000).decode("utf-8", "ignore"))
    except urllib.error.HTTPError as e:
        return verdict(e.code, url, url, "")
    except Exception as e:  # noqa: BLE001: сеть/TLS/таймаут = не знаю
        log.info("liveness: %s: %s", url[:80], e)
        return None


def sweep(progress=None, apply: bool = True, limit: int = 300) -> dict:
    marks = ",".join("?" * len(ACTIVE))
    with db.db() as con:
        rows = con.execute(f"SELECT id, company, title, url, apply_url FROM jobs WHERE status IN ({marks}) ORDER BY score DESC LIMIT ?",
                           (*ACTIVE, limit)).fetchall()
    if progress:
        progress(f"Проверяю, не закрылись ли вакансии: {len(rows)}")
    with ThreadPoolExecutor(8) as pool:
        reasons = list(pool.map(lambda r: check_url(r["apply_url"] or r["url"] or ""), rows))
    closed = [(r, why) for r, why in zip(rows, reasons) if why]
    if apply and closed:
        with db.db() as con:
            for r, why in closed:
                db.set_job_status(con, r["id"], "skipped", f"вакансия закрыта: {why}")
    return {"checked": len(rows), "closed": len(closed), "list": [f"{r['company']}: {r['title'][:50]} ({why})" for r, why in closed]}
