"""Отклик на вакансию: открыть форму, заполнить, предполётная проверка, отправить или отложить."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import traceback

from jobradar import db
from jobradar import filter as filters
from jobradar.profile import answerer
from jobradar.profile.answers_bank import AI_BAN, canonical_key
from jobradar.config import BROWSER_PROFILE, LOGS, SHOTS, load_profile, load_settings
from jobradar.util import day_start_utc, norm_company, now_iso
from jobradar.apply import base

log = logging.getLogger("jobradar.apply")

TEST_PROFILE_PATCH = {  # для демо: тестовые данные, отправка запрещена
    "first_name": "Test", "last_name": "Testov", "full_name": "Test Testov", "preferred_name": "Test",
    "email": "test.jobradar@example.com", "phone": "+380 00 000 0000", "linkedin": "https://www.linkedin.com/in/example",
    "github": "https://github.com/example", "portfolio": "https://example.com",
}


CLICK_MARK = db.CLICK_MARK  # маркер в applications.notes: кнопка отправки нажата, исход мог быть любым


def company_sent(con, company, days: int) -> int:
    """Отклики на компанию за N дней по единому ключу компании и алиасам (company: строка или вакансия).
    Нажатые «Отправить» без подтверждения считаются отправленными."""
    return db.sent_to_company(con, company, days)


def clicked_unconfirmed_today(con) -> int:
    """Нажатия «Отправить» без подтверждения сегодня: считаем их в лимит, они могли уйти."""
    return con.execute("SELECT COUNT(*) FROM applications WHERE submitted_at IS NULL AND notes LIKE ? "
                       "AND datetime(created_at) >= datetime(?)",
                       (CLICK_MARK + "%", day_start_utc())).fetchone()[0]


_SLOT_LOCK = threading.Lock()
_INFLIGHT = {"n": 0, "companies": {}}


def reserve_slot(job: dict, s: dict) -> str | None:
    """Атомарно занять слот отправки: дневной лимит и лимиты на компанию с учётом форм, которые сейчас в полёте.
    None = слот занят за нами (потом release_slot), иначе текст причины отказа."""
    with _SLOT_LOCK, db.db() as con:
        cks = _slot_keys(con, job)
        if s["daily_limit"] and db.sent_today(con) + clicked_unconfirmed_today(con) + _INFLIGHT["n"] >= s["daily_limit"]:  # 0 = без лимита
            return f"дневной лимит {s['daily_limit']} исчерпан"
        inflight_c = max([_INFLIGHT["companies"].get(k, 0) for k in cks] or [0])
        why = db.company_limit_reasons(con, job, s, inflight_c)
        if why:
            return why[0]
        _INFLIGHT["n"] += 1
        for k in cks:
            _INFLIGHT["companies"][k] = _INFLIGHT["companies"].get(k, 0) + 1
    return None


def _slot_keys(con, job: dict) -> list[str]:
    """Ключи компании для учёта форм в полёте (единый ключ + алиасы), без пустых."""
    return sorted(db.canon_keys(con, db.company_keys(job)))


def release_slot(job: dict) -> None:
    try:
        with db.db() as con:
            cks = _slot_keys(con, job)
    except Exception:
        cks = db.company_keys(job)
    with _SLOT_LOCK:
        _INFLIGHT["n"] = max(0, _INFLIGHT["n"] - 1)
        for k in cks:
            c = _INFLIGHT["companies"].get(k, 0) - 1
            if c > 0:
                _INFLIGHT["companies"][k] = c
            else:
                _INFLIGHT["companies"].pop(k, None)


def _visible_inputs(page) -> int:
    """Сколько видимых полей ввода на странице (для сравнения до/после клика). Ошибка -> -1 (неизвестно)."""
    try:
        return int(page.evaluate(
            "() => [...document.querySelectorAll('input:not([type=hidden]):not([type=submit]):not([type=button]), textarea, select')]"
            ".filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 "
            "&& getComputedStyle(e).visibility !== 'hidden'; }).length"))
    except Exception:
        return -1


def collect_evidence(page, new_responses: list[dict], start_url: str, baseline: str, fields_before: int) -> dict:
    """Улики исхода после клика «Отправить». Только host+path+status POST-ответов и счётчики: без тел, query и ПДн."""
    import urllib.parse as up

    def hp(u: str) -> str:
        p = up.urlsplit(u or "")
        return f"{p.netloc}{p.path}"[:160]

    ev: dict = {"posts": [{"url": hp(r.get("url")), "status": r.get("status")} for r in new_responses[-12:]]}
    try:
        ev["url_after"] = hp(page.url)
        ev["url_changed"] = page.url != start_url
        ev["success_url"] = bool(ev["url_changed"] and base.SUCCESS_URL.search(page.url))
    except Exception:
        ev.update(url_after="", url_changed=False, success_url=False)
    try:
        ev["new_success_phrase"] = bool(base._hits(base.page_text(page)[:20000]) - base._hits((baseline or "")[:20000]))
    except Exception:
        ev["new_success_phrase"] = False
    after = _visible_inputs(page)
    ev["fields_before"], ev["fields_after"] = fields_before, after
    ev["form_gone"] = fields_before > 0 and after == 0
    try:
        ev["invalid_count"] = page.locator("[aria-invalid=true]").count()
    except Exception:
        ev["invalid_count"] = 0
    ev["post_statuses"] = [int(p["status"]) for p in ev["posts"] if isinstance(p.get("status"), int)]
    return ev


def classify_submit(evidence: dict) -> str:
    """Вердикт по уликам: 'confirmed' | 'rejected_validation' | 'unconfirmed'. Чистая функция, только для записи в БД:
    статус «подано» по-прежнему ставят строгие проверки (response_ok / submitted_ok), этот вердикт их не ослабляет.
    - rejected_validation: есть [aria-invalid=true] или POST с 4xx (в т. ч. 422);
    - confirmed: POST 2xx и (новая фраза успеха или страница thanks/confirmation или форма исчезла);
    - иначе unconfirmed (в т. ч. 5xx, нет POST): автоповтора нет."""
    ev = evidence or {}
    st = [int(x) for x in ev.get("post_statuses") or [] if str(x).isdigit()]
    ok2 = any(200 <= x < 300 for x in st)
    strong = bool(ev.get("new_success_phrase") or ev.get("success_url"))
    if (ev.get("invalid_count") or 0) > 0:
        return "rejected_validation"
    if ok2 and strong:
        return "confirmed"
    if any(400 <= x < 500 for x in st):
        return "rejected_validation"
    if ok2 and ev.get("form_gone"):
        return "confirmed"
    return "unconfirmed"


def manual_evidence(page, new_responses: list[dict], start_url: str, baseline: str, fields_before: int) -> dict | None:
    """Улики после ручной отправки (keep_open). Страница закрыта или недоступна -> None (не падаем).
    Статус не меняет: только запись в applications.server_response."""
    try:
        if page is None or page.is_closed():
            return None
        ev = collect_evidence(page, new_responses, start_url, baseline, fields_before)
        ev["verdict"] = classify_submit(ev)
        ev["manual"] = True
        return ev
    except Exception:
        return None


def format_server_response(responses: list[dict], evidence: dict | None):
    """Значение для applications.server_response: с уликами {"responses","evidence"}, без них просто список."""
    return {"responses": responses[-5:], "evidence": evidence} if evidence else responses[-5:]


def _mark_clicked(app_id: int) -> None:
    with db.db() as con:
        con.execute("UPDATE applications SET notes=? WHERE id=?", (CLICK_MARK + now_iso(), app_id))


def _mark_submitted(app_id: int, job_id: int) -> None:
    """Записать успех сразу после его определения, до скриншотов и закрытия браузера."""
    with db.db() as con:
        con.execute("UPDATE applications SET submitted_at=?, outcome='sent' WHERE id=? AND submitted_at IS NULL", (now_iso(), app_id))
        db.set_job_status(con, job_id, "submitted", "")


def _launch(pw, headless: bool, ephemeral: bool = False):
    """Persistent Chromium; если браузер пропал или профиль занят, одна попытка починить.
    ephemeral: отдельный чистый браузер без общего профиля (фоновый автоотклик, несколько форм параллельно)."""
    if ephemeral and headless:
        b = pw.chromium.launch(headless=True)
        return b.new_context(locale="en-US", viewport={"width": 1280, "height": 900})
    if ephemeral:  # фон + видимое окно: отдельный браузер на каждую форму, без общего профиля (иначе 3 окна дерутся за один профиль и не открываются)
        b = pw.chromium.launch(headless=False, args=["--window-size=1280,900"])
        return b.new_context(locale="en-US", no_viewport=True)  # страница по размеру окна: иначе низ с кнопкой и капчей уходит за экран
    if headless:
        kw = dict(headless=True, locale="en-US", viewport={"width": 1280, "height": 900})
    else:
        # видимое окно: страница подстраивается под реальный размер окна, ничего не обрезается (капча, кнопки)
        kw = dict(headless=False, locale="en-US", no_viewport=True, args=["--start-maximized"])
    try:
        return pw.chromium.launch_persistent_context(str(BROWSER_PROFILE), **kw)
    except Exception as e:
        msg = str(e)
        if "Executable doesn't exist" in msg:
            import subprocess, sys
            subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], capture_output=True, timeout=600)
        elif "user data directory is already in use" in msg.lower() or "ProcessSingleton" in msg:
            time.sleep(20)  # профилем пользуется другой прогон (например, вторая панель)
        else:
            raise
        return pw.chromium.launch_persistent_context(str(BROWSER_PROFILE), **kw)


class CaptchaWall(Exception):
    pass


class NoFormSite(Exception):
    """Страница агрегатора без формы отклика (JobLeads и т. п.): подавать надо на сайте работодателя."""


NO_FORM_HOSTS = re.compile(r"(?:^|\.)(jobleads\.com|talent\.com|ziprecruiter\.com|jooble\.org|learn4good\.com|builtin\.com|remoterocketship\.com)$", re.I)


def form_url(job: dict) -> str:
    from jobradar.sources.common import detect_ats
    ats, slug, jid = job.get("ats"), job.get("ats_slug"), job.get("ats_job_id")
    url = job.get("url") or ""
    if detect_ats(url) != ats and job.get("apply_url"):
        url = job["apply_url"]  # вакансия с борда, форма найдена на ATS
    if ats == "greenhouse" and slug and jid:
        host = "job-boards.eu.greenhouse.io" if ".eu." in url else "job-boards.greenhouse.io"
        return f"https://{host}/{slug}/jobs/{jid}"
    if ats == "lever":
        return job.get("apply_url") or url.rstrip("/") + "/apply"
    if ats == "ashby" and slug and jid:
        return f"https://jobs.ashbyhq.com/{slug}/{jid}/application"
    if ats == "workable" and "//jobs.workable.com/view/" in url:
        return url  # общая доска Workable: анкета открывается на этой же странице кнопкой Apply now
    if ats == "workable":
        return re.sub(r"(?:/apply)+/?$", "", url.rstrip("/")) + "/apply/"  # apply_url уже может оканчиваться на /apply/: не удваиваем
    if ats == "breezy":
        return re.sub(r"(?:/apply)+/?$", "", url.rstrip("/")) + "/apply"
    if ats == "personio" and "/job/" in url:
        return re.sub(r"/apply/?$", "", url.split("?")[0].split("#")[0].rstrip("/")) + "/apply"
    if ats == "teamtailor" and "/jobs/" in url:
        return re.sub(r"/applications/new/?$", "", url.split("?")[0].rstrip("/")) + "/applications/new"
    if ats == "recruitee" and "/o/" in url:
        return re.sub(r"/c/new/?$", "", url.split("?")[0].rstrip("/")) + "/c/new"
    return job.get("apply_url") or url


def with_salary(job: dict) -> dict:
    """Workable отдаёт вилку только на странице самой вакансии, в общем списке её нет: без неё просили бы свой минимум."""
    m = re.search(r"//jobs\.workable\.com/view/([\w-]+)", job.get("apply_url") or job.get("url") or "")
    if not m or job.get("salary"):
        return job
    from jobradar.sources.common import salary_str
    from jobradar.util import get_json
    try:
        d = get_json(f"https://jobs.workable.com/api/v1/jobs/{m[1]}", retries=0, timeout=10)
        money = salary_str(d.get("salaryFrom"), d.get("salaryTo"), d.get("salaryCurrencyIsoCode"), d.get("salaryFrequency"))
    except Exception as e:
        log.info("вилка Workable: %s", e)
        return job
    if not money:
        return job
    with db.db() as con:
        con.execute("UPDATE jobs SET salary=? WHERE id=?", (money, job["id"]))
    return {**job, "salary": money}


def with_description(page, ctx, job: dict, tr) -> dict:
    """Без описания резюме и письмо под вакансию не написать: берём текст с открытой страницы или со страницы вакансии."""
    from jobradar.filter.agent import clean
    if len(clean(job.get("description"))) >= 400:
        return job
    words = set(re.findall(r"\w{4,}", (job.get("title") or "").lower()))

    def fits(t: str) -> bool:  # не список вакансий и не заглушка: длинный текст, где есть слова из названия
        low = t.lower()
        return len(t) >= 1200 and sum(w in low for w in words) >= max(1, len(words) // 2)
    text = base.page_text(page)
    if not fits(text):
        text = ""
        base_url = re.sub(r"/(?:apply|application)/?(?=$|[?#])", "", job.get("url") or "")
        if base_url and base_url.rstrip("/") != page.url.rstrip("/"):
            p2 = ctx.new_page()
            try:
                p2.goto(base_url, wait_until="domcontentloaded", timeout=30000)
                p2.wait_for_timeout(1500)
                text = base.page_text(p2)
            except Exception as e:
                tr(f"страница вакансии не открылась: {str(e)[:80]}")
            finally:
                p2.close()
    if not fits(text):
        tr("описания вакансии нет: резюме пойдёт обычное")
        return job
    text = text[:15000]
    with db.db() as con:
        con.execute("UPDATE jobs SET description=? WHERE id=? AND length(COALESCE(description,'')) < 400", (text, job["id"]))
    tr(f"описание взял со страницы: {len(text)} знаков")
    return {**job, "description": text}


def open_form(page, job: dict, url: str) -> None:
    """Открыть форму отклика. Greenhouse, встроенный в сайт компании, открываем напрямую; есть кнопка «Apply»: нажимаем."""
    page.goto(url, wait_until="domcontentloaded", timeout=45000)
    try:
        page.wait_for_load_state("networkidle", timeout=12000)
    except Exception:
        pass
    if job.get("ats") == "greenhouse" and job.get("ats_slug") and job.get("ats_job_id") and "greenhouse.io" not in page.url:
        page.goto(f"https://boards.greenhouse.io/embed/job_app?for={job['ats_slug']}&token={job['ats_job_id']}",
                  wait_until="domcontentloaded", timeout=45000)
        try:
            page.wait_for_load_state("networkidle", timeout=10000)
        except Exception:
            pass
    base.dismiss_cookies(page)


CODES: dict[int, dict] = {}  # вакансии, где сайт ждёт код из письма: id -> {event, code, until}
CODE_WAIT_S = 15 * 60


def give_code(job_id: int, code: str) -> bool:
    """Код из письма ввёл пользователь (в панели или Telegram)."""
    c = CODES.get(int(job_id))
    if not c or not code.strip():
        return False
    c["code"] = code.strip()
    c["event"].set()
    return True


def _await_code(job: dict, tr) -> str | None:
    """Сайт просит код из письма. Форма остаётся открытой, ждём код от пользователя до 15 минут."""
    c = CODES[job["id"]] = {"event": threading.Event(), "code": None, "until": time.time() + CODE_WAIT_S}
    tr("сайт просит код из письма: жду его от тебя")
    with db.db() as con:
        con.execute("UPDATE jobs SET status_reason=?, updated_at=? WHERE id=?", ("нужен код из письма", now_iso(), job["id"]))
    try:
        from jobradar import telegram
        telegram.code_request(job)
    except Exception as e:
        log.warning("code request: %s", type(e).__name__)
    try:
        c["event"].wait(CODE_WAIT_S)
        return c["code"]
    finally:
        CODES.pop(job["id"], None)


def _new_application(job_id: int, mode: str) -> int:
    with db.db() as con:
        cur = con.execute("INSERT INTO applications(job_id, created_at, mode) VALUES(?,?,?)", (job_id, now_iso(), mode))
        return cur.lastrowid


def _latest_overrides(job_id: int) -> dict:
    with db.db() as con:
        r = con.execute("SELECT fields FROM applications WHERE job_id=? AND fields IS NOT NULL AND fields <> '[]' "
                        "ORDER BY id DESC LIMIT 1", (job_id,)).fetchone()
    if not r or not r["fields"]:
        return {}
    out = {}
    for f in json.loads(r["fields"]):
        if f.get("override") not in (None, ""):
            out[f["label"]] = f["override"]
    return out


def settle_checkbox_groups(fields: list[dict]) -> None:
    """Чекбоксы с одной подписью = один вопрос. Если в группе что-то отмечено, остальные не нужны."""
    groups: dict[str, list[dict]] = {}
    for f in fields:
        if f.get("type") == "checkbox" and f.get("label"):
            groups.setdefault(f["label"], []).append(f)
    for items in groups.values():
        if len(items) < 2:
            continue
        if any(x.get("filled") and (x.get("answer") or {}).get("value") not in (None, "", "No") for x in items):
            for x in items:
                if not x.get("filled") or (x.get("answer") or {}).get("value") in (None, ""):
                    x["required"] = False
                    a = x.get("answer") or {}
                    if a.get("needs_human"):
                        x["answer"] = {**a, "needs_human": False, "reason": "в группе уже отмечен вариант"}


_HARD = ("опыт", "офис", "гибрид", "локация", "remote только", "нет признака удалёнки")


def hard_reject(job: dict, s: dict) -> str | None:
    """Описание часто подтягивается только при открытии формы: перепроверяем место и опыт (Newsela «Remote - US», 4+ лет)."""
    if job.get("source") in ("manual", "tracker"):
        return None
    from jobradar.sources import uafriendly
    d = dict(job)
    with db.db() as con:  # те же сведения, что при сборе: без них роль, открытая в разных частях света, выглядит как «только Испания»
        d["_places"] = db.role_places(con, d.get("company") or "", d.get("title") or "", d.get("url") or "")
    d["_ua_friendly"] = uafriendly.is_friendly(d.get("company") or "")
    ok, why = filters.check(d, s.get("max_age_days", 30), s.get("relaxed_location", True))
    return why if not ok and why.startswith(_HARD) else None


def preflight(fields: list[dict], job: dict, s: dict, ai_banned: bool, force: bool, auto: bool = False) -> list[str]:
    b = []
    settle_checkbox_groups(fields)
    marked = any(f.get("required") for f in fields)
    for f in fields:
        a = f.get("answer") or {}
        if a.get("needs_human") and not f.get("required") and marked:
            continue  # форма помечает обязательные поля, а это не из них: оставляем пустым
        if a.get("needs_human") and f.get("type") == "file":  # словами на это не ответить: файл прикладывает человек в открытой анкете
            b.append(f"приложи файл: «{f['label'][:90]}»")
        elif a.get("needs_human"):
            b.append(f"нужен ответ: «{f['label'][:90]}» ({a.get('reason', '')})")
        elif f.get("required") and not f.get("filled"):
            b.append(f"не заполнено обязательное: «{f['label'][:90]}» {f.get('error', '')}")
    if not force and (job.get("score") or 0) < s["score_threshold"]:
        b.append(f"скоринг {job.get('score')} < порога {s['score_threshold']}")
    with db.db() as con:
        if s["daily_limit"] and db.sent_today(con) + clicked_unconfirmed_today(con) >= s["daily_limit"]:  # 0 = без лимита
            b.append(f"дневной лимит {s['daily_limit']} исчерпан")
        b += db.company_limit_reasons(con, job, s)  # единый ключ компании, алиасы, неподтверждённые нажатия, кулдаун
    if auto and not force and "ИИ: подходит" not in (job.get("score_reasons") or ""):
        b.append("автоотправка: локация/уровень не подтверждены ИИ-проверкой («ИИ: подходит» нет)")
    return b


def is_bank_question(f: dict, a: dict) -> bool:
    """В банк попадает только вопрос, который правда ждёт ответа пользователя: не стандартное поле,
    не файл, не техническая ошибка заполнения и не запрет на ИИ."""
    label = (f.get("label") or "").strip()
    if not label or f.get("type") == "file" or not a.get("needs_human"):
        return False
    if a.get("key") in ("ai_ban", "aux_checkbox", "resume", "cover_letter") or AI_BAN.search(label):
        return False
    return answerer.std_key(label) is None


_IDENTITY_KEYS = {"first_name", "last_name", "full_name", "preferred_name", "email", "phone"}


def looks_like_application(fields: list[dict]) -> bool:
    """Форма отклика всегда просит контакты или резюме. Страница с одними чекбоксами и строкой поиска (фильтры списка вакансий) формой не является."""
    for f in fields:
        if f.get("type") in ("file", "email", "tel"):
            return True
        if answerer.std_key(f.get("label") or "") in _IDENTITY_KEYS:
            return True
    return False


def _fill_pass(page, job, profile, overrides, ai_banned, cv, done_ids: set, test_profile: bool = False) -> list[dict]:
    results = []
    win = live.LIVE.get(job.get("id"))
    for f in base.collect_fields(page):
        if win and win.taken():
            return results  # окно забрал пользователь: больше ничего не трогаем
        sig = f"{f['type']}|{f.get('name') or ''}|{f['label']}"
        if f["id"] in done_ids or sig in done_ids:
            continue
        done_ids.update((f["id"], sig))
        t0 = time.time()
        if f["type"] == "combobox" and not f.get("options"):
            f["options"] = base.combobox_options(page, f)
            # длинные списки (страны, города) — свободный ввод с подсказками, не выбор из enum
            if len(f["options"]) > 40:
                f["free_combo"] = True
        opts_for_answer = [] if f.get("free_combo") else f.get("options")
        f2 = dict(f, options=opts_for_answer)
        t1 = time.time()
        a = base.answer_for(f2, job, profile, overrides, ai_banned)
        t2 = time.time()
        if overrides.get(f.get("label")) not in (None, ""):
            f["override"] = overrides[f["label"]]  # ответ пользователя живёт и в следующих заполнениях
        f["required"] = f2.get("required", f.get("required"))
        f["answer"] = a
        if a.get("source") == "skip" or (a.get("value") in (None, "") and not f.get("required")):  # необязательный файл без ответа тоже пропуск
            f["filled"] = False
        elif a.get("needs_human"):
            f["filled"] = False
        elif win and win.taken():
            return results  # забрал, пока ИИ думал над ответом
        else:
            if win:
                win.show("Заполняю: " + (f["label"] or "поле")[:60])
            ok, err = base.fill_one(page, f, a.get("value"), cv)
            f["filled"], f["error"] = ok, err
            if ok and f["type"] == "file" and a.get("value") == "__cv__":
                # Ashby/Greenhouse после загрузки CV часто перерисовывают форму («autofill from resume»):
                # старые ссылки на элементы протухают, поэтому ждём и собираем поля заново.
                try:
                    page.wait_for_load_state("networkidle", timeout=8000)
                except Exception:
                    pass
                time.sleep(2.5)
                results.append(f)
                results.append({"__restart__": True})
                return results
        if not test_profile and is_bank_question(f, a):
            key, canon = canonical_key(f["label"])
            with db.db() as con:
                db.record_question(con, key, f["label"], a.get("kind") or "", job["company"])
        f["ms"] = [int((t1 - t0) * 1000), int((t2 - t1) * 1000), int((time.time() - t2) * 1000)]  # варианты / ответ / ввод
        results.append(f)
    return results


import threading
from jobradar.apply import live
BROWSER_LOCK = threading.Lock()  # один persistent-профиль Chromium: фоновый автоотклик и клики пользователя по очереди
BG_PARALLEL = 2  # на ноутбуке пользователя (14 ГБ) четыре окна шли впритык
BG_SEM = threading.Semaphore(BG_PARALLEL)
USER_WAITING = [0]  # сколько действий пользователя ждут браузер: фоновый автоотклик в это время не берёт новую вакансию


def apply_job(job: dict, mode: str = "fill", headed: bool | None = None, force: bool = False,
              test_profile: bool = False, keep_open: bool = False, background: bool = False, attended: bool = False) -> dict:
    """background=True: фоновый автоотклик. Он уступает браузер, если ждёт клик пользователя.
    attended=True: пользователь сам нажал «Откликнуться» и сидит рядом: не вышло отправить, видимое окно остаётся ему."""
    if background:
        while USER_WAITING[0] > 0:
            time.sleep(1)
    else:
        USER_WAITING[0] += 1
    if background and not keep_open and (headed is None or not headed):
        with BG_SEM:  # фон: свой чистый браузер на каждую форму, до BG_PARALLEL одновременно
            return _apply_job(job, mode, headed, force, test_profile, keep_open, ephemeral=True, attended=attended)
    try:
        BROWSER_LOCK.acquire()
    finally:
        if not background:
            USER_WAITING[0] -= 1
    try:
        return _apply_job(job, mode, headed, force, test_profile, keep_open)
    finally:
        BROWSER_LOCK.release()


def _apply_job(job: dict, mode: str = "fill", headed: bool | None = None, force: bool = False,
              test_profile: bool = False, keep_open: bool = False, ephemeral: bool = False, attended: bool = False) -> dict:
    """mode: fill — заполнить без отправки; auto — отправить, если прошла проверка.
    keep_open: оставить видимое окно (капча / ручная правка) и ждать, пока пользователь отправит."""
    from playwright.sync_api import sync_playwright

    s = load_settings()
    profile = load_profile()
    if test_profile:
        profile = {**profile, **TEST_PROFILE_PATCH}
        mode = "fill"  # с тестовыми данными никогда не отправляем
    headless = s.get("headless", True) if headed is None else not headed
    with db.db() as con:  # уже подано (в т. ч. двойной клик): не открывать форму второй раз и не затирать статус
        if con.execute("SELECT 1 FROM applications WHERE job_id=? AND submitted_at IS NOT NULL", (job["id"],)).fetchone():
            return {"app_id": None, "status": "submitted", "blockers": ["уже подано"], "url": job.get("url")}
        # та же роль в той же компании под другой ссылкой (дубль на другом борде): второй раз не подаём
        same = con.execute("SELECT 1 FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.submitted_at IS NOT NULL "
                           "AND j.dedup_key=? AND j.id<>?", (job.get("dedup_key") or "", job["id"])).fetchone()
        if same and job.get("dedup_key"):
            db.set_job_status(con, job["id"], "submitted", "уже подано на эту роль (другая ссылка)")
            return {"app_id": None, "status": "submitted", "blockers": ["уже подано на эту роль"], "url": job.get("url")}
        if mode == "auto" and not force and con.execute(
                "SELECT 1 FROM applications WHERE job_id=? AND notes LIKE ?", (job["id"], CLICK_MARK + "%")).fetchone():
            # иначе вакансия вечно висит «к отправке» и человеку её не показывают
            db.set_job_status(con, job["id"], "unconfirmed", "прервано после нажатия отправки: проверь вручную")
            return {"app_id": None, "status": "unconfirmed", "url": job.get("url"),
                    "blockers": ["кнопка отправки уже нажималась, исход не подтверждён: проверь вручную"]}
        # атомарный захват: двое (автоотклик и клик пользователя) не заполняют одну вакансию одновременно
        cur0 = con.execute("SELECT status, status_reason FROM jobs WHERE id=?", (job["id"],)).fetchone()
        if not cur0:
            return {"app_id": None, "status": "busy", "blockers": ["вакансии нет в базе"], "url": job.get("url")}
        prev_status, prev_reason = cur0["status"], cur0["status_reason"]
        allowed = ("queued", "review") if (mode == "auto" and not force) else None
        if allowed:
            cap = con.execute("UPDATE jobs SET status='filling', status_reason=?, updated_at=? WHERE id=? AND status=? AND status IN (?,?)",
                              (form_url(job), now_iso(), job["id"], prev_status, *allowed))
        else:
            cap = con.execute("UPDATE jobs SET status='filling', status_reason=?, updated_at=? WHERE id=? AND status=? "
                              "AND status NOT IN ('filling','submitted')", (form_url(job), now_iso(), job["id"], prev_status))
        if cap.rowcount != 1:
            return {"app_id": None, "status": "busy", "url": job.get("url"),
                    "blockers": [f"вакансия уже занята или в статусе «{prev_status}»: пропуск"]}
    app_id = _new_application(job["id"], mode)
    overrides = _latest_overrides(job["id"])
    cv = None
    win = live.LIVE[job["id"]] = live.Window(job)
    url = form_url(job)
    shot_before = SHOTS / f"app{app_id}_before.png"
    shot_after = SHOTS / f"app{app_id}_after.png"
    responses: list[dict] = []
    trace: list[str] = []  # хронология для диагностики «почему окно закрылось / форма вылетела»
    crash: dict = {}

    def tr(msg: str) -> None:
        trace.append(f"{time.strftime('%H:%M:%S')} {msg}"[:300])
    result = {"app_id": app_id, "status": "failed", "blockers": [], "url": url}
    fields: list[dict] = []
    clicked = confirmed = False
    evidence: dict = {}  # улики после нажатия «Отправить» (без тел ответов и ПДн)
    slot_held = gave_slot = False
    try:
        with sync_playwright() as pw:
            ctx = _launch(pw, headless, ephemeral)
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                win.attach(page, not headless)

                def on_resp(r):
                    try:
                        if r.request.method == "POST" and r.request.resource_type in ("xhr", "fetch", "document"):
                            e = {"url": r.url[:200], "status": r.status}
                            if base.SUBMIT_CALL.search(r.url):
                                try:
                                    e["body"] = r.text()[:3000]
                                except Exception:
                                    e["body"] = ""
                            responses.append(e)
                    except Exception:
                        pass
                page.on("response", on_resp)
                tr(f"старт: {mode}, headless={headless}, ephemeral={ephemeral}")
                try:  # кто закрыл окно: страница, контекст, весь браузер или краш рендерера
                    page.on("close", lambda *_: tr("событие: страница закрыта"))
                    page.on("crash", lambda *_: tr("событие: рендерер страницы упал (crash)"))
                    page.on("pageerror", lambda e: tr(f"js-ошибка страницы: {str(e)[:120]}"))
                    page.on("framenavigated", lambda f: tr(f"переход: {f.url[:120]}") if f == page.main_frame else None)
                    ctx.on("close", lambda *_: tr("событие: контекст браузера закрыт"))
                    if ctx.browser:
                        ctx.browser.on("disconnected", lambda *_: tr("событие: браузер отключился (закрыт целиком или убит)"))
                except Exception as e:
                    tr(f"не удалось подписаться на события: {e}")
                open_form(page, job, url)
                win.show("Открыл анкету")
                if attended:
                    win.raise_window()
                real = base.resolve_board(page, ctx)
                if real:
                    from jobradar.sources.common import detect_ats
                    ats = detect_ats(real)
                    fixed = form_url({**job, "ats": ats, "url": real, "apply_url": real, "ats_slug": None})
                    if fixed != page.url:
                        page.goto(fixed, wait_until="domcontentloaded", timeout=45000)
                    url = page.url
                    with db.db() as con:
                        con.execute("UPDATE jobs SET apply_url=?, ats=? WHERE id=?", (url, ats, job["id"]))
                    job = {**job, "ats": ats, "apply_url": url}
                    try:
                        page.wait_for_load_state("networkidle", timeout=10000)
                    except Exception:
                        pass
                from urllib.parse import urlparse as _up
                _host = _up(page.url).hostname or ""
                if NO_FORM_HOSTS.search(_host):
                    raise NoFormSite(_host)
                if job.get("ats") == "dover" or "dover.com" in page.url:
                    raise RuntimeError("Dover: только вручную (Cloudflare)")
                if len([f for f in base.collect_fields(page) if f["type"] != "file"]) < 3:
                    base.click_apply_button(page)
                text = base.page_text(page)
                _wall = (r"Performing security verification|Verify you are human|checking your browser|cf-challenge|"
                         r"Access is temporarily restricted|unusual activity from your device")
                if re.search(_wall, text[:3000], re.I):
                    if headless:
                        raise CaptchaWall(page.url)
                    # видимое окно: проверку проходит пользователь сам (мы её не обходим), ждём до 5 минут и продолжаем
                    tr("проверка безопасности сайта: окно оставлено открытым, жду, пока пройдёшь её сам (до 5 минут)")
                    log.warning("captcha wall on %s: waiting for the user in the visible window", page.url)
                    t_wait = time.time() + 5 * 60
                    while time.time() < t_wait and re.search(_wall, text[:3000], re.I):
                        time.sleep(2)
                        if page.is_closed():
                            raise CaptchaWall(page.url)
                        try:
                            text = base.page_text(page)
                        except Exception:
                            raise CaptchaWall(page.url)
                    if re.search(_wall, text[:3000], re.I):
                        raise CaptchaWall(page.url)
                    tr("проверка пройдена, продолжаю заполнение")
                    try:
                        page.wait_for_load_state("domcontentloaded", timeout=15000)
                    except Exception:
                        pass
                ai_banned = bool(base.AI_BAN.search(text))
                done: set = set()
                fields: list[dict] = []
                tailor = (mode == "auto" or keep_open) and s.get("tailor_cv", True) and not test_profile
                labels = [f.get("label") or "" for f in base.collect_fields(page)]
                if tailor and len(labels) >= 3:
                    job = with_salary(with_description(page, ctx, job, tr))
                if len(labels) >= 3 or not tailor:
                    import concurrent.futures as cf
                    from jobradar.profile import pay
                    from jobradar.profile.career import ensure_tailored
                    with cf.ThreadPoolExecutor(3) as ex:  # отдельные потоки: PDF печатает свой браузер, а окно остаётся живым
                        fut = ex.submit(ensure_tailored, job, tailor)
                        prep = [fut]
                        if tailor and not ai_banned:  # ответы кладутся в data/career, форма возьмёт их оттуда
                            if any(answerer.std_key(x) == "cover_letter" for x in labels):
                                prep.append(ex.submit(answerer.cover_letter, job, profile))
                            if any(canonical_key(x)[0] in ("salary", "hourly_rate") for x in labels):
                                prep.append(ex.submit(pay.expect, job, profile))
                        if tailor:
                            win.show("Пишу под эту вакансию: резюме" + (", письмо и зарплату" if len(prep) > 2 else " и письмо" if len(prep) > 1 else "") + ". Меньше минуты")
                        while not all(x.done() for x in prep) and not win.taken():
                            page.wait_for_timeout(500)
                        cv = fut.result()
                    tr(f"резюме: {'под вакансию' if cv else 'обычное'}")
                cv = cv or base.named_cv(base.pick_cv(job), profile)
                win.show("Заполняю анкету")
                for _ in range(5):  # перезапуск после перерисовки формы + проход для условных полей
                    part = _fill_pass(page, job, profile, overrides, ai_banned, cv, done, test_profile)
                    restart = bool(part and part[-1].get("__restart__"))
                    fields += [x for x in part if not x.get("__restart__")]
                    if not restart:
                        time.sleep(1)
                        fields += _fill_pass(page, job, profile, overrides, ai_banned, cv, done, test_profile)  # условные поля
                        break
                for _step in range(5):  # многошаговая форма: нет кнопки отправки, но есть «Next/Continue» -> следующий шаг
                    if win.taken() or base.find_submit(page):
                        break
                    ids_before = {x["id"] for x in base.collect_fields(page)}
                    if not base.click_next(page):
                        break
                    time.sleep(1.2)
                    step_fields = [x for x in _fill_pass(page, job, profile, overrides, ai_banned, cv, done, test_profile)
                                   if not x.get("__restart__")]
                    step_fields += _fill_pass(page, job, profile, overrides, ai_banned, cv, done, test_profile)
                    fields += step_fields
                    if not step_fields and {x["id"] for x in base.collect_fields(page)} == ids_before:
                        break  # шаг не сменился (валидация не пустила): дальше не идём
                listing_page = bool(fields) and not looks_like_application(fields)
                if listing_page:
                    fields = []  # это список вакансий/поиск с фильтрами, а не форма отклика
                page.screenshot(path=str(shot_before), full_page=True)
                blockers = list(dict.fromkeys(preflight(fields, job, s, ai_banned, force, auto=(mode == "auto"))))
                out_why = None if force else hard_reject(job, s)
                if out_why:
                    blockers.insert(0, f"не подходит: {out_why}")
                if mode == "auto":  # страховка: видимые обязательные поля остались пустыми -> не отправляем
                    empty = base.empty_required(page)
                    if empty:
                        blockers.append("обязательные поля не заполнены: " + "; ".join(empty[:5]))
                if mode == "auto" and any((f.get("answer") or {}).get("key") == "ai_ban" for f in fields):
                    blockers.append("галочку «свои слова» ставишь сам: эту форму отправляешь ты")
                captcha = base.has_visible_captcha(page)
                blocked = False
                if not fields:
                    try:
                        txt = page.inner_text("body")[:3000]
                    except Exception:
                        txt = ""
                    blocked = bool(re.search(r"access is temporarily restricted|unusual activity|access denied|are you a robot|"
                                             r"verify you are human|request blocked|attention required", txt, re.I))
                    blockers.append("сайт закрыл страницу от автоматического браузера: открой вакансию и подай сам"
                                    if blocked else ("страница со списком вакансий и фильтрами, формы отклика нет: открой вакансию и подай сам"
                                                     if listing_page else "формы на странице нет: подаёшь на сайте работодателя"))
                status = "review"
                taken = win.taken()
                if taken:
                    blockers = []  # дальше всё решает пользователь, вопросы анкеты он видит сам
                elif not fields:
                    status = "captcha" if blocked else "link_only"  # формы нет: в «подать на сайте», не в «не получилось»
                elif mode == "auto" and not blockers:
                    if captcha:  # галочку капчи ставит пользователь, до этого кнопку не нажимаем
                        status = "captcha"
                    else:
                        btn = base.find_submit(page)
                        if not btn:
                            blockers.append("кнопка отправки не найдена")
                        else:
                            slot_msg = reserve_slot(job, s)  # атомарно: лимиты с учётом соседних форм в полёте
                            if slot_msg:
                                blockers.append(slot_msg)
                            else:
                                slot_held = True
                                baseline = base.page_text(page)  # успех = фраза, которой не было до клика
                                start = page.url
                                n_before = len(responses)
                                fields_before = _visible_inputs(page)
                                _mark_clicked(app_id)  # маркер ДО клика: если процесс упадёт, повторно не отправим
                                clicked = True
                                win.show("Отправляю, жду ответа сайта")
                                btn.click(timeout=10000)
                                left, asked_code = 30, False
                                while left > 0:
                                    left -= 1
                                    page.wait_for_timeout(1000)  # не time.sleep: иначе ответы сервера не обрабатываются
                                    if any(base.response_ok(r) for r in responses[n_before:]) \
                                            or base.submitted_ok(page, start, baseline):
                                        status = "submitted"
                                        confirmed = True
                                        _mark_submitted(app_id, job["id"])
                                        break
                                    if base.challenge_open(page):
                                        status = "captcha"
                                        break
                                    if not asked_code and base.code_input(page):
                                        asked_code = True
                                        if ephemeral:
                                            BG_SEM.release()  # пока ждём человека, место отдаём другой форме
                                        try:
                                            code = _await_code(job, tr)
                                        finally:
                                            if ephemeral:
                                                BG_SEM.acquire()
                                        if not code:
                                            status = "unconfirmed"
                                            blockers.append("сайт просил код из письма, за 15 минут его не ввели: отклик не ушёл")
                                            break
                                        base.enter_code(page, code)
                                        left = 30
                                evidence = collect_evidence(page, responses[n_before:], start, baseline, fields_before)
                                evidence["verdict"] = classify_submit(evidence)
                                if status not in ("submitted", "captcha") and not blockers:
                                    status = "unconfirmed"  # кнопка нажата, подтверждения нет: только ручная проверка
                                    errs = re.findall(r"(?im)^.{0,80}(?:is required|required field|please (?:fill|enter|select)|invalid).{0,60}$",
                                                      base.page_text(page))
                                    note = {"rejected_validation": " (улики: форма отклонена валидацией, вероятно не ушла)",
                                            "confirmed": " (улики похожи на успех, но строгое подтверждение не получено)"
                                            }.get(evidence["verdict"], "")
                                    blockers.append("после отправки нет подтверждения: проверь вручную, автоповтора не будет"
                                                    + note + (f" ({errs[0][:120]})" if errs else ""))
                elif mode == "auto" and captcha:
                    status = "captcha" if not blockers else "review"
                # видимое окно после ручной кнопки: если бот упёрся в «формы нет» или капчу, не закрываем окно, дальше ты сам
                wait_s = 15 * 60
                if not headless and status not in ("submitted", "unconfirmed") and (taken or attended):
                    keep_open, wait_s = True, 30 * 60
                elif not keep_open and not headless and ephemeral and status == "captcha":
                    keep_open, wait_s = True, 5 * 60  # большой прогон: капчу можно пройти сразу, иначе вакансия уйдёт в очередь
                if not keep_open and not headless and not ephemeral and status in ("link_only", "captcha"):
                    keep_open = True
                    tr("форму бот не заполнил: окно оставлено открытым, продолжай вручную (до 15 минут)")
                if keep_open and not headless and status != "submitted":
                    # Видимое окно: пользователь проходит капчу / правит и жмёт Submit сам. Ждём подтверждение до 15 минут.
                    start = page.url
                    baseline_k = base.page_text(page)
                    n0 = len(responses)
                    fields_before_k = _visible_inputs(page)
                    closed = False
                    need = [x["label"][:60] for x in fields if (x.get("answer") or {}).get("needs_human") or (x.get("required") and not x.get("filled"))]
                    todo = (["допиши: " + "; ".join(need[:4])] if need and not taken else []) + (["пройди капчу"] if captcha or status == "captcha" else []) + ["нажми отправку на сайте"]
                    ask = "Управление у тебя. " + (lambda t: t[0].upper() + t[1:])(", потом ".join(todo)) + ". Я увижу и запишу."
                    tr("управление у пользователя: " + ask)
                    win.show(ask, mine=True)
                    if not taken:
                        win.raise_window()
                    if ephemeral:
                        BG_SEM.release()  # пока окно у человека, место отдаём другой форме
                        gave_slot = True
                    from jobradar.util import STOP
                    t_end = time.time() + wait_s
                    while time.time() < t_end and not STOP.is_set():
                        time.sleep(1)
                        win.taken()  # заодно выполняет «Показать окно» из панели
                        if page.is_closed() or not ctx.pages:
                            closed = True
                            break
                        if any(base.response_ok(r) for r in responses[n0:]):
                            status = "submitted"  # сервер ATS принял отправку
                            confirmed = True
                            _mark_submitted(app_id, job["id"])
                            break
                        try:
                            if base.submitted_ok(page, start, baseline_k):
                                status = "submitted"
                                confirmed = True
                                _mark_submitted(app_id, job["id"])
                                break
                        except Exception:
                            closed = True
                            break  # окно закрыли
                    ev_k = manual_evidence(page, responses[n0:], start, baseline_k, fields_before_k)
                    if ev_k:  # улики только в запись, статус не трогают
                        evidence = ev_k
                    if status != "submitted":
                        blockers.append("окно закрыто, отправку я не увидел: если отправил, нажми «Я уже подал»" if closed
                                        else "остановлено кнопкой «Стоп»" if STOP.is_set() else f"за {wait_s // 60} минут отправки не было")
                try:
                    page.screenshot(path=str(shot_after), full_page=True)
                except Exception:
                    shot_after = None
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
        result["status"] = status
        result["blockers"] = [] if status == "submitted" else blockers
    except NoFormSite as e:
        result["status"] = "link_only"
        result["blockers"] = [f"агрегатор {e}: формы отклика на нём нет, ищи вакансию на сайте работодателя"]
    except CaptchaWall as e:
        result["status"] = "captcha"
        result["blockers"] = [f"сайт не пускает автоматический браузер ({str(e)[:60]}): нажми «Открыть в окне» и подай сам"]
    except Exception as e:
        shut = "has been closed" in str(e) or type(e).__name__ == "TargetClosedError"
        if shut and not any("(crash)" in t for t in trace):  # окно закрыли крестиком: не сбой, простыня ошибок в чёрном окне не нужна
            log.info("%s: окно закрыли до конца", job.get("company"))
        else:
            log.exception("apply failed")
        msg = str(e).splitlines()[0][:200] if str(e) else type(e).__name__
        crash.update({"type": type(e).__name__, "message": str(e)[:600], "traceback": traceback.format_exc()[-3500:]})
        tr(f"ИСКЛЮЧЕНИЕ {type(e).__name__}: {msg}")
        if shut:
            closed_by = next((t for t in reversed(trace) if "событие:" in t), "событий закрытия не зафиксировано")
            msg = f"окно браузера закрылось во время заполнения ({closed_by.split(' ', 1)[-1]})"
        if confirmed:  # успех уже записан в БД: исключение после этого ничего не меняет
            result["blockers"] = [f"подано; позже ошибка: {msg}"]
            result["status"] = "submitted"
        elif clicked:
            result["blockers"] = [f"ошибка после нажатия отправки: проверь вручную, автоповтора не будет ({msg})"]
            result["status"] = "unconfirmed"
        else:
            result["blockers"] = [f"ошибка: {msg}"]
            result["status"] = "failed"
    finally:
        live.LIVE.pop(job["id"], None)
        if gave_slot:
            BG_SEM.acquire()  # вернуть место перед выходом из with BG_SEM
        if slot_held:
            release_slot(job)

    st = result["status"]
    clean = [{k: f.get(k) for k in ("label", "type", "required", "options", "filled", "error", "answer", "maxlength", "ms")}
             for f in fields]
    for c in clean:
        if c.get("options") and len(c["options"]) > 30:
            c["options"] = c["options"][:30] + ["…"]
    log_path = LOGS / f"app{app_id}.json"
    log_path.write_text(json.dumps({"job": {k: job.get(k) for k in ("id", "company", "title", "url", "score")},
                                    "url": url, "mode": mode, "status": st, "blockers": result["blockers"],
                                    "fields": clean, "responses": responses[-20:], "test_profile": test_profile,
                                    "trace": trace[-60:], "crash": crash or None},
                                   ensure_ascii=False, indent=1), encoding="utf-8")
    asked = next((str((f.get("answer") or {}).get("value")) for f in fields
                  if canonical_key(f.get("label", ""))[0] == "salary" and f.get("filled")), None)
    with db.db() as con:
        con.execute("UPDATE applications SET fields=?, blockers=?, shot_before=?, shot_after=?, server_response=?, "
                    "log_path=?, cv_file=?, asked=?, submitted_at=COALESCE(submitted_at, ?), outcome=? WHERE id=?",
                    (json.dumps(clean, ensure_ascii=False), json.dumps(result["blockers"], ensure_ascii=False),
                     str(shot_before) if shot_before.exists() else None, str(shot_after) if shot_after else None,
                     json.dumps(format_server_response(responses, evidence)),
                     str(log_path), str(cv) if cv else None, asked,
                     now_iso() if st == "submitted" else None, "sent" if st == "submitted" else "draft", app_id))
        reason = "; ".join(result["blockers"][:3]) if result["blockers"] else ("заполнено, режим без отправки" if mode == "fill" else "")
        if test_profile:  # тест-заполнение не меняет судьбу вакансии
            db.set_job_status(con, job["id"], prev_status or "queued", prev_reason or "")
            con.execute("UPDATE applications SET mode='test' WHERE id=?", (app_id,))
        elif not force and st not in ("submitted", "unconfirmed") and (out_why := hard_reject(job, s)):
            db.set_job_status(con, job["id"], "filtered", out_why)  # в очередь пользователя такое не попадает
        else:
            db.set_job_status(con, job["id"], st if st != "filled" else "review", reason[:500])
    return result
