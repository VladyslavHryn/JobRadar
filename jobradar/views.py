"""Что показывает панель: данные четырёх разделов. Только чтение (кроме выбора недельной выборки)."""
from __future__ import annotations

import json
import random
import re
import time
from functools import lru_cache
from datetime import datetime, timedelta, timezone

from jobradar import accounts, db, mcp
from jobradar.config import CV_DIR, load_facts, load_profile, load_settings
from jobradar.i18n import ai_reasons
from jobradar.outbox import apply_email, can_send
from jobradar.profile import answers_bank
from jobradar.profile.drafts import drafts as draft_answers

SETTINGS_UI = ("per_company_total", "autopilot", "background_search", "tailor_cv", "telegram_enabled", "windows_toast", "autoapply_after_search", "daily_limit", "headless", "lang", "ai_provider", "filters", "filters_done", "blocked_companies", "max_age_days")
CODE_REASON = "нужен код из письма"


def rows(sql: str, args=()) -> list[dict]:
    with db.db() as con:
        return [dict(r) for r in con.execute(sql, args).fetchall()]


def links() -> list[dict]:
    """Что подключено: для строки на главной."""
    from jobradar import mail, telegram
    from jobradar.outbox import can_send
    from jobradar.profile import answerer
    s = load_settings()
    provider = s["ai_provider"]
    out = [{"name": {"codex": "ChatGPT", "claude": "Claude", "gemini": "Gemini"}.get(provider, "ИИ"), "on": bool(answerer.ai_status().get(provider))},
           {"name": "Gmail", "on": mail.TOKEN_PATH.exists(), "note": "" if can_send() or not mail.TOKEN_PATH.exists() else "только чтение"},
           {"name": "Telegram", "on": bool(telegram.configured() and s.get("telegram_enabled"))}]
    out += [{"name": v["name"], "on": mcp.connected(k), "note": "переподключи" if mcp.outdated(k) else ""} for k, v in mcp.SERVERS.items()]
    seen = db.kv_get("accounts", {})
    out += [{"name": v[0], "on": True, "note": "вход в окне"} for k, v in accounts.SITES.items() if k in seen and k not in mcp.SERVERS]
    return out


def today(task: dict) -> dict:
    """«Сегодня»: что происходит, итог прошлого запуска, ответы работодателей."""
    from jobradar import mail
    from jobradar.sources import registry
    with db.db() as con:
        last = con.execute("SELECT finished, stats FROM runs WHERE kind='go' ORDER BY id DESC LIMIT 1").fetchone()
        week = con.execute("SELECT COUNT(DISTINCT job_id) FROM applications WHERE datetime(submitted_at) >= datetime('now','-7 days')").fetchone()[0]
        ready = con.execute("SELECT COUNT(*) FROM jobs WHERE status='queued'").fetchone()[0]
        day = db.sent_today(con, only_auto=False)
    done_replies = set(db.kv_get("replies_done", []))  # нажал «Сделано»: больше не напоминаем
    alerts = [r for r in mail.replies(50) if r["kind"] in ("test", "interview") and r["message_id"] not in done_replies][:5]
    from jobradar.apply import live
    return {"task": task, "run": run_feed(task.get("started")) if task.get("running") else None, "windows": live.snapshot(), "last": {**json.loads(last["stats"]), "at": last["finished"]} if last else None, "sent_week": week,
            "sent_today": day, "ready": ready, "setup": setup_missing(load_profile()), "links": links(), "show_browser": not load_settings()["headless"], "filters_done": load_settings()["filters_done"], "filters": load_settings()["filters"], "blocked": load_settings()["blocked_companies"], "max_age": load_settings()["max_age_days"], "per_company": load_settings()["per_company_total"], "pulse": pulse(_submitted()), "alerts": alerts, "queue_count": len(my_queue()["items"]), "coverage": registry.coverage()}


def run_feed(started: float | None) -> dict | None:
    """Что происходит в идущем запуске: сколько найдено и отправлено и последние решения по вакансиям."""
    if not started:
        return None
    since = datetime.fromtimestamp(started, timezone.utc).isoformat()
    count = lambda stage, outcome: rows("SELECT COUNT(*) n FROM job_event WHERE ts_utc>=? AND stage=? AND outcome=?", (since, stage, outcome))[0]["n"]
    feed = rows("SELECT e.stage, e.outcome, j.company, j.title, j.status_reason FROM job_event e JOIN jobs j ON j.id=e.job_id "
                "WHERE e.ts_utc>=? AND e.stage IN ('ai_fit','fill','submit','reply') ORDER BY e.id DESC LIMIT 8", (since,))
    return {"started": started, "new": count("collected", "pass"), "yes": count("ai_fit", "pass"), "no": count("ai_fit", "reject"),
            "sent": count("submit", "pass"), "feed": feed}


def main_action(j: dict) -> tuple[str, str]:
    """(одно главное действие, причина одной фразой)."""
    from jobradar.apply import CODES
    st, why = j["status"], (j["status_reason"] or "").strip()
    if j["id"] in CODES:
        return "code", "Сайт прислал код на почту. Введи его, и отклик уйдёт."
    if st == "unconfirmed":
        if "код" in why:
            return "open", "Сайт просил код из письма, а его не ввели. Открою форму ещё раз."
        return "mark_sent", "Кнопку «Отправить» нажал, но сайт не подтвердил. Если на почте есть письмо, значит ушло."
    if st == "captcha":
        return "open", "Сайт просит капчу. Открою окно с заполненной формой, капчу пройдёшь ты."
    if st == "failed":
        return "open", "Форма не заполнилась. Открою её в окне."
    if st == "link_only" and why.startswith("ИИ не уверен"):
        tail = why[len("ИИ не уверен"):].strip(" :.")
        return "send", f"Не уверен, что подходит: {tail}." if tail and tail != "проверь вручную" else "Не уверен, что подходит. Посмотри и реши."
    if st in ("review", "manual_only"):
        return "open", why.split(";")[0][:160] or "Форма заполнена, проверь и отправь."
    return "site", why[:160] or "Подать можно только на сайте."


def signed(url: str | None) -> dict | None:
    """Если на сайте вакансии выполнен вход: {name, fill} для кнопок в очереди."""
    site = accounts.site_for(url)
    if not site or site not in db.kv_get("accounts", {}):
        return None
    return {"name": accounts.SITES[site][0], "fill": accounts.SITES[site][3]}


def my_queue() -> dict:
    """«Моя очередь»: только то, что программа не может сделать сама."""
    with db.db() as con:
        qs = [q for q in answers_bank.question_queue(con) if not q["done"]]
        js = [dict(r) for r in con.execute(
            "SELECT id, company, title, location, status, status_reason, description, COALESCE(NULLIF(apply_url,''), url) url, posted_at, found_at FROM jobs "
            "WHERE status IN ('link_only','manual_only','captcha','review','unconfirmed','failed') OR (status='filling' AND status_reason=?) "
            "ORDER BY (status='filling') DESC, COALESCE(posted_at, found_at) DESC", (CODE_REASON,))]
        no_form = [dict(r) for r in con.execute("SELECT id, company, title, url, description FROM jobs WHERE status='no_form' ORDER BY id DESC LIMIT 100")]
    asked = {i for q in qs for i in q["job_ids"]}
    items = []
    for j in js:
        if j["id"] in asked or (j["status"] == "review" and "режим без отправки" in (j["status_reason"] or "")):
            continue  # ждёт ответа на вопрос ниже или уже готова: отправит следующий запуск
        act, why = main_action(j)
        if act == "send" and db.is_aggregator(j["url"]):
            act = "site"
        items.append({"kind": "job", "id": j["id"], "title": j["title"], "company": j["company"] if j["company"] not in ("?", "Company") else "Компания не указана",
                      "location": j["location"], "url": j["url"], "action": "djinni" if mcp.djinni_id(j["url"]) and mcp.connected("djinni") else act, "email": apply_email(j["description"]), "account": signed(j["url"]), "why": why, "date": (j["posted_at"] or j["found_at"] or "")[:10]})
    written = draft_answers(qs)
    with db.db() as con:  # чтобы из вопроса можно было открыть саму анкету
        forms = {r["id"]: {"title": r["title"], "url": r["url"]} for r in con.execute(
            f"SELECT id, title, COALESCE(NULLIF(apply_url,''), url) url FROM jobs WHERE id IN ({','.join('?' * len(asked))})", list(asked))}
    questions = [{"kind": "question", "id": q["fingerprint"], "title": q["text"], "company": q["example_company"], "options": q["options"],
                  "blocked": q["blocked_jobs"], "jobs": q["job_ids"], "forms": [forms[x] for x in q["job_ids"] if x in forms][:3], "legal": q["risk"] == "legal", "suggest": q["suggest"] or written.get(q["fingerprint"], ""),
                  "drafted": not q["suggest"] and q["fingerprint"] in written} for q in qs]
    for j in no_form:
        j["account"] = signed(j["url"])
        j["email"] = apply_email(j.pop("description", ""))
    auto = load_settings()["autopilot"]
    if auto:  # «нажал, но сайт не подтвердил»: уже считается поданным, спрашивать не о чем
        items = [i for i in items if i["action"] != "mark_sent"]
    codes = [i for i in items if i["action"] == "code"]
    checked = [] if auto else sample()
    ai_reasons(items + checked)  # старые объяснения ИИ на языке панели
    return {"items": codes + questions + [i for i in items if i["action"] != "code"], "no_form": no_form, "sample": checked}


def sample() -> list[dict]:
    """Раз в неделю десять отсеянных на проверку: не выбрасывает ли фильтр лишнее."""
    week = time.strftime("%G-%V")
    cur = db.kv_get("filter_sample", {})
    if cur.get("week") != week:
        pool = rows("SELECT id, status_reason why FROM jobs WHERE status='filtered' AND datetime(found_at) >= datetime('now','-7 days') "
                    "AND status_reason NOT LIKE 'старше%' AND status_reason NOT LIKE '%закрыта%' AND status_reason NOT LIKE '%уже подано%'")
        if not pool:
            return []
        ai = [r["id"] for r in pool if r["why"].startswith("ИИ")]
        rest = [r["id"] for r in pool if not r["why"].startswith("ИИ")]
        cur = {"week": week, "ids": random.sample(ai, min(5, len(ai))) + random.sample(rest, min(5, len(rest)))}
        db.kv_set("filter_sample", cur)
    ids = cur.get("ids") or []
    return rows(f"SELECT id, company, title, location, status_reason why, url FROM jobs WHERE status='filtered' AND id IN ({','.join('?' * len(ids))})", ids) if ids else []


NOT_SENT = {"queued": "уйдут в следующий запуск", "review": "ждут твоего ответа", "captcha": "сайт просит капчу", "link_only": "нужен ты: сайт не пускает программу или она не уверена",
            "manual_only": "только вручную", "unconfirmed": "сайт не подтвердил отправку", "failed": "форма не заполнилась", "no_form": "есть только на агрегаторе, формы нет"}
_GROUPS = ((r"^ии:", "ИИ решил, что не подходит"), (r"подано", "уже подано"), (r"закрыт", "вакансия закрыта"), (r"опыт|senior|уров|джун", "нужен опыт"),
           (r"офис|гибрид|remote только|локац|город|стран|место|переезд", "не взять из Украины"), (r"старше|дат", "старая вакансия"), (r"не it|разметк|роль|вручную", "не IT"))


_ANSWERED = ("rejected", "interview", "test", "offer")
_GOOD = ("interview", "test", "offer")
_ROLES = {"dev": "Разработка", "qa": "Тестирование", "support": "Поддержка", "ops": "Админ и DevOps", "seo": "SEO", "data": "Данные",
          "electronics": "Электроника", "economics": "Экономика", "marketing": "Маркетинг", "design": "Дизайн", "operations": "Операции", "custom": "Свои должности"}


def _submitted() -> list[dict]:
    """По одной строке на вакансию, куда отклик ушёл."""
    return rows("SELECT a.submitted_at at, a.outcome, j.role_type, j.source, j.company, j.title FROM applications a JOIN jobs j ON j.id=a.job_id "
                "WHERE a.submitted_at IS NOT NULL AND a.id=(SELECT MIN(b.id) FROM applications b WHERE b.job_id=a.job_id AND b.submitted_at IS NOT NULL)")


def _local_day(iso: str):
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone().date()
    except ValueError:
        return None


def pulse(items: list[dict], days: int = 14) -> dict:
    """Отклики по дням и итоги: для плиток и графика."""
    today_ = datetime.now().astimezone().date()
    per = {today_ - timedelta(days=i): 0 for i in range(days - 1, -1, -1)}
    for i in items:
        d = _local_day(i["at"])
        if d in per:
            per[d] += 1
    out = {k: sum(1 for i in items if i["outcome"] == k) for k in ("sent", "rejected", "test", "interview", "offer")}
    return {"days": [{"d": d.isoformat(), "n": n} for d, n in per.items()], "total": len(items), "outcomes": out,
            "answered": sum(out[k] for k in _ANSWERED), "good": sum(out[k] for k in _GOOD)}


def _by(items: list[dict], key) -> list[dict]:
    g: dict[str, dict] = {}
    for i in items:
        row = g.setdefault(key(i), {"label": key(i), "n": 0, "answered": 0, "good": 0})
        row["n"] += 1
        row["answered"] += i["outcome"] in _ANSWERED
        row["good"] += i["outcome"] in _GOOD
    return sorted(g.values(), key=lambda r: -r["n"])


def stats() -> dict:
    """«Статистика»: что из отправленного работает."""
    items = _submitted()
    silent: dict[str, int] = {"до 3 дней": 0, "3–7 дней": 0, "1–2 недели": 0, "дольше 2 недель": 0}
    today_ = datetime.now().astimezone().date()
    for i in items:
        d = _local_day(i["at"])
        if i["outcome"] == "sent" and d:
            age = (today_ - d).days
            silent["до 3 дней" if age < 3 else "3–7 дней" if age <= 7 else "1–2 недели" if age <= 14 else "дольше 2 недель"] += 1
    source = {"tracker": "Подавал сам", "manual": "Добавил сам", "scrapebadger_google": "Google Jobs", "wwr": "We Work Remotely", "hn": "Hacker News"}
    with db.db() as con:
        boards = dict(con.execute("SELECT tier, COUNT(*) FROM boards GROUP BY tier").fetchall())
    return {"pulse": pulse(items, 30), "roles": _by(items, lambda i: _ROLES.get(i["role_type"] or "", "Другое")),
            "sources": _by(items, lambda i: source.get(i["source"], str(i["source"] or "?").title())),
            "silent": [{"label": k, "n": v} for k, v in silent.items()], "boards": boards}


@lru_cache(maxsize=50000)
def reason_group(r: str) -> str:
    x = (r or "").lower()
    return next((name for rx, name in _GROUPS if re.search(rx, x)), "другое")


def applications() -> dict:
    """«Отклики»: таблица, воронка за неделю и почему остальное не ушло."""
    from jobradar import mail
    from jobradar.profile.career import TAILORED
    ready_cv = {p.name for p in TAILORED.glob("*") if p.is_dir()} if TAILORED.exists() else set()
    replies = {m["job_id"]: m for m in reversed(mail.replies(500)) if m["kind"] in ("test", "interview", "rejection", "confirmation")}
    items = rows("SELECT a.id, a.job_id, a.submitted_at at, a.outcome, a.mode, a.asked, j.company, j.title, COALESCE(NULLIF(j.url,''), j.apply_url) url "
                 "FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.submitted_at IS NOT NULL AND a.id=(SELECT MIN(b.id) FROM applications b "
                 "WHERE b.job_id=a.job_id AND b.submitted_at IS NOT NULL) ORDER BY a.submitted_at DESC")
    for i in items:
        m = replies.get(i["job_id"])
        i["reply"] = {k: m[k] for k in ("kind", "subject", "deadline", "received_at", "message_id")} if m else None
        i["cv"] = str(i["job_id"]) in ready_cv
    # сравнение строк, а не datetime(found_at): иначе индекс не работает и вкладка читает всю базу
    since = f"found_at >= '{(datetime.now(timezone.utc) - timedelta(days=7)).isoformat()}'"
    sent7 = "datetime(submitted_at) >= datetime('now','-7 days')"
    fit = "status NOT IN ('filtered','unchecked','skipped')"
    away = " OR ".join(f"status_reason LIKE '{x}%'" for x in ("офис", "гибрид", "remote только", "локация", "страна", "нет признака удал"))
    with db.db() as con:
        def one(q):
            return con.execute(q).fetchone()[0]
        funnel = [["Нашёл", one(f"SELECT COUNT(*) FROM jobs WHERE {since}")],
                  ["Удалённо из Украины", one(f"SELECT COUNT(*) FROM jobs WHERE {since} AND NOT (status='filtered' AND ({away}))")],
                  ["Подходят", one(f"SELECT COUNT(*) FROM jobs WHERE {since} AND {fit}")],
                  ["Есть форма", one(f"SELECT COUNT(*) FROM jobs WHERE {since} AND {fit} AND status NOT IN ('no_form','link_only')")],
                  ["Отправлено", one(f"SELECT COUNT(DISTINCT job_id) FROM applications WHERE {sent7}")],
                  ["Ответили", one(f"SELECT COUNT(DISTINCT job_id) FROM applications WHERE outcome IN ('rejected','interview','test','offer') AND {sent7}")]]
        waiting = con.execute(f"SELECT status, COUNT(*) FROM jobs WHERE status IN ({','.join('?' * len(NOT_SENT))}) GROUP BY status", list(NOT_SENT)).fetchall()
        cut: dict[str, int] = {}
        for r in con.execute(f"SELECT status_reason, COUNT(*) FROM jobs WHERE +status='filtered' AND {since} GROUP BY status_reason"):
            g = reason_group(r[0])
            cut[g] = cut.get(g, 0) + r[1]
    return {"items": items, "funnel": funnel, "not_sent": [{"label": NOT_SENT[r[0]], "n": r[1]} for r in waiting],
            "rejected": sorted(({"label": k, "n": v} for k, v in cut.items()), key=lambda x: -x["n"])}


def setup_missing(p: dict) -> list[str]:
    """Чего не хватает новому человеку, чтобы отклики вообще уходили."""
    from jobradar.profile import answerer
    miss = [label for key, label in (("first_name", "имя"), ("last_name", "фамилия"), ("email", "почта"), ("phone", "телефон"), ("city", "город"),
                                     ("english", "уровень английского"), ("stack", "навыки")) if not (p.get(key) or (key == "english" and p.get("languages")))]
    if not load_facts().strip():
        miss.append("факты обо мне")
    if not (CV_DIR / "dev.pdf").exists():
        miss.append("резюме dev.pdf")
    provider = load_settings()["ai_provider"]
    if not answerer.ai_status().get(provider):
        miss.append({"codex": "ИИ (Codex CLI)", "claude": "ИИ (Claude)", "gemini": "ИИ (ключ Gemini)"}.get(provider, "ИИ"))
    return miss


def profile() -> dict:
    """«Профиль»: данные для анкет, ответы, резюме, подключения."""
    from jobradar import mail, telegram
    s = load_settings()
    from jobradar.profile import answerer
    return {"mcp": {k: mcp.connected(k) for k in mcp.SERVERS}, "mcp_old": {k: mcp.outdated(k) for k in mcp.SERVERS}, "accounts": accounts.state(), "ai": answerer.ai_status(), "profile": load_profile(), "facts": load_facts(), "settings": {k: s[k] for k in SETTINGS_UI},
            "answers": [{"key": e["key"], "question": e.get("question") or e["key"], "answer": e["answer"],
                         "legal": e.get("kind") == "legal" or e["key"] in answers_bank.LEGAL_KEYS, "auto_ok": bool(e.get("auto_ok"))} for e in answers_bank.load()],
            "cv": sorted(f.name for f in CV_DIR.glob("*.pdf")),
            "gmail": {"client": mail.CLIENT_PATH.exists(), "connected": mail.TOKEN_PATH.exists(), "send": can_send()},
            "telegram": {"configured": telegram.configured()}}
