"""Что человек сам выбрал в «Фильтрах» (панель). Значения по умолчанию повторяют прежние правила."""
from __future__ import annotations

import re
import threading
import time
from contextlib import contextmanager

from jobradar.config import load_profile, load_settings

DEFAULT = {"level": "open", "roles": [], "custom": "", "exclude": "", "cities": "", "office": False, "c1": False,
           "off": [],      # выключенные встроенные правила (ключи из RULES)
           "rules": [],    # свои правила: {"act": block|require|always, "field": title|text|company|location, "words": "..."}
           "wishes": "",   # пожелания своими словами, их читает ИИ
           "soft_ai": False}
RULES = ("senior", "manager", "level_title", "level_desc", "remote", "country", "residents", "english", "language",
         "non_it", "micro", "student", "paid")
_LOCAL = threading.local()  # пробные настройки для предпросмотра: не задевают идущий в соседнем потоке сбор
_CACHE: list = [0.0, dict(DEFAULT), {"city": "", "custom": "", "exclude": ""}]
_CITY = {"київ": "kyiv", "киев": "kyiv", "kiev": "kyiv", "львів": "lviv", "львов": "lviv", "харків": "kharkiv", "харьков": "kharkiv",
         "одеса": "odesa", "одесса": "odesa", "odessa": "odesa", "дніпро": "dnipro", "днепр": "dnipro", "вінниця": "vinnytsia",
         "винница": "vinnytsia", "запоріжжя": "zaporizhzhia", "запорожье": "zaporizhzhia", "україна": "ukraine", "украина": "ukraine"}
_RX = {"kyiv": r"kyiv|kiev|київ|киев", "lviv": r"lviv|львів|львов", "kharkiv": r"kharkiv|харків|харьков", "odesa": r"odesa|odessa|одес",
       "dnipro": r"dnipro|дніпро|днепр", "vinnytsia": r"vinnytsia|вінниц|винниц", "zaporizhzhia": r"zaporizhzhia|запоріж|запорож",
       "ukraine": r"ukraine|україна|украина|kyiv|kiev|київ|lviv|львів|kharkiv|харків|odesa|dnipro|дніпро|vinnytsia|zaporizhzhia|ternopil|ivano-frankivsk|chernivtsi|uzhhorod|poltava|cherkasy|chernihiv|zhytomyr|rivne|lutsk|mykolaiv|sumy|khmelnytsk|kropyvnytsk"}
# направления вне IT: должности, которые общие правила отсеяли бы как «не IT»
FIELDS = {
    "electronics": ("electronics, radio and hardware engineering",
                    r"radio|\brf\b|electronic|electrical|embedded|firmware|hardware|circuit|\bpcb\b|\bfpga\b|antenna|telecom|signal processing|"
                    r"радіо|радио|електронік|электроник|електрик|схемотехн|зв.язку|связи"),
    "economics": ("economics, finance and accounting",
                  r"econom|financ|account(?:ant|ing)|bookkeep|\baudit|\btax\b|treasury|payroll|budget|credit analyst|risk analyst|fp&a|"
                  r"економіст|экономист|фінанс|финанс|бухгалтер|аудит"),
    "marketing": ("marketing and content", r"marketing|\bsmm\b|copywriter|content (?:manager|creator|writer|specialist)|\bppc\b|media buyer|маркет|контент"),
    "design": ("design", r"designer|\bux\b|\bui/ux\b|graphic|motion|illustrat|дизайн"),
    "operations": ("operations, project and office work",
                   r"project (?:coordinator|assistant)|operations (?:associate|assistant|specialist|coordinator)|office (?:assistant|manager)|"
                   r"virtual assistant|data entry|recruiter|sourcer|\bhr\b|logistic|асистент|ассистент|логіст|логист|рекрутер"),
}


def _words(text: str) -> str:
    """«radio engineer, економіст» -> регулярка по любому из названий."""
    items = [re.escape(x.strip().lower()) for x in str(text or "").split(",") if len(x.strip()) >= 2]
    return "|".join(items)


def _build(chosen: dict) -> tuple[dict, str]:
    p = {**DEFAULT, **(chosen or {})}
    names = [x.strip().lower() for x in str(p["cities"]).split(",") if x.strip()]
    if p["office"] and not names:
        names = [str(load_profile().get("city") or "").strip().lower()]
    return p, "|".join(_RX.get(_CITY.get(n, n), re.escape(n)) for n in names if n)


def get() -> tuple[dict, str]:
    """(настройки, регулярка городов, где годится офис, или пусто). Кэш на 5 секунд: проверка идёт по тысячам вакансий."""
    if getattr(_LOCAL, "trial", None):
        return _LOCAL.trial
    if time.time() - _CACHE[0] > 5:
        try:
            p, city = _build(load_settings().get("filters"))
            _CACHE[1:] = [p, {"city": city}]
        except Exception:
            pass
        _CACHE[0] = time.time()
    return _CACHE[1], _CACHE[2].get("city", "")


@contextmanager
def trial(chosen: dict):
    """Временно считать по другим настройкам (только в этом потоке): предпросмотр «что изменится»."""
    _LOCAL.trial = _build(chosen)
    try:
        yield
    finally:
        _LOCAL.trial = None


def on(rule: str) -> bool:
    p = get()[0]
    return rule not in p["off"] and not (rule == "english" and p["c1"])


def rule_rx(words: str):
    """Слова через запятую или /регулярное выражение/. Битое выражение правило выключает, а не роняет сбор."""
    w = str(words or "").strip()
    try:
        if len(w) > 2 and w.startswith("/") and w.endswith("/"):
            return re.compile(w[1:-1], re.I)
        rx = _words(w)
        return re.compile(rx, re.I) if rx else None
    except re.error:
        return None


def own_rules(job: dict, act: str) -> list[tuple[dict, bool]]:
    """(правило, совпало) для своих правил нужного действия."""
    fields = {"title": job.get("title"), "text": f"{job.get('title')} {job.get('description') or ''}",
              "company": job.get("company"), "location": job.get("location")}
    out = []
    for r in get()[0]["rules"]:
        rx = rule_rx(r.get("words")) if r.get("act") == act else None
        if rx:
            out.append((r, bool(rx.search(str(fields.get(r.get("field")) or "")))))
    return out


def reset() -> None:
    _CACHE[0] = 0.0


def own_city(text: str) -> bool:
    city = get()[1]
    return bool(city) and bool(re.search(city, text or "", re.I))


def extra_role(title: str) -> str | None:
    """Выбранное человеком направление или своё название должности, под которое подходит заголовок."""
    p = get()[0]
    custom = _words(p["custom"])
    if custom and re.search(custom, title or "", re.I):
        return "custom"
    return next((k for k in p["roles"] if k in FIELDS and re.search(FIELDS[k][1], title or "", re.I)), None)


def excluded(title: str) -> str:
    stop = _words(get()[0]["exclude"])
    m = re.search(stop, title or "", re.I) if stop else None
    return m.group(0) if m else ""


_ROLE_NAMES = {"dev": "software development", "qa": "QA and testing", "support": "technical support and system administration",
               "data": "data and analytics", "seo": "SEO"}


def prompt_lines() -> str:
    """Те же выборы для ИИ-проверки: они важнее общих правил."""
    p, _ = get()
    out = []
    if p["level"] == "two":
        out.append("A requirement of up to two years of experience is also level_ok = yes; level_ok = no only for 3+ years, mid, senior or lead.")
    elif p["level"] == "junior":
        out.append("level_ok = yes only when the posting itself says it is junior, intern, trainee, entry level or needs no experience.")
    names = [_ROLE_NAMES.get(r) or (FIELDS.get(r) or (r,))[0] for r in p["roles"]]
    if p["custom"]:
        names.append(f"job titles like: {p['custom']}")
    if names:
        out.append("The candidate looks for: " + "; ".join(names) + ". role_ok = yes for these, including work outside IT, and no for anything else.")
    where = str(p["cities"] or "") or (str(load_profile().get("city") or "") if p["office"] else "")
    if where:
        out.append(f"Office or hybrid work in {where} is also fine (location_ok = yes).")
    if not on("english"):
        out.append("A C1 English requirement is not a reason to refuse.")
    if not on("remote"):
        out.append("Office and hybrid jobs are fine too.")
    if not on("country"):
        out.append("Do not refuse a job only because it names another country.")
    if not on("level_desc") or not on("senior"):
        out.append("Do not refuse a job only because of the required level or years of experience.")
    if p["soft_ai"]:
        out.append("Be lenient: when in doubt, apply. A missed chance is worse than a wasted application.")
    for r in p["rules"]:
        if r.get("words"):
            out.append(f"{ {'block': 'Never apply when', 'require': 'Apply only when', 'always': 'Always fine when'}.get(r.get('act'), 'Note:')} "
                       f"{r.get('field')} mentions: {str(r['words'])[:200]}")
    if p["wishes"]:
        out.append(f"The candidate's wishes in their own words, follow them when deciding: {str(p['wishes'])[:1500]}")
    return ("\nThe candidate's own choices, they override the rules above:\n" + "\n".join(out)) if out else ""
