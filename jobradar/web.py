"""Панель на http://127.0.0.1:8765 (stdlib http.server + JSON API)."""
from __future__ import annotations

import atexit
import hmac
import ipaddress
import concurrent.futures as cf
import json
import mimetypes
import os
import queue
import re
import secrets
import socket
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from jobradar.profile import answers_bank
from jobradar import db
from jobradar import letters
from jobradar import pipeline
from jobradar import views
from jobradar.config import CV_DIR, DATA, ROOT, SHOTS, import_files, load_profile, load_settings, save_profile, save_settings
from jobradar.util import STOP, check_public_url, now_iso

UI = ROOT / "ui"
HOST, PORT = "127.0.0.1", 8765
ACTIVE_PORT = PORT                       # реальный порт сервера (ставится в serve)
TOKEN = secrets.token_urlsafe(24)        # CSRF-токен: вставляется в index.html, нужен на каждом POST
LOCK_PATH = DATA / "serve.lock"
MAX_BODY = 8_000_000  # резюме в base64
UI_SUFFIXES = {".js", ".css", ".html", ".png", ".svg", ".ico", ".map"}
SHOT_RE = re.compile(r"^[\w][\w .\-]*\.(png|jpe?g)$", re.I)
CSP = ("default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

# --- фоновый исполнитель: Playwright и поиск идут по одному ---------------------------------
# Две полосы: фоновая (поиск, автоотклик) и быстрая (действия пользователя по конкретной вакансии),
# чтобы «Открыть и отправить» не ждал трёхминутный поиск. Браузер между ними делит замок в appliers.
TASKS: "queue.Queue[tuple[str, callable]]" = queue.Queue()
FAST: "queue.Queue[tuple[str, callable]]" = queue.Queue()
STATE = {"running": None, "progress": "", "queue": [], "log": [], "fast": None, "fast_queue": [], "started": None}
STATE_LOCK = threading.RLock()  # общий замок на STATE: лог, очереди и «что сейчас выполняется»


def _log(msg: str) -> None:
    with STATE_LOCK:
        STATE["log"] = (STATE["log"] + [f"{now_iso()[11:19]} {msg}"])[-80:]


def submit(label: str, fn, fast: bool = False) -> bool:
    """Поставить задачу. Повторный клик по той же задаче не дублирует её."""
    qkey, rkey = ("fast_queue", "fast") if fast else ("queue", "running")
    with STATE_LOCK:  # проверка и постановка атомарно
        if label in STATE[qkey] or STATE[rkey] == label:
            return False
        STATE[qkey].append(label)
        (FAST if fast else TASKS).put((label, fn))
    return True


def _make_worker(q, qkey: str, rkey: str):
    def run() -> None:
        while True:
            label, fn = q.get()
            with STATE_LOCK:
                if label in STATE[qkey]:
                    STATE[qkey].remove(label)
                STATE[rkey] = label
                if rkey == "running":
                    STATE["progress"] = ""
                    STATE["started"] = time.time()
            _log(f"старт: {label}")
            try:
                res = fn()
                _log(f"готово: {label} → {json.dumps(res, ensure_ascii=False, default=str)[:300]}")
            except BaseException as e:  # SystemExit из библиотек не должен убить рабочий поток
                _log(f"ошибка: {label}: {type(e).__name__}: {e}")
                traceback.print_exc()
            finally:
                with STATE_LOCK:
                    STATE[rkey] = None
                    if rkey == "running":
                        STATE["progress"] = ""
                        STOP.clear()  # «Стоп» относится к этому запуску, следующему и фоновому обходу не мешает
    return run


worker = _make_worker(TASKS, "queue", "running")
fast_worker = _make_worker(FAST, "fast_queue", "fast")


def progress(msg: str) -> None:
    with STATE_LOCK:
        STATE["progress"] = msg
    _log(msg)


def state_snapshot() -> dict:
    with STATE_LOCK:
        snap = {k: (list(v) if isinstance(v, list) else v) for k, v in STATE.items() if k != "log"}
    snap["stopping"] = bool(snap["running"]) and STOP.is_set()
    return snap


def busy() -> bool:
    with STATE_LOCK:
        return bool(STATE["running"] or STATE["queue"])


def start_go(send: bool = True, deep: bool = False, scheduled: bool = False) -> bool:
    return submit("Поиск и отклики" if send else "Поиск", lambda: pipeline.run(progress, apply=send, deep=deep, scheduled=scheduled))


def stop_all() -> None:
    """Стоп: очередь задач пуста, текущая форма доводится до конца."""
    STOP.set()
    with STATE_LOCK:
        while not TASKS.empty():
            TASKS.get_nowait()
        STATE["queue"] = []


# --- действия -------------------------------------------------------------------------------
def save_profile_form(fields: dict) -> None:
    """Правка профиля: простые поля и вложенные через точку («salary.hourly_usd»). Тип значения сохраняется."""
    p = load_profile()
    for k, v in fields.items():
        if not re.fullmatch(r"[a-z_]+(?:\.[a-z_]+)?", str(k)):
            raise ValueError(f"неизвестное поле {k}")
        path = k.split(".")
        d = p.setdefault(path[0], {}) if len(path) == 2 else p
        old = d.get(path[-1])
        if isinstance(old, bool):
            v = v in (True, "true", "yes")
        elif isinstance(old, (int, float)) and str(v).strip():
            v = float(v) if "." in str(v) else int(v)
        elif isinstance(old, list) and isinstance(v, str):
            v = [x.strip() for x in v.split(",") if x.strip()]
        d[path[-1]] = v if v != "" else None
    p["full_name"] = " ".join(x for x in (p.get("first_name"), p.get("last_name")) if x)
    save_profile(p)


def question_answer(b: dict) -> dict:
    """Ответ человека на вопрос анкеты: сохранить и вернуть в очередь вакансии, которые его ждали."""
    if not (b.get("fingerprint") or b.get("key")):
        raise ValueError("нужен fingerprint или key")
    with db.db() as con:
        try:
            res = answers_bank.save_question_answer(con, b.get("fingerprint"), b.get("key"), b.get("value"),
                                                    b.get("auto_ok"), str(b.get("question") or ""))
        except KeyError as e:
            raise Reject(404, str(e.args[0]))
    return {"ok": True, **res, "requeued": pipeline.requeue_answered()}


def approve(con, jid: int) -> None:
    """пользователь решил, что вакансия подходит: дальше как одобренная ИИ."""
    j = db.get_job(con, jid)
    if not j or j["status"] in ("submitted", "filling"):
        return
    reasons = json.loads(j["score_reasons"] or "[]") + ["ИИ: подходит. Подтвердил ты"]
    con.execute("UPDATE jobs SET score_reasons=? WHERE id=?", (json.dumps(reasons, ensure_ascii=False), jid))
    db.set_job_status(con, jid, "queued", "ты подтвердил")


BY_HAND = "добавил ты: подай на сайте"
SKIPPED: dict[int, tuple[str, str]] = {}  # что было до «Убрать», для кнопки «Отменить»
MARKED: dict[int, tuple[str, str, int, int]] = {}  # то же до «Подано»: статус, причина, последние id отклика и события


def mark_sent(jid: int, job: dict) -> None:
    """Человек сказал «подано». Запоминаем, что было, чтобы промах можно было отменить."""
    with db.db() as con:
        last = [con.execute(f"SELECT COALESCE(MAX(id),0) FROM {t}").fetchone()[0] for t in ("applications", "job_event")]
        db.mark_sent_manually(con, jid)
    MARKED[jid] = (job["status"], job.get("status_reason") or "", *last)


def unmark_sent(jid: int) -> None:
    """Отменить «Подано»: убрать только ту запись, которую создало это нажатие. Настоящий отклик не трогаем."""
    status, why, app, event = MARKED.pop(jid)
    with db.db() as con:
        con.execute("DELETE FROM applications WHERE job_id=? AND id>? AND mode='manual' AND outcome='sent'", (jid, app))
        con.execute("DELETE FROM job_event WHERE job_id=? AND id>? AND stage='submit' AND outcome='pass'", (jid, event))
        con.execute("UPDATE jobs SET status=?, status_reason=?, updated_at=? WHERE id=?", (status, why, now_iso(), jid))


def revive(url: str) -> dict | None:
    """Ссылка уже есть в базе (в том числе убранная или отсеянная): вернуть в очередь, а не говорить «уже есть»."""
    bare = url.split("?")[0].split("#")[0].rstrip("/")
    with db.db() as con:
        r = con.execute("SELECT id, company, title, status, COALESCE(NULLIF(apply_url,''), url) link FROM jobs "
                        "WHERE url IN (?,?,?) OR apply_url IN (?,?,?) ORDER BY id DESC LIMIT 1", (url, bare, bare + "/") * 2).fetchone()
        if not r:
            return None
        out = {"id": r["id"], "duplicate": True, "title": r["title"], "company": r["company"]}
        if r["status"] in ("submitted", "filling", "unconfirmed"):
            return {**out, "message": "На эту вакансию отклик уже уходил."}
        approve(con, r["id"])
        if db.is_aggregator(r["link"]):
            db.set_job_status(con, r["id"], "link_only", BY_HAND)
            return {**out, "message": "Вернул в «Мою очередь»: открой сайт и подай сам."}
    return {**out, "message": "Вернул в очередь, уйдёт в следующий запуск."}


def djinni_answer(q: dict, job: dict) -> str:
    """Подсказка к вопросу Djinni в том виде, в каком он его принимает: да/нет это "1"/"0".
    Числа (обычно «сколько лет опыта») не подсказываем: ИИ округляет несколько месяцев до года."""
    from jobradar.profile import answerer
    if q["type"] == "numeric":
        return ""
    yes_no = q["type"] == "boolean"
    try:
        a = answerer.answer_field(q["text"], "radio" if yes_no else "text", ["Yes", "No"] if yes_no else None, job)
    except Exception:
        return ""
    value = "" if a.get("needs_human") else str(a.get("value") or "")
    return {"yes": "1", "no": "0"}.get(value.strip().lower(), "") if yes_no else value


def djinni_letter(jid: int) -> dict:
    """Черновик отклика на Djinni: письмо и подсказки к вопросам из фактов о человеке. Ничего не отправляет."""
    from jobradar import mcp, outbox
    from jobradar.profile import answerer
    with db.db() as con:
        job = db.get_job(con, jid)
    if not job or not mcp.djinni_id(job["url"]):
        raise ValueError("это не вакансия Djinni")
    job = dict(job)
    form = mcp.djinni_form(mcp.djinni_id(job["url"]))
    if form["applied"]:
        with db.db() as con:
            db.mark_sent_manually(con, jid)
        raise ValueError("на эту вакансию ты уже откликался на Djinni")
    letter = letters.ready().get(jid) or outbox._write("site", job)
    for q in form["questions"]:
        q["value"] = djinni_answer(q, job)
    note = "; ".join(form["blockers"]) or letter.get("note") or "Прочитай перед отправкой: отклик уйдёт рекрутеру от твоего имени."
    return {"kind": "djinni", "job_id": jid, "body": letter.get("body", ""), "note": note, **form}


def djinni_send(b: dict) -> dict:
    """Человек прочитал и нажал «Отправить»."""
    from jobradar import mcp
    jid = int(b["job_id"])
    with db.db() as con:
        job = db.get_job(con, jid)
    if not job or job["status"] == "submitted":
        raise ValueError("отклик уже отправлен или вакансии нет")
    answers = [a for a in b.get("answers") or [] if str(a.get("value") or "").strip()]
    if len(answers) < int(b.get("question_count") or 0):
        raise ValueError("ответь на все вопросы работодателя")
    mcp.djinni_apply(mcp.djinni_id(job["url"]), str(b.get("body") or ""), b.get("cv_id"), answers, b.get("salary"))
    with db.db() as con:
        db.mark_sent_manually(con, jid)
    return {"ok": True}


def send_selected(ids: list[int]) -> dict:
    """«Откликнуться на выбранные»: по каждой видно, отправлено или почему нет."""
    from jobradar.apply import apply_job
    STOP.clear()
    sent, failed = 0, []

    def one(jid: int) -> None:
        nonlocal sent
        with db.db() as con:
            j = db.get_job(con, jid)
        if STOP.is_set() or not j or j["status"] != "queued":
            return
        r = apply_job(j, mode="auto", background=True, attended=True)
        if r["status"] == "submitted":
            sent += 1
        else:
            failed.append(f"{j['company']}: {(r.get('blockers') or ['не вышло'])[0][:120]}")
        progress(f"Отправлено {sent} из {len(ids)}" + (f", не ушло {len(failed)}" if failed else ""))
    progress(f"Откликаюсь на выбранные: {len(ids)}")
    with cf.ThreadPoolExecutor(6) as ex:  # заполняются три формы, остальные места для окон, которые ждут пользователя
        list(ex.map(one, ids))
    return {"sent": sent, "of": len(ids), "not_sent": failed}


def _cv_name(name: str) -> str:
    if not re.fullmatch(r"[\w .()-]{1,60}\.pdf", name, re.I) or ".." in name:
        raise Reject(400, "имя файла: буквы, цифры и .pdf")
    return name


# --- HTTP -----------------------------------------------------------------------------------
class Reject(Exception):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code, self.msg = code, msg


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _headers_common(self):
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")

    def _json(self, data, code=200):
        b = json.dumps(data, ensure_ascii=False, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self._headers_common()
        self.end_headers()
        self.wfile.write(b)

    def _file(self, path, replace: dict | None = None):
        if not path.exists() or not path.is_file():
            return self._json({"error": "not found"}, 404)
        b = path.read_bytes()
        for k, v in (replace or {}).items():
            b = b.replace(k.encode(), v.encode())
        self.send_response(200)
        self.send_header("Content-Type", (mimetypes.guess_type(str(path))[0] or "application/octet-stream") +
                         ("; charset=utf-8" if path.suffix in (".html", ".js", ".css") else ""))
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self._headers_common()
        self.end_headers()
        self.wfile.write(b)

    def _pdf(self, path):
        if not path or not path.exists():
            return self._json({"error": "файла нет"}, 404)
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/pdf")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", "inline; filename*=UTF-8''" + urllib.parse.quote(path.name))
        self.end_headers()
        self.wfile.write(data)

    def _index(self):
        return self._file(UI / "index.html", {"__JR_TOKEN__": TOKEN})

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise Reject(413, "слишком большое тело запроса")
        if not n:
            return {}
        data = json.loads(self.rfile.read(n) or b"{}")
        if not isinstance(data, dict):
            raise ValueError("ожидался JSON-объект")
        return data

    def _check_host(self):
        host = (self.headers.get("Host") or "").lower()
        if host not in (f"127.0.0.1:{ACTIVE_PORT}", f"localhost:{ACTIVE_PORT}"):
            raise Reject(403, "неверный Host")

    def _check_post(self):
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            raise Reject(403, "нужен Content-Type: application/json")
        origin = self.headers.get("Origin")
        if origin and origin not in (f"http://127.0.0.1:{ACTIVE_PORT}", f"http://localhost:{ACTIVE_PORT}"):
            raise Reject(403, "чужой Origin")
        if not hmac.compare_digest(self.headers.get("X-JR-Token") or "", TOKEN):
            raise Reject(403, "нет токена: перезагрузи страницу панели")

    def _guard(self, fn):
        try:
            self._check_host()
            fn()
        except Reject as e:
            self._safe_json({"error": e.msg}, e.code)
        except (ConnectionError, TimeoutError):
            pass  # клиент ушёл
        except (ValueError, KeyError, IndexError, TypeError, json.JSONDecodeError) as e:
            self._safe_json({"error": f"некорректный запрос: {e}"}, 400)
        except Exception as e:
            traceback.print_exc()
            self._safe_json({"error": f"ошибка сервера: {type(e).__name__}"}, 500)

    def _safe_json(self, data, code):
        try:
            self._json(data, code)
        except Exception:
            pass

    def do_GET(self):
        self._guard(self._get)

    def do_POST(self):
        def run():
            self._check_post()
            self._post(urllib.parse.urlparse(self.path).path, self._body())
        self._guard(run)

    def _get(self):
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        p = urllib.parse.unquote(u.path)
        if p in ("/", "/index.html", "/ui/index.html"):
            return self._index()
        if p.startswith("/ui/"):
            f = (UI / p[4:]).resolve()
            if not f.is_relative_to(UI.resolve()) or f.suffix.lower() not in UI_SUFFIXES:
                return self._json({"error": "not found"}, 404)
            return self._file(f)
        if p.startswith("/shots/"):
            name = p[7:]
            if not SHOT_RE.match(name):  # только имя файла: без подпапок, дисков и абсолютных путей
                return self._json({"error": "not found"}, 404)
            f = (SHOTS / name).resolve()
            if not f.is_relative_to(SHOTS.resolve()):
                return self._json({"error": "not found"}, 404)
            return self._file(f)
        if p == "/api/stats":
            return self._json(views.stats())
        if p == "/api/today":
            return self._json(views.today(state_snapshot()))
        page = {"/api/queue": views.my_queue, "/api/applications": views.applications, "/api/profile": views.profile}.get(p)
        if page:
            return self._json(page())
        if p.startswith("/api/job/") and p.endswith("/cv.pdf"):
            from jobradar.profile.career import tailored_pdf
            return self._pdf(tailored_pdf(int(p.split("/")[3])))
        if p.startswith("/api/cv/"):
            return self._pdf(CV_DIR / _cv_name(p[8:]))
        return self._json({"error": "not found"}, 404)

    def _post(self, p, b):
        if p == "/api/go":
            start_go(deep=True)  # нажал человек: читаем долго, а не только то, чему подошёл срок
        elif p == "/api/daily":  # планировщик: отправляет, только если это включено в настройках
            start_go(bool(load_settings().get("autoapply_after_search") or load_settings().get("autopilot")), scheduled=True)
        elif p == "/api/stop":
            stop_all()
        elif p == "/api/add_url":
            return self._json(self._add_url(b))
        elif p == "/api/bulk":
            self._bulk([int(x) for x in b.get("ids") or []][:200], b.get("action"))
        elif p.startswith("/api/job/"):
            parts = p.split("/")
            self._job_action(int(parts[3]), parts[4], b)
        elif p.startswith("/api/application/"):
            if b.get("outcome") not in db.OUTCOMES:
                raise Reject(400, "неизвестный итог")
            with db.db() as con:
                con.execute("UPDATE applications SET outcome=? WHERE id=?", (b["outcome"], int(p.split("/")[3])))
        elif p in ("/api/mail/draft", "/api/mail/send"):
            from jobradar import outbox
            try:
                if p.endswith("draft"):
                    if b.get("kind") == "apply":
                        return self._json(letters.draft(int(b.get("ref"))))  # готовое или одно на все кнопки
                    return self._json(outbox.draft(str(b.get("kind")), str(b.get("ref"))))
                return self._json(outbox.send(str(b.get("to") or ""), str(b.get("subject") or ""), str(b.get("body") or ""), b.get("job_id"),
                                              str(b.get("thread_id") or ""), str(b.get("in_reply_to") or ""), bool(b.get("attach_cv")), str(b.get("kind") or "")))
            except (ValueError, RuntimeError, OSError) as e:
                raise Reject(400, str(e)[:200])
        elif p == "/api/letters":  # панель открыта и видна: дописать письма для верха очереди
            q = views.my_queue()
            return self._json({"started": letters.prepare(q["by_hand"]) if q["ai"] else 0})
        elif p == "/api/letter":  # «Написать письмо» на карточке или правка готового
            jid = int(b["job_id"])
            if "body" in b:
                letters.edit(jid, str(b["body"])[:8000])
            else:
                d = letters.draft(jid)
                if not d.get("body"):
                    raise Reject(400, str(d.get("note") or "ИИ не написал письмо")[:200])
        elif p == "/api/followup":
            if b.get("state") not in ("sent", "no"):
                raise Reject(400, "неизвестное действие")
            done = db.kv_get("followups_done", {})
            db.kv_set("followups_done", {**done, str(int(b["job_id"])): {"at": now_iso(), "state": b["state"]}})
        elif p == "/api/filters/preview":
            return self._json(pipeline.preview_filters(b.get("filters") or {}))
        elif p == "/api/mcp":
            from jobradar import mcp
            server = str(b.get("server"))
            if server not in mcp.SERVERS:
                raise Reject(400, "неизвестное действие")
            if b.get("action") == "disconnect":
                mcp.disconnect(server)
            else:
                submit(f"Подключение {mcp.SERVERS[server]['name']}", lambda: mcp.connect(server), fast=True)
        elif p in ("/api/djinni/draft", "/api/djinni/apply"):
            try:
                return self._json(djinni_letter(int(b.get("job_id"))) if p.endswith("draft") else djinni_send(b))
            except (ValueError, TypeError, KeyError, RuntimeError, OSError) as e:
                raise Reject(400, str(e)[:300])
        elif p == "/api/account":
            from jobradar import accounts
            site, act = str(b.get("site")), b.get("action")
            if site not in accounts.SITES or act not in ("connect", "logout"):
                raise Reject(400, "неизвестное действие")
            name = accounts.SITES[site][0]
            submit(f"Вход: {name}" if act == "connect" else f"Выход: {name}", lambda: getattr(accounts, act)(site), fast=True)
        elif p == "/api/question_answer":
            return self._json(question_answer(b))
        elif p == "/api/answers":
            if b.get("delete"):
                answers_bank.delete(b["key"])
            else:
                answers_bank.upsert(b["key"], b.get("question", ""), b.get("answer"), source="human", auto_ok=b.get("auto_ok"))
            return self._json({"ok": True, "requeued": pipeline.requeue_answered()})
        elif p == "/api/profile":
            save_profile_form(b.get("fields") or {})
            letters.forget()
            if "facts" in b:
                db.kv_set("facts", str(b["facts"]))
        elif p == "/api/settings":
            if "show_browser" in b:
                b["headless"] = not b.pop("show_browser")
            save_settings({k: v for k, v in b.items() if k in views.SETTINGS_UI})
            if "per_company_total" in b:
                pipeline.settle_forms()
            if "filters" in b:  # правила поменялись: перепроверить отсеянное за две недели, прошедшее уйдёт на проверку ИИ
                from jobradar.filter import prefs
                prefs.reset()
                with db.db() as con:  # иначе компании с тем же списком вакансий ответят «не изменилось», и новые правила их не увидят
                    con.execute("UPDATE boards SET etag=NULL")
                submit("Фильтры: перепроверяю отсеянное", pipeline.requeue_filtered)
        elif p == "/api/cv":
            self._cv(b)
        elif p == "/api/gmail":
            self._gmail(b)
        elif p == "/api/reply_done":
            db.kv_set("replies_done", (db.kv_get("replies_done", []) + [str(b.get("message_id") or "")])[-500:])
        elif p == "/api/sample_done":
            db.kv_set("filter_sample", {"week": time.strftime("%G-%V"), "ids": []})
        else:
            return self._json({"error": "not found"}, 404)
        return self._json({"ok": True})

    def _bulk(self, ids, action):
        if action == "skip":
            with db.db() as con:
                for i in ids:
                    db.skip_job(con, i)
        elif action == "send":
            with db.db() as con:
                for i in ids:
                    approve(con, i)
            submit(f"Отклики на выбранные: {len(ids)}", lambda: send_selected(ids))
        else:
            raise Reject(400, "неизвестное действие")

    def _cv(self, b):
        import base64
        f = CV_DIR / _cv_name(str(b.get("name") or ""))
        if b.get("delete"):
            f.unlink(missing_ok=True)
            return
        data = base64.b64decode(b.get("data") or "", validate=True)
        if not data.startswith(b"%PDF"):
            raise Reject(400, "нужен файл PDF")
        CV_DIR.mkdir(exist_ok=True)
        f.write_bytes(data)

    def _gmail(self, b):
        from jobradar import mail
        act = b.get("action")
        if act == "client":  # файл OAuth-клиента, скачанный из Google Cloud
            d = b.get("json")
            if not isinstance(d, dict) or not (d.get("installed") or {}).get("client_id"):
                raise Reject(400, "это не тот файл: нужен OAuth client типа «Desktop app» из Google Cloud, раздел Credentials")
            mail.CLIENT_PATH.write_text(json.dumps(d), encoding="utf-8")
        elif act == "connect":
            submit("Подключение Gmail", mail.auth, fast=True)
        else:
            raise Reject(400, "неизвестное действие")

    def _add_url(self, b) -> dict:
        from jobradar import filter as filters
        from jobradar.filter import scoring
        from jobradar.sources.manual import from_url, stub
        url = check_public_url(str(b.get("url") or "").strip())
        known = revive(url)
        if known:
            return known
        from jobradar import mcp
        try:
            j = mcp.himalayas_job(url)
        except Exception:
            j = None
        try:
            if j:
                j["apply_url"] = mcp.himalayas_apply_url(url) or url
            j = j or from_url(url)
            blocked = False
        except Exception as e:
            if getattr(e, "status", None) not in (401, 403, 429, 503):
                raise Reject(400, f"не удалось прочитать страницу: {str(e)[:120]}")
            j, blocked = stub(url), True  # сайт не пускает программы: проверку не обходим, ссылка ляжет в очередь
        j["role_type"] = filters.role_type(j["title"]) or "dev"
        j["score"], j["score_reasons"] = scoring.score(j, load_profile())
        j["score_reasons"].append("ИИ: подходит. Добавил ты")
        j["status"], j["status_reason"] = ("link_only", BY_HAND) if blocked or db.is_aggregator(j.get("apply_url") or j["url"]) else ("queued", "добавил ты")
        with db.db() as con:
            jid = db.insert_job(con, {k: v for k, v in j.items() if k not in ("seniority_hint", "remote")})
        out = {"id": jid, "duplicate": jid is None, "title": j["title"], "company": j["company"]}
        if jid and j["status"] == "link_only":
            out["message"] = "Добавил в «Мою очередь»: открой сайт и подай сам."
        return out

    def _job_action(self, jid: int, action: str, b: dict):
        from jobradar.apply import apply_job, give_code
        with db.db() as con:
            job = db.get_job(con, jid)
        if not job:
            raise Reject(404, "нет вакансии")
        if action == "code":
            if not give_code(jid, str(b.get("code") or "")):
                raise Reject(400, "форма уже закрылась: открой её ещё раз")
        elif action == "send":
            self._bulk([jid], "send")
        elif action == "open":  # видимое окно: форма заполнена, капчу и «Отправить» нажимает пользователь
            submit(f"{job['company']} #{jid}", lambda: apply_job(job, mode="fill", headed=True, force=True, keep_open=True), fast=True)
        elif action == "browse":  # вакансия под аккаунтом человека: только открыть, нажимает он
            from jobradar import accounts
            url = job.get("apply_url") or job.get("url")
            submit(f"{job['company']} #{jid}", lambda: accounts.browse(url), fast=True)
        elif action in ("take", "front"):
            from jobradar.apply import live
            if not live.request(jid, action):
                raise Reject(400, "это окно уже закрыто")
        elif action == "mark_sent":
            mark_sent(jid, job)
        elif action == "skip":
            SKIPPED[jid] = (job["status"], job.get("status_reason") or "")
            with db.db() as con:
                db.skip_job(con, jid)
        elif action == "unsend":
            if jid not in MARKED:
                raise Reject(400, "отменить уже нельзя: вставь ссылку в «Нашёл вакансию сам»")
            unmark_sent(jid)
        elif action == "unskip":
            if jid not in SKIPPED:
                raise Reject(400, "отменить уже нельзя: вставь ссылку в «Нашёл вакансию сам»")
            with db.db() as con:
                db.set_job_status(con, jid, *SKIPPED.pop(jid))
        elif action == "misfilter":  # фильтр зря отсеял: вернуть и записать, чтобы чинить правила
            with db.db() as con:
                approve(con, jid)
            with open(DATA / "filter_feedback.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"at": now_iso(), "id": jid, "title": job["title"], "company": job["company"],
                                     "location": job["location"], "was": job["status_reason"]}, ensure_ascii=False) + "\n")
        else:
            raise Reject(400, "неизвестное действие")


def background_search() -> None:
    """Пока панель открыта и нет запуска: понемногу обходить доски компаний. Ничего не отправляет."""
    from jobradar.sources import registry
    time.sleep(60)
    while True:
        try:
            if load_settings().get("background_search", True) and not busy():
                registry.sync()
                if pipeline.fast_due():
                    pipeline.fast_only()
                if registry.coverage()["due"]:
                    pipeline.crawl_only(stop=busy)
                if pipeline.aggregators_due() and not busy():
                    pipeline.aggregate_only()
        except Exception:
            traceback.print_exc()  # фоновый обход не должен молча умирать
        time.sleep(120)


def background_mail() -> None:
    """Пока панель открыта: раз в полчаса смотреть ответы в почте. Остановленный прогон до почты не доходит."""
    from jobradar import mail
    time.sleep(30)
    while True:
        try:
            if mail.TOKEN_PATH.exists() and not busy():
                mail.sync()
        except Exception as e:
            print(f"Почта: {str(e)[:160]}", flush=True)
        time.sleep(1800)


def status_text() -> str:
    t = state_snapshot()
    if t["running"]:
        return t["progress"] or t["running"]
    last = views.today(t)["last"]
    return f"Сейчас ничего не делаю. Прошлый запуск: {last['text']}." if last else "Ещё не запускался."


class _Server(ThreadingHTTPServer):
    allow_reuse_address = False  # на Windows иначе второй процесс молча садится на тот же порт
    daemon_threads = True


def _already_running(port: int) -> bool:
    try:
        with socket.create_connection((HOST, port), timeout=1):
            return True
    except OSError:
        return False


def serve(open_browser: bool = True, port: int = PORT) -> None:
    global ACTIVE_PORT
    ACTIVE_PORT = port
    if _already_running(port):
        print(f"JobRadar уже запущен: http://{HOST}:{port} (порт занят). Второй экземпляр не нужен, открываю панель.", flush=True)
        try:
            import webbrowser
            webbrowser.open(f"http://{HOST}:{port}")  # окно батника не должно просто исчезать: панель уже работает, открываем её
        except Exception:
            pass
        time.sleep(3)
        raise SystemExit(0)
    try:
        srv = _Server((HOST, port), H)
    except OSError as e:
        print(f"Не удалось занять порт {port}: {e}. Скорее всего, панель уже открыта.", flush=True)
        raise SystemExit(1)
    LOCK_PATH.write_text(json.dumps({"pid": os.getpid(), "port": port, "token": TOKEN}), encoding="utf-8")
    atexit.register(lambda: LOCK_PATH.unlink(missing_ok=True))
    db.init()
    import_files()
    pipeline.reset_stuck_filling(minutes=0)  # заявки, зависшие в «заполняется» после аварийного выхода
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=fast_worker, daemon=True).start()
    threading.Thread(target=background_search, daemon=True).start()
    threading.Thread(target=background_mail, daemon=True).start()
    from jobradar.telegram import Bot
    threading.Thread(target=Bot(start_go, stop_all, status_text).loop, daemon=True).start()
    print(f"JobRadar: http://{HOST}:{port}", flush=True)
    if open_browser:
        import webbrowser
        webbrowser.open(f"http://{HOST}:{port}")
    try:
        srv.serve_forever()
    finally:
        LOCK_PATH.unlink(missing_ok=True)
