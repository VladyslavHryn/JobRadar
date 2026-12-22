"""Таблица откликов в Excel: выгрузка из базы и разовый импорт старых строк. Источник правды — база."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import openpyxl
from openpyxl.styles import Font

from jobradar import db
from jobradar.config import ROOT
from jobradar.util import norm_company, norm_title, now_iso, title_similarity

HEADERS = ["#", "Дата", "Компания", "Роль", "Тип", "Локация", "Деньги (вакансия)", "Я просил", "Как подано",
           "Ссылка", "Статус", "Заметки"]
WIDTHS = [4, 11, 26, 32, 18, 24, 16, 16, 22, 40, 13, 30]


def tracker_path(month: str | None = None) -> Path:
    month = month or datetime.now().strftime("%Y-%m")
    return ROOT.parent / f"Отклики_{month}" / f"отклики_{month}.xlsx"


def _open(path: Path):
    if path.exists():
        wb = openpyxl.load_workbook(path)
        ws = wb["Отклики"] if "Отклики" in wb.sheetnames else wb.active
        return wb, ws
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Отклики"
    ws.append(HEADERS)
    for c in ws[1]:
        c.font = Font(bold=True)
    for i, w in enumerate(WIDTHS):
        ws.column_dimensions[chr(65 + i)].width = w
    return wb, ws


def _emp_type(j: dict) -> str:
    t = f"{j.get('title', '')} {(j.get('description') or '')[:2000]}".lower()
    if "intern" in t or "trainee" in t or "werkstudent" in t:
        return "Стажировка"
    if "part-time" in t or "part time" in t:
        return "Part-time"
    if "contract" in t or "freelance" in t:
        return "Контракт"
    return "Full-time"


def export() -> dict:
    """Дописывает отправленные отклики в таблицу месяца, обновляет статусы. Возвращает счётчики."""
    added = updated = 0
    with db.db() as con:
        rows = con.execute(
            "SELECT a.*, j.company, j.title, j.location, j.salary, j.url, j.apply_url, j.ats, j.description "
            "FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.submitted_at IS NOT NULL ORDER BY a.submitted_at").fetchall()
    by_month: dict[str, list] = {}
    for r in rows:
        by_month.setdefault(r["submitted_at"][:7], []).append(dict(r))
    for month, items in by_month.items():
        path = tracker_path(month)
        wb, ws = _open(path)
        link_col = HEADERS.index("Ссылка") + 1
        status_col = HEADERS.index("Статус") + 1
        existing = {}
        for i in range(2, ws.max_row + 1):
            v = ws.cell(i, link_col).value
            if v:
                existing[str(v).strip()] = i
        n = max([ws.cell(i, 1).value for i in range(2, ws.max_row + 1) if isinstance(ws.cell(i, 1).value, int)] or [0])
        for a in items:
            link = a["url"]
            status = db.OUTCOMES.get(a["outcome"], "Отправлено")
            if a["mode"] == "tracker":  # строку завёл сам пользователь: новую не добавляем, пишем только пришедший ответ
                row = existing.get(link) or next((i for i in range(2, ws.max_row + 1) if ws.cell(i, 3).value == a["company"] and ws.cell(i, 4).value == a["title"]), None)
                if row and a["outcome"] != "sent" and ws.cell(row, status_col).value != status:
                    ws.cell(row, status_col).value = status
                    updated += 1
                continue
            if link in existing:
                ws.cell(existing[link], status_col).value = status
                updated += 1
                continue
            n += 1
            ws.append([n, a["submitted_at"][:10], a["company"], a["title"], _emp_type(a), a["location"] or "",
                       a["salary"] or "n/a", a.get("asked") or "", ("вручную" if a.get("mode") == "manual" else f"JobRadar ({a['ats']})"), link, status,
                       (a.get("notes") or "")[:200]])
            existing[link] = ws.max_row
            added += 1
        wb.save(path)
    return {"added": added, "updated": updated}


OUT = {"Отправлено": "sent", "Отказ": "rejected", "Собес": "interview", "Тестовое": "test", "Оффер": "offer"}


def _already_in_db(con, company: str, title: str, link: str) -> bool:
    """Этот отклик уже есть в базе: та же ссылка либо та же компания и роль. Таблицу дописывает сама программа, её строки нельзя считать второй раз."""
    rows = con.execute("SELECT j.url, j.title FROM applications a JOIN jobs j ON j.id=a.job_id "
                       "WHERE a.submitted_at IS NOT NULL AND (j.url=? OR j.dedup_key LIKE ?)", (link or "-", (norm_company(company) or "-") + "|%")).fetchall()
    return any(r["url"] == link or title_similarity(r["title"], title) >= 0.85 for r in rows)


def drop_doubles(con) -> int:
    """Убрать строки таблицы, продублировавшие отклики из базы (ссылка с хвостом #tracker). Итог дубля переносится на настоящий отклик."""
    n = 0
    for d in con.execute("SELECT a.id, a.job_id, a.outcome, j.url FROM applications a JOIN jobs j ON j.id=a.job_id "
                         "WHERE a.mode='tracker' AND j.source='tracker' AND j.url LIKE '%#tracker'").fetchall():
        real = con.execute("SELECT a.id, a.job_id, a.outcome FROM applications a JOIN jobs j ON j.id=a.job_id WHERE j.url=? AND a.submitted_at IS NOT NULL "
                           "ORDER BY a.id DESC", (d["url"].removesuffix("#tracker"),)).fetchone()
        if not real:
            continue
        if d["outcome"] != "sent" and real["outcome"] == "sent":
            con.execute("UPDATE applications SET outcome=? WHERE id=?", (d["outcome"], real["id"]))
        if con.execute("SELECT 1 FROM sqlite_master WHERE name='mail_events'").fetchone():
            con.execute("UPDATE mail_events SET app_id=?, job_id=? WHERE app_id=?", (real["id"], real["job_id"], d["id"]))
        con.execute("DELETE FROM applications WHERE id=?", (d["id"],))
        con.execute("DELETE FROM job_event WHERE job_id=?", (d["job_id"],))
        con.execute("DELETE FROM jobs WHERE id=?", (d["job_id"],))
        n += 1
    return n


def import_all() -> int:
    n = 0
    with db.db() as con:
        drop_doubles(con)
    for path in sorted((ROOT.parent).glob("Отклики_*/отклики_*.xlsx")):
        try:
            wb = openpyxl.load_workbook(path, read_only=True)
        except Exception:
            continue
        ws = wb["Отклики"] if "Отклики" in wb.sheetnames else wb.active
        hdr = [str(c or "") for c in next(ws.iter_rows(max_row=1, values_only=True))]
        col = {h: i for i, h in enumerate(hdr)}
        for r in ws.iter_rows(min_row=2, values_only=True):
            if not r or not r[col.get("Компания", 2)]:
                continue
            how = str(r[col["Как подано"]] or "") if "Как подано" in col else ""
            if how.startswith("JobRadar"):
                continue
            company, title = str(r[col["Компания"]]), str(r[col["Роль"]] or "")
            link = str(r[col["Ссылка"]] or "").strip() if "Ссылка" in col else ""
            status = str(r[col["Статус"]] or "") if "Статус" in col else ""
            date = str(r[col["Дата"]] or "")[:10] if "Дата" in col else ""
            outcome = OUT.get(status, "sent")
            nc = norm_company(company)
            with db.db() as con:
                # уже импортировано?
                if con.execute("SELECT 1 FROM jobs WHERE source='tracker' AND company=? AND title=?", (company, title)).fetchone() or _already_in_db(con, company, title, link):
                    continue
                # пометить совпадающие вакансии в базе как поданные
                for j in (con.execute("SELECT id, title, url FROM jobs WHERE dedup_key LIKE ? OR url=?", (nc + "|%", link or "-"))
                          if nc else []):  # пустая норма компании дала бы LIKE '|%' и пометила бы чужое
                    if j["url"] == link or title_similarity(j["title"], title) >= 0.85:
                        db.set_job_status(con, j["id"], "submitted", f"уже подано ({path.name})")
                url = link or f"tracker://{nc}/{norm_title(title).replace(' ', '-')}"
                if con.execute("SELECT 1 FROM jobs WHERE url=?", (url,)).fetchone():
                    url = f"{url}#tracker"
                cur = con.execute(
                    "INSERT INTO jobs(url, apply_url, dedup_key, company, title, location, salary, source, ats, found_at, status, status_reason, updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (url, link, f"{nc}|{norm_title(title)}#t", company, title, str(r[col.get("Локация", 5)] or ""),
                     str(r[col.get("Деньги (вакансия)", 6)] or ""), "tracker", how[:40], now_iso(),
                     "submitted", f"из таблицы {path.name}", now_iso()))
                con.execute("INSERT INTO applications(job_id, created_at, submitted_at, outcome, mode, asked, notes) VALUES(?,?,?,?,?,?,?)",
                            (cur.lastrowid, now_iso(), (date or now_iso()[:10]) + "T12:00:00+00:00", outcome, "tracker",
                             str(r[col.get("Я просил", 7)] or ""), "импорт из таблицы"))
                n += 1
    return n
