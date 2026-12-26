"""SQLite: вакансии, отклики, вопросы из форм, прогоны."""
from __future__ import annotations

import json
import re
import sqlite3
import time
import urllib.parse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from jobradar.config import DB_PATH
from jobradar.util import day_start_utc, norm_company, norm_title, now_iso, title_similarity

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  url TEXT NOT NULL UNIQUE,
  apply_url TEXT,
  dedup_key TEXT NOT NULL,
  company TEXT NOT NULL,
  title TEXT NOT NULL,
  location TEXT,
  salary TEXT,
  salary_min_usd INTEGER,
  description TEXT,
  source TEXT,
  ats TEXT,
  ats_slug TEXT,
  ats_job_id TEXT,
  posted_at TEXT,
  found_at TEXT NOT NULL,
  role_type TEXT,
  score INTEGER,
  score_reasons TEXT,
  status TEXT NOT NULL DEFAULT 'new',
  status_reason TEXT,
  updated_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_jobs_dedup ON jobs(dedup_key);
CREATE INDEX IF NOT EXISTS ix_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS ix_jobs_status_score ON jobs(status, score DESC, found_at DESC);
CREATE INDEX IF NOT EXISTS ix_jobs_found ON jobs(found_at, status, status_reason);

CREATE TABLE IF NOT EXISTS applications (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL REFERENCES jobs(id),
  created_at TEXT NOT NULL,
  submitted_at TEXT,
  outcome TEXT NOT NULL DEFAULT 'draft',
  mode TEXT,
  cv_file TEXT,
  asked TEXT,
  fields TEXT,
  blockers TEXT,
  shot_before TEXT,
  shot_after TEXT,
  server_response TEXT,
  log_path TEXT,
  notes TEXT
);
CREATE INDEX IF NOT EXISTS ix_app_job ON applications(job_id);
CREATE INDEX IF NOT EXISTS ix_app_submitted ON applications(submitted_at);

CREATE TABLE IF NOT EXISTS questions (
  key TEXT PRIMARY KEY,
  text TEXT NOT NULL,
  kind TEXT,
  seen INTEGER NOT NULL DEFAULT 1,
  last_seen TEXT,
  example_company TEXT
);

CREATE TABLE IF NOT EXISTS job_event (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id INTEGER NOT NULL,
  ts_utc TEXT NOT NULL,
  stage TEXT NOT NULL,
  outcome TEXT NOT NULL,      -- pass | reject | stuck
  reason TEXT,
  source TEXT
);
CREATE INDEX IF NOT EXISTS ix_event_ts ON job_event(ts_utc, stage, outcome);
CREATE INDEX IF NOT EXISTS ix_event_job ON job_event(job_id);

CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT, started TEXT, finished TEXT, stats TEXT
);

-- доски компаний на ATS: когда проверяли, когда проверить снова, есть ли там вакансии для пользователя
CREATE TABLE IF NOT EXISTS boards (
  ats TEXT NOT NULL,
  slug TEXT NOT NULL,
  origin TEXT NOT NULL DEFAULT 'registry',   -- own | registry
  tier TEXT NOT NULL DEFAULT 'new',          -- new | hot | normal | empty | dead
  next_check REAL NOT NULL DEFAULT 0,
  last_check REAL,
  last_ok REAL,
  last_match REAL,                           -- когда здесь в последний раз была вакансия с подходящей локацией
  found INTEGER NOT NULL DEFAULT 0,
  fails INTEGER NOT NULL DEFAULT 0,
  etag TEXT,
  error TEXT,
  PRIMARY KEY (ats, slug)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_boards_due ON boards(next_check);

-- настройки, профиль, факты, шаблон письма: ключ -> JSON
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated TEXT);

-- ответы пользователя на вопросы анкет
CREATE TABLE IF NOT EXISTS answers (
  key TEXT PRIMARY KEY,
  question TEXT,
  answer TEXT,                 -- JSON; NULL = ещё не ответил
  kind TEXT NOT NULL DEFAULT 'factual',
  source TEXT,
  auto_ok INTEGER,             -- можно ли слать юридический ответ без проверки
  updated TEXT
);

-- ручное слияние компаний для лимитов: alias (norm_company или ключ вида 'host:x.com') -> каноничный ключ
CREATE TABLE IF NOT EXISTS company_alias (
  alias TEXT PRIMARY KEY,
  key TEXT NOT NULL
);
"""

# маркер в applications.notes: кнопка отправки нажата, исход мог быть любым (используют appliers и лимиты)
CLICK_MARK = "submit_clicked_at="

# Статусы вакансии
JOB_STATUSES = ("new", "filtered", "queued", "skipped", "review", "captcha", "manual_only",
                "submitted", "failed", "link_only", "no_form", "unchecked", "filling", "unconfirmed")
# Итоги отклика (как в таблице пользователя)
OUTCOMES = {"draft": "Черновик", "sent": "Отправлено", "rejected": "Отказ", "interview": "Собес",
            "test": "Тестовое", "offer": "Оффер"}


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    return con


@contextmanager
def db():
    con = connect()
    try:
        yield con
        con.commit()
    finally:
        con.close()


def init() -> None:
    with db() as con:
        con.executescript(SCHEMA)


def kv_read(con, key: str, default=None):
    r = con.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    return json.loads(r[0]) if r else default


def kv_write(con, key: str, value) -> None:
    con.execute("INSERT INTO kv(key,value,updated) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated=excluded.updated",
                (key, json.dumps(value, ensure_ascii=False, default=str), now_iso()))


def kv_get(key: str, default=None):
    """Значение из kv. Базы или таблицы ещё нет: default."""
    try:
        with db() as con:
            return kv_read(con, key, default)
    except sqlite3.OperationalError:
        return default


def kv_set(key: str, value) -> None:
    with db() as con:
        kv_write(con, key, value)


def answers_all(con) -> list[dict]:
    out = []
    for r in con.execute("SELECT * FROM answers ORDER BY rowid"):
        d = dict(r)
        d["answer"] = json.loads(d["answer"]) if d["answer"] is not None else None
        d["auto_ok"] = None if d["auto_ok"] is None else bool(d["auto_ok"])
        out.append({k: v for k, v in d.items() if v is not None or k == "answer"})
    return out


def answer_put(con, e: dict) -> None:
    a = e.get("answer")
    con.execute("INSERT INTO answers(key,question,answer,kind,source,auto_ok,updated) VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET question=excluded.question, answer=excluded.answer, kind=excluded.kind, "
                "source=excluded.source, auto_ok=excluded.auto_ok, updated=excluded.updated",
                (e["key"], e.get("question"), None if a is None else json.dumps(a, ensure_ascii=False, default=str), e.get("kind") or "factual",
                 e.get("source"), None if e.get("auto_ok") is None else int(bool(e["auto_ok"])), str(e.get("updated") or "") or None))


# Компания не определена: ключ «|название» склеил бы чужие вакансии разных компаний.
_NO_COMPANY = {"", "?", "company", "unknown", "n/a", "confidential"}
# Агрегаторы: хост ничего не говорит о работодателе, берём весь URL
_AGGREGATORS = ("jooble.", "careerjet.", "adzuna.", "himalayas.app", "remotive.", "remoteok.", "weworkremotely.",
                "jobicy.", "arbeitnow.", "nofluffjobs.", "workingnomads.", "euremotejobs.", "news.ycombinator.com",
                "workable.com", "linkedin.", "indeed.", "glassdoor.", "google.")


_AGG_EXTRA = ("jobspresso.", "remotefirstjobs.", "nodesk.", "vuejobs.", "golangprojects.", "cryptocurrencyjobs.", "landing.jobs", "authenticjobs.",
              "devitjobs.", "python.org", "realworkfromanywhere.", "jobleads.", "talent.com", "ziprecruiter.", "learn4good.", "whatjobs.", "jobgether.", "bebee.", "jobrapido.",
              "vibehackers.io", "jobs.dou.ua")  # на DOU отклик только под своим аккаунтом: анкету сами не заполняем


BY_CONTACT = ("hn", "forum")  # объявление на форуме: формы нет, человек пишет по контактам из текста


def is_aggregator(url: str | None) -> bool:
    """Ссылка ведёт на агрегатор, а не на форму работодателя. У Workable анкета работодателя есть на обеих досках: apply и jobs."""
    h = _host(url)
    if not h or h.startswith(("apply.workable.", "jobs.workable.", "news.")):
        return not h
    return any(a in h for a in _AGGREGATORS + _AGG_EXTRA)


def _host(url: str | None) -> str:
    try:
        h = urllib.parse.urlsplit(url or "").netloc.lower()
    except ValueError:
        return ""
    return h[4:] if h.startswith("www.") else h


def dedup_key(company: str, title: str, url: str | None = None) -> str:
    nc = norm_company(company)
    if (company or "").strip().lower() in _NO_COMPANY or not nc:
        h = _host(url)
        if h and not any(a in h for a in _AGGREGATORS):
            nc = "host:" + h  # компания неизвестна: ключ по хосту ссылки (нет склейки разных работодателей)
        elif url:
            nc = "url:" + url.split("?")[0].split("#")[0].rstrip("/").lower()
    return f"{nc}|{norm_title(title)}"


_LOC_AGE_REASON = re.compile(r"локац|офис|гибрид|remote только|страна|старше|location|age|relocat", re.I)


def _norm_loc(x: str | None) -> str:
    return re.sub(r"[^a-zа-яіїєґ0-9]+", " ", (x or "").lower()).strip()


def is_duplicate(con, url: str, company: str, title: str, job: dict | None = None) -> bool:
    """url уже есть -> дубль. Иначе смотрим совпадение по ключу компания+название, но:
    - в пределах одного ATS-слага дубль только по ats_job_id (два разных постинга с одним названием не склеиваем);
    - если найденный по ключу дубль отфильтрован из-за локации/возраста, а новая вакансия другая
      (другая локация или другой ats_job_id), дублем не считаем: её надо проверить заново.
    Без `job` (вызов из 4 аргументов) в последнем случае тоже возвращаем False: окончательное решение примет insert_job."""
    key = dedup_key(company, title, url)
    rows = con.execute("SELECT url, status, status_reason, location, ats_slug, ats_job_id FROM jobs "
                       "WHERE url=? OR dedup_key=?", (url, key)).fetchall()
    if not rows:
        return False
    j = job or {}
    for r in rows:
        if r[0] == url:
            return True
        same_ats = bool(j.get("ats_slug")) and r[4] == j.get("ats_slug")
        if same_ats and j.get("ats_job_id") and r[5]:
            if str(r[5]) == str(j["ats_job_id"]):
                return True
            continue  # тот же ATS, другой постинг
        stale = r[1] == "filtered" and bool(_LOC_AGE_REASON.search(r[2] or ""))
        if stale:
            if not job:
                continue
            differs = (_norm_loc(r[3]) != _norm_loc(j.get("location"))) or \
                      (bool(j.get("ats_job_id")) and bool(r[5]) and str(r[5]) != str(j["ats_job_id"]))
            if differs:
                continue
        return True
    return False


def role_places(con, company: str, title: str, url: str = "") -> list[str]:
    """Места, на которые компания выложила эту же удалённую роль."""
    return [r[0] for r in con.execute("SELECT DISTINCT location FROM jobs WHERE dedup_key=? AND location LIKE '%remote%'",
                                      (dedup_key(company, title, url),))]


def rejected_original(con, job: dict) -> str | None:
    """Google ставит копиям «Anywhere»: если эту же вакансию у оригинала уже отсеяли по месту или возрасту, верим оригиналу."""
    nc = norm_company(job.get("company") or "")
    words = set(norm_title(job.get("title") or "").split())
    if job.get("source") != "scrapebadger_google" or not nc or not words:
        return None
    why = None
    for r in con.execute("SELECT title, status, status_reason FROM jobs WHERE dedup_key >= ? AND dedup_key < ? "
                         "AND source <> 'scrapebadger_google'", (nc + "|", nc + "}")):
        if len(words & set(norm_title(r[0]).split())) < 0.8 * len(words):
            continue
        if r[1] != "filtered":
            return None  # у компании есть и живой вариант этой роли
        if _LOC_AGE_REASON.search(r[2] or ""):
            why = f"оригинал вакансии отсеян: {r[2]}"
    return why


def insert_job(con, job: dict) -> int | None:
    """Вставка вакансии. None, если дубль (в том числе гонка по url: другой поток успел раньше)."""
    if is_duplicate(con, job["url"], job["company"], job["title"], job):
        return None
    cols = ["url", "apply_url", "dedup_key", "company", "title", "location", "salary", "salary_min_usd",
            "description", "source", "ats", "ats_slug", "ats_job_id", "posted_at", "found_at", "role_type",
            "score", "score_reasons", "status", "status_reason", "updated_at"]
    row = dict(job)
    row["dedup_key"] = dedup_key(job["company"], job["title"], job["url"])
    row.setdefault("found_at", now_iso())
    why = row.get("status") != "filtered" and rejected_original(con, job)
    if why:
        row["status"], row["status_reason"] = "filtered", why
    row["updated_at"] = now_iso()
    if isinstance(row.get("score_reasons"), (list, dict)):
        row["score_reasons"] = json.dumps(row["score_reasons"], ensure_ascii=False)
    vals = [row.get(c) for c in cols]
    try:
        cur = con.execute(f"INSERT INTO jobs ({','.join(cols)}) VALUES ({','.join('?' * len(cols))}) "
                          "ON CONFLICT(url) DO NOTHING", vals)
    except sqlite3.IntegrityError:  # NOT NULL и пр.: одна плохая вакансия не роняет пачку
        return None
    if cur.rowcount <= 0:
        return None
    jid = cur.lastrowid
    log_event(con, jid, "collected", "pass", None, row.get("source"))
    if row.get("status") == "filtered":
        log_event(con, jid, "filter", "reject", row.get("status_reason"), row.get("source"))
    else:
        log_event(con, jid, "filter", "pass", None, row.get("source"))
    return jid


def already_applied(con, company: str, title: str, url: str = "") -> bool:
    """На эту роль в этой компании уже подано (в том числе вручную, из старой таблицы или через другой сайт)."""
    if url and con.execute("SELECT 1 FROM jobs WHERE status='submitted' AND (url=? OR apply_url=?)", (url, url)).fetchone():
        return True
    nc = norm_company(company)
    if not nc:
        return False
    return any(title_similarity(r[0], title) >= 0.85 for r in con.execute(
        "SELECT title FROM jobs WHERE status='submitted' AND dedup_key LIKE ? ESCAPE '\\'", (_like_escape(nc) + "|%",)))


def mark_sent_manually(con, job_id: int) -> None:
    """пользователь подал сам. Повторный вызов второй записи не создаёт."""
    if not con.execute("SELECT 1 FROM applications WHERE job_id=? AND submitted_at IS NOT NULL", (job_id,)).fetchone():
        con.execute("INSERT INTO applications(job_id, created_at, submitted_at, outcome, mode, notes) VALUES(?,?,?,?,?,?)",
                    (job_id, now_iso(), now_iso(), "sent", "manual", "подано вручную"))
    set_job_status(con, job_id, "submitted", "подано вручную")


def skip_job(con, job_id: int) -> None:
    set_job_status(con, job_id, "skipped", "убрано вручную")


_RO_CHUNK = 400


def known_urls(urls) -> set[str]:
    """Какие из urls уже есть в базе. Одно read-only соединение, запросы IN по пачкам. При ошибке пустое множество."""
    urls = list(dict.fromkeys(u for u in urls if u))
    if not urls:
        return set()
    try:
        con = sqlite3.connect(f"file:{DB_PATH.as_posix()}?mode=ro", uri=True, timeout=10)
    except sqlite3.Error:
        return set()
    try:
        out: set[str] = set()
        for i in range(0, len(urls), _RO_CHUNK):
            chunk = urls[i:i + _RO_CHUNK]
            out.update(r[0] for r in con.execute(
                f"SELECT url FROM jobs WHERE url IN ({','.join('?' * len(chunk))})", chunk))
        return out
    except sqlite3.Error:
        return set()
    finally:
        con.close()


# статус -> (ступень воронки, исход)
_STATUS_STAGE = {
    "filtered": ("filter", "reject"), "unchecked": ("filter", "pass"), "queued": ("ai_fit", "pass"),
    "link_only": ("ai_fit", "stuck"), "no_form": ("ai_fit", "pass"), "review": ("fill", "stuck"), "captcha": ("fill", "stuck"),
    "manual_only": ("fill", "stuck"), "filling": ("fill", "pass"), "unconfirmed": ("submit", "stuck"),
    "submitted": ("submit", "pass"), "failed": ("fill", "reject"), "skipped": ("filter", "reject"),
}
_REASON_NUMS = re.compile(r"\d+")


def reason_code(reason: str | None) -> str:
    """Причина без чисел и хвостов: чтобы «возраст 31 д» и «возраст 40 д» считались одной причиной."""
    r = _REASON_NUMS.sub("N", (reason or "").split("\n")[0]).strip()
    return r[:80] or "-"


def log_event(con, job_id: int | None, stage: str, outcome: str, reason: str | None = None, source: str | None = None) -> None:
    """Журнал воронки. Никогда не роняет основной поток."""
    if not job_id:
        return
    try:
        con.execute("INSERT INTO job_event(job_id,ts_utc,stage,outcome,reason,source) VALUES(?,?,?,?,?,?)",
                    (job_id, now_iso(), stage, outcome, reason_code(reason), source))
    except sqlite3.Error:
        pass


def set_job_status(con, job_id: int, status: str, reason: str | None = None) -> None:
    con.execute("UPDATE jobs SET status=?, status_reason=?, updated_at=? WHERE id=?",
                (status, reason, now_iso(), job_id))
    if status in _STATUS_STAGE:
        st, oc = _STATUS_STAGE[status]
        log_event(con, job_id, st, oc, reason)


FUNNEL_STAGES = ("collected", "filter", "ai_fit", "fill", "submit")


def funnel(con, days: int = 7) -> dict:
    """Сколько вакансий дошло до каждой ступени и топ причин отказа/застревания по ступеням."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    stages = {}
    for st in FUNNEL_STAGES:
        row = con.execute("SELECT COUNT(DISTINCT job_id) FROM job_event WHERE stage=? AND ts_utc>=?", (st, since)).fetchone()
        passed = con.execute("SELECT COUNT(DISTINCT job_id) FROM job_event WHERE stage=? AND outcome='pass' AND ts_utc>=?", (st, since)).fetchone()
        stages[st] = {"seen": row[0], "passed": passed[0]}
    reasons = [dict(r) for r in con.execute(
        "SELECT stage, outcome, reason, COUNT(DISTINCT job_id) n FROM job_event WHERE outcome IN ('reject','stuck') "
        "AND ts_utc>=? GROUP BY stage, outcome, reason ORDER BY n DESC LIMIT 40", (since,)).fetchall()]
    by_source = [dict(r) for r in con.execute(
        "SELECT COALESCE(j.source,'?') source, COUNT(*) found, "
        "SUM(j.status NOT IN ('filtered','unchecked')) passed, SUM(j.status='submitted') submitted "
        "FROM jobs j WHERE j.found_at>=? GROUP BY j.source ORDER BY found DESC", (since,)).fetchall()]
    return {"days": days, "stages": stages, "reasons": reasons, "by_source": by_source}


def get_job(con, job_id: int) -> dict | None:
    r = con.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    return dict(r) if r else None


def record_question(con, key: str, text: str, kind: str, company: str) -> None:
    con.execute(
        "INSERT INTO questions(key,text,kind,seen,last_seen,example_company) VALUES(?,?,?,1,?,?) "
        "ON CONFLICT(key) DO UPDATE SET seen=seen+1, last_seen=excluded.last_seen",
        (key, text[:500], kind, now_iso(), company))


def sent_today(con, only_auto: bool = True) -> int:
    """Отклики за сегодня. only_auto: только поданные JobRadar (для дневного лимита)."""
    extra = " AND COALESCE(mode,'') NOT IN ('tracker','manual')" if only_auto else ""
    return con.execute("SELECT COUNT(*) FROM applications WHERE datetime(submitted_at) >= datetime(?)" + extra,
                       (day_start_utc(),)).fetchone()[0]


def _like_escape(x: str) -> str:
    return x.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# Хосты ATS: общий для всех работодателей, по домену компанию не определить
_ATS_HOSTS = ("greenhouse.io", "lever.co", "ashbyhq.com", "workable.com", "breezy.hr", "smartrecruiters.com",
              "recruitee.com", "personio.", "teamtailor.com", "bamboohr.com", "myworkdayjobs.com", "workday.com",
              "dover.com", "jobs.eu.lever.co", "applytojob.com", "icims.com", "jobvite.com", "pinpointhq.com",
              "rippling.com", "join.com", "comeet.com", "notion.site", "wellfound.com", "ycombinator.com")
_SLD = {"co", "com", "org", "net", "gov", "edu", "ac"}


def _g(job, k):
    try:
        return job[k]
    except (KeyError, IndexError, TypeError):
        return None


def _site_domain(host: str) -> str:
    p = host.split(".")
    if len(p) >= 3 and p[-2] in _SLD:
        return ".".join(p[-3:])
    return ".".join(p[-2:]) if len(p) >= 2 else host


def company_keys(job) -> list[str]:
    """Все признаки компании по убыванию надёжности: ats:<ats>:<slug>, host:<домен apply_url> (не агрегатор и не ATS),
    имя через norm_company. job: dict или sqlite3.Row. Пустые не возвращаются."""
    out = []
    ats, slug = (_g(job, "ats") or "").strip().lower(), (_g(job, "ats_slug") or "").strip().lower()
    if slug and ats:
        out.append(f"ats:{ats}:{slug}")
    h = _host(_g(job, "apply_url")).split(":")[0]  # без порта; IP и localhost не домен компании
    if h and "." in h and not re.fullmatch(r"[\d.]+", h) and not any(a in h for a in _AGGREGATORS + _AGG_EXTRA + ("djinni.co",)) and not any(a in h for a in _ATS_HOSTS):
        out.append("host:" + _site_domain(h))
    company = (_g(job, "company") or "").strip()
    nc = norm_company(company)
    if nc and company.lower() not in _NO_COMPANY:
        out.append(nc)
    return out


def company_key(job) -> str:
    """Единый ключ компании для лимитов: ats_slug (с ats) -> домен apply_url -> norm_company. '' если не определить."""
    k = company_keys(job)
    return k[0] if k else ""


def add_company_alias(con, alias: str, key: str) -> None:
    """Слить компании вручную: «Boosta (Polaris)» и «Boosta» уже совпадают через norm_company, а разные бренды/домены так."""
    a = alias if ":" in alias else norm_company(alias)
    k = key if ":" in key else norm_company(key)
    if a and k and a != k:
        con.execute("INSERT INTO company_alias(alias, key) VALUES(?,?) ON CONFLICT(alias) DO UPDATE SET key=excluded.key", (a, k))


def canon_keys(con, keys) -> set[str]:
    """Ключи с учётом таблицы алиасов (один шаг подмены). Таблицы нет (старая БД) -> без алиасов."""
    keys = [k for k in keys if k]
    if not keys:
        return set()
    try:
        al = {r[0]: r[1] for r in con.execute("SELECT alias, key FROM company_alias")}
    except sqlite3.Error:
        al = {}
    return {al.get(k, k) for k in keys}


def _as_job(company_or_job) -> dict:
    return dict(company_or_job) if not isinstance(company_or_job, str) and company_or_job is not None \
        else {"company": company_or_job or ""}


def sent_to_company(con, company, days: int) -> int:
    """Отклики на компанию за N дней: поданные + нажатые «Отправить» без подтверждения (они могли уйти).
    company: строка или вакансия (dict/Row). Компания определяется единым ключом (company_keys) и алиасами:
    совпадение любого признака. Неопределённая компания даёт 0 (иначе склеились бы все вакансии без компании)."""
    mine = canon_keys(con, company_keys(_as_job(company)))
    if not mine:
        return 0
    rows = con.execute(
        "SELECT a.job_id, j.company, j.apply_url, j.ats, j.ats_slug FROM applications a JOIN jobs j ON j.id=a.job_id "
        "WHERE (a.submitted_at IS NOT NULL AND datetime(a.submitted_at) >= datetime('now', ?)) "
        "OR (a.submitted_at IS NULL AND a.notes LIKE ? AND datetime(a.created_at) >= datetime('now', ?))",
        (f"-{days} days", CLICK_MARK + "%", f"-{days} days")).fetchall()
    hit = {r["job_id"] for r in rows if canon_keys(con, company_keys(r)) & mine}
    return len(hit)


_BLOCK_CACHE: tuple[float, frozenset] = (0.0, frozenset())


def blocked_names() -> frozenset:
    """Чёрный список из настроек (нормализованные имена), кэш на 5 секунд."""
    global _BLOCK_CACHE
    if time.time() - _BLOCK_CACHE[0] > 5:
        try:
            from jobradar.config import load_settings
            names = frozenset(n for n in (norm_company(str(x)) for x in load_settings().get("blocked_companies") or []) if n)
        except Exception:
            names = _BLOCK_CACHE[1]
        _BLOCK_CACHE = (time.time(), names)
    return _BLOCK_CACHE[1]


def is_blocked(company_or_job) -> bool:
    """Компания (или slug ATS) в чёрном списке."""
    j = _as_job(company_or_job)
    names = blocked_names()
    return bool(names) and (norm_company(j.get("company") or "") in names or norm_company(j.get("ats_slug") or "") in names)


def company_limit_reasons(con, company, s: dict | None = None, inflight: int = 0) -> list[str]:
    """Причины отказа по лимитам компании: за день, за неделю, кулдаун (per_company_cooldown_days, 0 = выключен).
    inflight: формы этой компании, которые сейчас в полёте (считаются как отправленные)."""
    from jobradar.config import load_settings
    s = s or {}
    out = []
    if is_blocked(company):
        return ["компания в чёрном списке"]
    day = s.get("per_company_day", 1)
    week = s.get("per_company_week", 5)
    total = int((s["per_company_total"] if "per_company_total" in s else load_settings().get("per_company_total", 0)) or 0)
    if total and sent_to_company(con, company, 36500) + inflight >= total:
        out.append("лимит откликов в эту компанию")
    if day and sent_to_company(con, company, 1) + inflight >= day:  # 0 = лимит выключен
        out.append("лимит на компанию за день")
    if week and sent_to_company(con, company, 7) + inflight >= week:
        out.append("лимит на компанию за неделю")
    cd = s["per_company_cooldown_days"] if "per_company_cooldown_days" in s else load_settings().get("per_company_cooldown_days", 0)
    try:
        cd = int(cd or 0)
    except (TypeError, ValueError):
        cd = 0
    if cd > 0 and sent_to_company(con, company, cd) + inflight > 0:
        out.append(f"кулдаун по компании: отклик был менее {cd} дн. назад")
    return out
