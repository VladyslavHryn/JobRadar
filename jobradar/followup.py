"""Напоминания о себе: отклик ушёл неделю назад, ответа нет, писать есть куда. Только текст-черновик: сама программа ничего не шлёт."""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta, timezone

from jobradar import db
from jobradar.config import load_profile, load_settings
from jobradar.outbox import NOREPLY, apply_email

DAYS = 7  # настройка followup_days
STATE_KEY = "followups_done"  # {id вакансии: {"at": ISO, "state": "sent" | "no"}}; пишут панель и outbox.send
_STATES = ("sent", "no")
_STUB = {"", "?", "company", "unknown", "confidential"}
_NO_TITLE = "Отклик (из письма)"
_MONTHS_UK = ("січня", "лютого", "березня", "квітня", "травня", "червня", "липня", "серпня", "вересня", "жовтня", "листопада", "грудня")
_MONTHS_EN = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


def _when(iso: str | None) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _days_setting() -> int:
    try:
        return max(1, int(load_settings().get("followup_days", DAYS)))
    except (TypeError, ValueError):
        return DAYS


def _answered(events: list[dict], sent: datetime) -> bool:
    """Ответ пришёл. Мгновенные «мы получили отклик» и коды не ответ, но второе письмо позже суток значит, что с откликом что-то решают."""
    for e in events:
        at = _when(e["received_at"])
        gap = at - sent if at else timedelta(0)
        if e["kind"] in ("rejection", "test", "interview", "question") or (e["kind"] == "other" and gap > timedelta(minutes=10)) \
                or (e["kind"] == "confirmation" and gap > timedelta(days=1)):
            return True
    return False


def _contact(job: dict, events: list[dict]) -> dict | None:
    """Куда писать: живой адрес из переписки, из объявления или из таблицы откликов («Email hr@acme.io»). Некуда: None."""
    for e in reversed(events):  # в той же ветке письмо увидят скорее
        if e.get("reply_to") and not NOREPLY.search(e["reply_to"]):
            return {"to": e["reply_to"], "message_id": e["message_id"]}
    to = apply_email(job.get("description"))
    if not to:
        m = re.match(r"(?i)\s*e-?mail\s+(\S+@\S+\.\w+)\s*$", job.get("source") or job.get("ats") or "")
        to = m.group(1) if m and not NOREPLY.search(m.group(1)) else ""
    return {"to": to, "message_id": ""} if to else None


def template(job: dict, sent: datetime, profile: dict) -> dict:
    """Короткий черновик без ИИ: роль, дата и один вопрос. {subject, body}."""
    d = sent.astimezone()
    name = profile.get("full_name") or f"{profile.get('first_name') or ''} {profile.get('last_name') or ''}".strip()
    company, title = (job.get("company") or "").strip(), (job.get("title") or "").strip()
    company = "" if company.lower() in _STUB else company
    title = "" if title == _NO_TITLE else title
    text = job.get("description") or ""
    if len(re.findall(r"[а-яіїєґ]", text.lower())) > len(re.findall(r"[a-z]", text.lower())):
        role = f"на вакансію «{title}»" if title else "на вашу вакансію"
        body = (f"Вітаю!\n\nМій відгук {role}{f' у {company}' if company else ''} надіслано {d.day} {_MONTHS_UK[d.month - 1]}, відповіді поки не було. "
                "Чи вакансія ще відкрита і чи потрібно щось від мене?\n\nВона мені досі цікава.\n\nЗ повагою,\n")
        subject = f"Відгук: {title or company}"
    else:
        role = f"for the {title} role" if title else "for a role"
        body = (f"Hello,\n\nOn {d.day} {_MONTHS_EN[d.month - 1]} I applied {role}{f' at {company}' if company else ''} and have not heard back yet. "
                "Is the position still open, and is there anything else you need from me?\n\nI am still interested in it.\n\nBest regards,\n")
        subject = f"My application: {title or company}"
    return {"subject": subject + (f", {name}" if name else ""), "body": body + name}


def due(con, now: datetime | None = None) -> list[dict]:
    """Кому пора напомнить о себе, самые давние первыми: не больше одного на компанию.
    [{job_id, company, title, sent_at, days, draft, subject, to, message_id}]. message_id пуст, если ветки письма нет.
    Панель зовёт это каждые полторы секунды: только чтение базы, без ИИ, сети и записи."""
    now = now or datetime.now(timezone.utc)
    edge = now - timedelta(days=_days_setting())
    if not con.execute("SELECT 1 FROM applications WHERE outcome='sent' AND datetime(submitted_at) <= datetime(?) LIMIT 1", (edge.isoformat(),)).fetchone():
        return []
    state = db.kv_read(con, STATE_KEY, {})
    letters = [x for x in db.kv_read(con, "letters", []) if x.get("job_id")]
    events: dict[int, list[dict]] = {}
    try:
        rows = con.execute("SELECT job_id, message_id, received_at, kind, reply_to FROM mail_events ORDER BY received_at").fetchall()
    except sqlite3.OperationalError:  # почту ещё не читали новой версией: без неё не знаем, ответили ли
        rows = None
    if rows is None:
        return []
    for r in rows:
        e = dict(zip(("job_id", "message_id", "received_at", "kind", "reply_to"), r))
        events.setdefault(e["job_id"], []).append(e)
    cols = ("job_id", "submitted_at", "outcome", "company", "title", "source", "ats", "ats_slug", "apply_url")
    apps = [dict(zip(cols, r)) for r in con.execute(
        "SELECT a.job_id, a.submitted_at, a.outcome, j.company, j.title, j.source, j.ats, j.ats_slug, j.apply_url "
        "FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.submitted_at IS NOT NULL AND j.status='submitted' "
        "AND a.id=(SELECT MIN(b.id) FROM applications b WHERE b.job_id=a.job_id AND b.submitted_at IS NOT NULL)")]
    touched: dict[str, datetime] = {}  # компания -> когда ей уже напоминали или когда человек сказал «не надо»
    for a in apps:
        a["when"] = _when(a["submitted_at"])
        a["keys"] = db.canon_keys(con, db.company_keys(a)) or {f"job:{a['job_id']}"}
        marks = [_when((state.get(str(a["job_id"])) or {}).get("at"))]
        marks += [_when(x.get("at")) for x in letters if x["job_id"] == a["job_id"] and a["when"] and (_when(x.get("at")) or a["when"]) > a["when"] + timedelta(days=1)]
        for t in filter(None, marks):
            for k in a["keys"]:
                touched[k] = max(t, touched.get(k, t))
    out, taken = [], set()
    profile = load_profile()
    for a in sorted((a for a in apps if a["when"]), key=lambda a: a["when"]):
        if a["when"] > edge or a["outcome"] != "sent" or a["keys"] & taken or any(k in touched and touched[k] >= a["when"] for k in a["keys"]):
            continue
        mine = events.get(a["job_id"], [])
        if _answered(mine, a["when"]):
            continue
        a["description"] = con.execute("SELECT description FROM jobs WHERE id=?", (a["job_id"],)).fetchone()[0]
        to = _contact(a, mine)
        if not to:
            continue
        taken |= a["keys"]
        t = template(a, a["when"], profile)
        out.append({"job_id": a["job_id"], "company": a["company"], "title": a["title"], "sent_at": a["submitted_at"],
                    "days": (now - a["when"]).days, "draft": t["body"], "subject": t["subject"], **to})
    return out


def mark(con, job_id: int, state: str) -> None:
    """«Напомнил» (sent) или «Не надо» (no): больше не предлагать, пока в эту компанию не уйдёт новый отклик."""
    if state not in _STATES:
        raise ValueError("неизвестное состояние напоминания")
    all_ = db.kv_read(con, STATE_KEY, {})
    all_[str(int(job_id))] = {"at": datetime.now(timezone.utc).isoformat(), "state": state}
    db.kv_write(con, STATE_KEY, all_)
