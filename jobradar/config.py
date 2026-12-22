"""Пути, настройки, профиль (всё в SQLite), ключи из .env."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import yaml

from jobradar.util import atomic_write_text

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
LOGS = DATA / "logs"
SHOTS = DATA / "shots"
BROWSER_PROFILE = DATA / "browser_profile"
DB_PATH = ROOT / "jobradar.db"
COMPANIES_PATH = ROOT / "companies.yaml"
CV_DIR = ROOT / "cv"
ENV_PATH = ROOT / ".env"
TRACKER_XLSX = ROOT.parent / "Отклики_2026-12" / "отклики_2026-12.xlsx"

for p in (DATA, LOGS, SHOTS):
    p.mkdir(parents=True, exist_ok=True)

# Режимы: search — только поиск; fill — заполнить, но не отправлять; auto — полный автомат.
DEFAULT_SETTINGS = {
    "mode": "fill",
    "score_threshold": 0,
    "daily_limit": 25,
    "per_company_week": 5,
    "per_company_total": 3,  # всего откликов в одну компанию за всё время; 0 = без лимита (настраивается в «Фильтрах»)
    "per_company_day": 1,
    "max_age_days": 30,
    "background_search": True,  # пока панель открыта, понемногу обходить реестр компаний (ничего не отправляет)
    "relaxed_location": True,  # remote в одной стране Европы: в ленту со штрафом −15
    "ai_provider": "codex",  # codex = аккаунт ChatGPT через Codex CLI; claude = API-ключ или Claude Code; gemini = ключ GEMINI_API_KEY
    "gemini_model": "gemini-flash-latest",  # псевдоним Google на свежую Flash-модель
    "codex_model": "",  # пусто = модель Codex по умолчанию для аккаунта ChatGPT
    "codex_effort": "medium",
    "claude_model": "claude-sonnet-5-5",
    "claude_effort": "medium",
    "autopilot": False,  # без подтверждений: ответы ИИ принимаются сами, сомнительные вакансии отправляются, расписание тоже шлёт
    "autoapply_after_search": False,  # расписание: True = само отправляет, False = только собирает; кнопка в панели отправляет всегда
    "tailor_cv": True,  # подправлять резюме под вакансию (только факты из настоящего резюме)
    "enable_jobspy": False,  # Indeed/JobSpy: условия Indeed запрещают скрейпинг, по умолчанию выключено
    "headless": True,
    "telegram_enabled": False,
    "windows_toast": True,
    "sources": {
        "ats": True, "himalayas": True, "remotive": True, "remoteok": True,
        "jobicy": True, "wwr": True, "hn": True, "euremotejobs": True,
    },
    # реестр компаний на этих системах не обходим (свои компании проверяются всё равно): Workable отвечает 429,
    # у join и Workday тысячи досок и почти ни одной подходящей удалённой вакансии
    "skip_ats": ["workable", "join", "workday"],
    "role_keywords_extra": [],
    "lang": "ru",  # язык панели, Telegram и пояснений ИИ: ru, uk, en (меняется переключателем вверху панели)
    "filters": {"level": "open", "roles": [], "custom": "", "exclude": "", "cities": "", "office": False, "c1": False},  # «Фильтры» в панели
    "filters_done": False,  # опросник уже заполнен
    "blocked_companies": [],  # чёрный список: вакансии этих компаний не собираем и не отправляем (имя без Inc/Ltd)
    "retention_days_shots": 30,  # скриншоты форм (ПДн) старше N дней удаляются; 0 = не чистить
    "retention_days_logs": 30,  # логи откликов старше N дней удаляются; 0 = не чистить
}


def _merge(base: dict, user: dict, only_known: bool = False) -> dict:
    for k, v in (user or {}).items():
        if only_known and k not in DEFAULT_SETTINGS:
            continue
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            base[k].update(v)
        else:
            base[k] = v
    return base


def load_settings() -> dict:
    from jobradar import db
    return _merge(json.loads(json.dumps(DEFAULT_SETTINGS)), db.kv_get("settings", {}))


def save_settings(new: dict) -> dict:
    from jobradar import db
    s = _merge(load_settings(), new, only_known=True)
    db.kv_set("settings", s)
    return s


_ENV_FROM_FILE: set[str] = set()  # ключи, выставленные из .env (их можно перезаписать более поздней строкой)


def load_env() -> None:
    """Читает .env в os.environ. Значения никуда не печатаются."""
    if not ENV_PATH.exists():
        return
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        # пустая строка (остаток шаблона) не должна перекрывать заполненную ниже; заданное снаружи окружение главнее файла
        if v and (not os.environ.get(k) or k in _ENV_FROM_FILE):
            os.environ[k] = v
            _ENV_FROM_FILE.add(k)


def load_yaml(path: Path, default):
    if not path.exists():
        return default
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if data is not None else default


def save_yaml(path: Path, data) -> None:
    """Атомарно: tmp + os.replace, читатель не увидит половину файла."""
    atomic_write_text(path, yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=120))


_yaml_lock = threading.RLock()  # один на все YAML: правок мало, ждать не страшно


def update_yaml(path: Path, fn, default=None):
    """Читает YAML, отдаёт данные в fn(data) (меняет на месте или возвращает новые), пишет атомарно, всё под Lock.
    Если файл существует, но не читается, ничего не пишем (не затираем) и поднимаем исключение.
    Возвращает итоговые данные."""
    if default is None:
        default = {}
    with _yaml_lock:
        if Path(path).exists():
            data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
            data = default if data is None else data
        else:
            data = default
        res = fn(data)
        if res is not None:
            data = res
        save_yaml(path, data)
        return data


def load_profile() -> dict:
    from jobradar import db
    p = db.kv_get("profile")
    return p if p is not None else load_yaml(ROOT / "profile.example.yaml", {})


def save_profile(p: dict) -> None:
    from jobradar import db
    db.kv_set("profile", p)


def load_facts() -> str:
    from jobradar import db
    return db.kv_get("facts", "") or ""


def load_letter_template() -> str:
    from jobradar import db
    return db.kv_get("letter_template", "") or ""


def import_files() -> list[str]:
    """Один раз при переходе на базу: перенести профиль, ответы, факты, шаблон письма и настройки из старых файлов.
    Перенесённые файлы уезжают в data/imported/ и больше не читаются."""
    from jobradar import db
    done, old = [], DATA / "imported"

    def move(path: Path):
        old.mkdir(parents=True, exist_ok=True)
        path.replace(old / path.name)
        done.append(path.name)
    jobs = [("profile", ROOT / "profile.yaml", lambda p: load_yaml(p, {})), ("facts", ROOT / "facts.md", lambda p: p.read_text(encoding="utf-8")),
            ("letter_template", ROOT / "cover_letter_template.md", lambda p: p.read_text(encoding="utf-8")),
            ("settings", ROOT / "settings.json", lambda p: {k: v for k, v in json.loads(p.read_text(encoding="utf-8")).items()
                                                        if k != "score_threshold"})]  # порог баллов убран из панели: подходит ли вакансия, решает ИИ
    for key, path, read in jobs:
        if path.exists() and db.kv_get(key) is None:
            db.kv_set(key, read(path))
            move(path)
    bank = ROOT / "answers_bank.yaml"
    if bank.exists():
        with db.db() as con:
            empty = con.execute("SELECT COUNT(*) FROM answers").fetchone()[0] == 0
            if empty:
                for e in load_yaml(bank, []):
                    db.answer_put(con, e)
        if empty:
            move(bank)
    return done
