"""Вход на сайты вакансий в окне самой программы.

Пароль программа не видит и не хранит: человек входит сам, а браузер JobRadar запоминает сессию в своей папке (data/browser_profile).
На сайтах под аккаунтом программа сама ничего не нажимает и не собирает: открывает страницу, дальше человек."""
from __future__ import annotations

from urllib.parse import urlparse

from jobradar import db
from jobradar.util import check_public_url, now_iso

# ключ: (название, страница входа, домены, можно ли заполнять анкету программой)
SITES = {
    "linkedin": ("LinkedIn", "https://www.linkedin.com/login", ("linkedin.com",), False),
    "indeed": ("Indeed", "https://secure.indeed.com/auth", ("indeed.com",), False),
    "djinni": ("Djinni", "https://djinni.co/login", ("djinni.co",), True),
    "dou": ("DOU", "https://jobs.dou.ua/", ("dou.ua",), False),  # DOU запрещает автоматические отклики: анкету не заполняем
    "workua": ("Work.ua", "https://www.work.ua/jobseeker/login/", ("work.ua",), True),
    "robotaua": ("robota.ua", "https://robota.ua/", ("robota.ua", "rabota.ua"), True),
    "himalayas": ("Himalayas", "https://himalayas.app/login", ("himalayas.app",), True),
    "wellfound": ("Wellfound", "https://wellfound.com/login", ("wellfound.com",), True),
}
WAIT_S = 15 * 60


def site_for(url: str | None) -> str:
    """Ключ сайта по ссылке или пусто."""
    try:
        host = (urlparse(url or "").hostname or "").lower()
    except ValueError:
        return ""
    return next((k for k, (_, _, domains, _) in SITES.items() if any(host == d or host.endswith("." + d) for d in domains)), "")


def state() -> list[dict]:
    seen = db.kv_get("accounts", {})
    return [{"key": k, "name": v[0], "at": seen.get(k, "")} for k, v in SITES.items()]


def _window(url: str) -> None:
    """Видимое окно с сохранённой сессией; ждём, пока человек его закроет."""
    from playwright.sync_api import sync_playwright
    from jobradar.apply import BROWSER_LOCK, USER_WAITING, _launch
    USER_WAITING[0] += 1  # фоновые отклики не занимают профиль, пока окно у человека
    try:
        with BROWSER_LOCK, sync_playwright() as pw:
            ctx = _launch(pw, headless=False)
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
                for _ in range(WAIT_S * 2):
                    if not ctx.pages:
                        break
                    ctx.pages[0].wait_for_timeout(500)
            except Exception as e:
                if "closed" not in str(e).lower():  # окно закрыли крестиком: это и есть конец
                    raise
            finally:
                try:
                    ctx.close()
                except Exception:
                    pass
    finally:
        USER_WAITING[0] -= 1


def connect(site: str) -> str:
    name, url, _, _ = SITES[site]
    _window(url)
    db.kv_set("accounts", {**db.kv_get("accounts", {}), site: now_iso()})
    return f"{name}: окно закрыто"


def browse(url: str) -> str:
    """Открыть вакансию в окне программы: под тем аккаунтом, куда человек уже вошёл."""
    _window(check_public_url(url))
    return "окно закрыто"


def logout(site: str) -> None:
    """Забыть вход: удалить cookies этого сайта из профиля программы."""
    import re
    from playwright.sync_api import sync_playwright
    from jobradar.apply import BROWSER_LOCK, _launch
    with BROWSER_LOCK, sync_playwright() as pw:
        ctx = _launch(pw, headless=True)
        try:
            for d in SITES[site][2]:
                ctx.clear_cookies(domain=re.compile(rf"(^|\.){re.escape(d)}$"))
        finally:
            ctx.close()
    seen = db.kv_get("accounts", {})
    seen.pop(site, None)
    db.kv_set("accounts", seen)
