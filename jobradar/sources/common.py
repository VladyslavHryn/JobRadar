"""Общее для сборщиков: формат вакансии, разбор зарплаты."""
from __future__ import annotations

import re

# Курсы к USD: ПРИБЛИЗИТЕЛЬНЫЕ, на конец 2026, нужны только чтобы грубо отсечь «зарплата ниже порога» и показать
# порядок величины. Не для расчётов. Валюты вне таблицы дают None (а не «1 к 1», как было раньше).
FX = {"USD": 1.0, "$": 1.0, "EUR": 1.08, "€": 1.08, "GBP": 1.27, "£": 1.27, "PLN": 0.25, "UAH": 0.024,
      "CHF": 1.13, "CAD": 0.73, "SEK": 0.095, "CZK": 0.043, "DKK": 0.145, "NOK": 0.092, "AUD": 0.66, "INR": 0.012,
      "BRL": 0.18, "MXN": 0.052, "TRY": 0.029, "RON": 0.22, "HUF": 0.0027, "JPY": 0.0066, "ARS": 0.001,
      "COP": 0.00024, "CLP": 0.0011, "PEN": 0.27, "NZD": 0.6, "SGD": 0.74, "HKD": 0.128, "ILS": 0.27,
      "ZAR": 0.055, "AED": 0.272, "SAR": 0.267, "BGN": 0.55, "RSD": 0.0092, "KZT": 0.002, "PHP": 0.017,
      "IDR": 0.00006, "VND": 0.00004, "THB": 0.029, "MYR": 0.22, "KRW": 0.00072, "CNY": 0.138, "EGP": 0.02,
      "NGN": 0.00065, "KES": 0.0077, "PKR": 0.0036, "BDT": 0.0083, "GEL": 0.37, "ISK": 0.0072}


def norm_period(period: str | None, default: str = "annual") -> str:
    """'per-year-salary', 'yearly', 'Y', 'hour', 'per-week-salary' -> annual|month|week|day|hour."""
    p = (period or "").lower().replace("per-", "").replace("per ", "").strip(" -_/")
    if not p:
        return default
    for pref, name in (("ann", "annual"), ("y", "annual"), ("mon", "month"), ("m", "month"), ("w", "week"),
                       ("d", "day"), ("h", "hour")):
        if p.startswith(pref):
            return name
    return default


_PERIOD_TO_MONTH = {"annual": 1 / 12, "month": 1.0, "week": 52 / 12, "day": 21.0, "hour": 160.0}


def job(*, url: str, company: str, title: str, source: str, location: str = "", description: str = "",
        apply_url: str | None = None, ats: str | None = None, ats_slug: str | None = None,
        ats_job_id: str | None = None, posted_at: str | None = None, salary: str | None = None,
        salary_min_usd: int | None = None, seniority_hint: str | None = None, remote: bool | None = None) -> dict:
    if not salary_min_usd and (salary or description):
        salary_min_usd = monthly_usd_from_text(salary or "") or (None if salary else monthly_usd_from_text(description[:4000], strict=True))
    return {
        "url": url.strip(), "apply_url": (apply_url or url).strip(), "company": (company or "?").strip(),
        "title": (title or "").strip(), "location": (location or "").strip(), "description": description or "",
        "source": source, "ats": ats or detect_ats(apply_url or url), "ats_slug": ats_slug, "ats_job_id": ats_job_id,
        "posted_at": posted_at, "salary": salary, "salary_min_usd": salary_min_usd,
        "seniority_hint": seniority_hint, "remote": remote,
    }


def detect_ats(url: str | None) -> str | None:
    if not url:
        return None
    u = url.lower()
    for key, ats in (("greenhouse.io", "greenhouse"), ("lever.co", "lever"), ("ashbyhq.com", "ashby"),
                     ("workable.com", "workable"), ("smartrecruiters.com", "smartrecruiters"),
                     ("recruitee.com", "recruitee"), ("bamboohr.com", "bamboohr"), ("breezy.hr", "breezy"),
                     ("personio.", "personio"), ("teamtailor.com", "teamtailor"), ("dover.com", "dover"), ("pinpointhq.com", "pinpoint"), ("jobs.gem.com", "gem"), ("jobscore.com", "jobscore"),
                     ("himalayas.app", "himalayas"), ("myworkdayjobs.com", "workday"), ("jobvite.com", "jobvite"),
                     ("icims.com", "icims"), ("linkedin.com", "linkedin"), ("wellfound.com", "wellfound")):
        if key in u:
            return ats
    return "other"


_MONEY = re.compile(
    r"(?P<cur>[$€£]|USD|EUR|GBP|PLN|UAH|CHF|CAD)\s?(?P<a>\d[\d,.\s]*\d|\d)\s?(?P<ka>k)?"
    r"(?:\s?(?:-|–|—|to)\s?(?:[$€£]|USD|EUR|GBP|PLN|UAH|CHF|CAD)?\s?(?P<b>\d[\d,.\s]*\d|\d)\s?(?P<kb>k)?)?"
    r"(?P<per>\s?(?:/|per|a)\s?(?:hour|hr|h|month|mo|year|yr|annum|annual))?", re.I)


def _num(s: str, k: str | None) -> float:
    s = s.replace(" ", "").replace("\u00a0", "")
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", s):
        s = re.sub(r"[.,]", "", s)
    else:
        s = s.replace(",", "")
    try:
        v = float(s)
    except ValueError:
        return 0
    return v * 1000 if k else v


def monthly_usd_from_text(text: str, strict: bool = False) -> int | None:
    """Нижняя граница зарплаты в USD/мес. strict: только если есть период или 'k'."""
    for m in _MONEY.finditer(text or ""):
        cur = m.group("cur").upper()
        a = _num(m.group("a"), m.group("ka") or m.group("kb") if m.group("b") else m.group("ka"))
        if a <= 0:
            continue
        per = (m.group("per") or "").lower()
        if strict and not per and not (m.group("ka") or m.group("kb")):
            continue
        rate = FX.get(cur, FX.get(m.group("cur"), 1.0))
        if "h" in per and "month" not in per:
            monthly = a * 160
        elif "mo" in per:
            monthly = a
        elif "y" in per or "annu" in per or a >= 12000:
            monthly = a / 12
        else:
            monthly = a
        usd = monthly * rate
        if 100 <= usd <= 60000:
            return int(usd)
    return None


def salary_str(lo, hi, cur: str | None, period: str | None) -> str | None:
    if not lo and not hi:
        return None
    cur = cur or "USD"
    p = {"annual": "/год", "month": "/мес", "week": "/нед", "day": "/день", "hour": "/ч"}.get(
        norm_period(period, "") if period else "", "")
    f = lambda v: f"{int(float(v)):,}".replace(",", " ")  # Recruitee отдаёт сумму строкой «90.00»
    return f"{cur} {f(lo) if lo else ''}{'–' + f(hi) if hi and hi != lo else ''}{p}".strip()


def monthly_usd(lo, cur: str | None, period: str | None) -> int | None:
    """Нижняя граница -> USD/мес. Неизвестная валюта -> None (не гадаем курс)."""
    if not lo:
        return None
    key = (cur or "USD").strip()
    rate = FX.get(key.upper(), FX.get(key))
    if rate is None:
        return None
    try:
        v = float(lo) * _PERIOD_TO_MONTH[norm_period(period)]
    except (TypeError, ValueError):
        return None
    return int(v * rate)


def needs_text(location: str, remote=None) -> bool:
    """Стоит ли качать описание. Офис в чужом городе без remote отсекается по одной локации, текст ничего не изменит."""
    from jobradar.filter import location_hopeless
    return not location_hopeless(location, remote)
