"""Скоринг 0–100 по правилам: порядок в очереди."""
from __future__ import annotations

import re

from jobradar.filter import ALLOW_LOC, JUNIOR, role_type
from jobradar.util import age_days

ROLE_POINTS = {"dev": 30, "data": 22, "qa": 22, "support": 18, "seo": 18, "ops": 12,
               # выбранные направления: выше там, где у джуна с опытом сайтов и скриптов шансы лучше
               "web": 26, "ai_auto": 26, "nocode": 20, "gamedev": 20, "saas_support": 20, "linkbuilding": 18, "content": 16, "ppc": 14, "va": 12, "ai_qa": 12}
SUPPORTED_ATS = {"greenhouse", "lever", "ashby", "workable", "breezy", "bamboohr", "smartrecruiters",
                 "personio", "recruitee", "teamtailor"}


# признаки работы вроде 360dialog: ИИ это инструмент и продукт, а не строчка «мы используем ИИ»
AI_BUILD = re.compile(r"\b(claude|cursor|copilot|codex|llms?|ai agents?|agentic|mcp|n8n|rag|prompt engineering|openai|anthropic)\b", re.I)

HOT_THRESHOLD_DEFAULT = 65


def hot_threshold(settings: dict | None) -> int:
    """Порог «горячей» вакансии для уведомлений: отдельная настройка, не связана с min_score."""
    try:
        return int((settings or {}).get("hot_threshold", HOT_THRESHOLD_DEFAULT))
    except (TypeError, ValueError):
        return HOT_THRESHOLD_DEFAULT


def stack_terms(profile: dict) -> list[str]:
    return [s.lower() for s in (profile.get("stack") or [])]


def score(j: dict, profile: dict) -> tuple[int, list[str]]:
    reasons = []
    title = j.get("title", "")
    text = f"{title}\n{j.get('description', '')}".lower()
    rt = j.get("role_type") or role_type(title) or "dev"
    pts = ROLE_POINTS.get(rt, 10)
    reasons.append(f"роль {rt} +{pts}")
    total = pts

    hits = [t for t in stack_terms(profile) if re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", text)]
    sp = min(25, len(hits) * 5)
    if sp:
        total += sp
        reasons.append(f"стек {', '.join(hits[:6])} +{sp}")

    smin = j.get("salary_min_usd")
    if j.get("salary") or smin:
        total += 10
        reasons.append("есть зарплата +10")
        want = (profile.get("salary") or {}).get("full_time_usd_month", 1000)
        if smin and smin >= want:
            total += 5
            reasons.append(f"≥ ${want}/мес +5")

    a = age_days(j.get("posted_at"))
    if a is not None:
        fp = 15 if a < 3 else 10 if a < 7 else 6 if a < 14 else 2
        total += fp
        reasons.append(f"{int(a)} дн. +{fp}")
    else:
        total += 4
        reasons.append("дата неизвестна +4")

    lvl = j.get("_level")
    if lvl in ("desc_years", "desc_words"):
        total -= 8
        reasons.append("джун только по описанию −8")
    elif lvl == "desc_none":
        total -= 6
        reasons.append("опыт в описании не указан −6")
    elif lvl == "desc_exp":
        total -= 12
        reasons.append("просят опыт без срока −12")
    elif lvl == "ua_company":
        total -= 3
        reasons.append("опыт не указан, компания из UA-списка −3")
    elif lvl == "support":
        total -= 4
        reasons.append("саппорт без уровня −4")
    if j.get("_wide"):
        total += 4
        reasons.append("одна роль открыта в разных частях света: похоже, нанимают отовсюду +4")
    elif j.get("_loc_soft"):
        total -= 15
        reasons.append("remote в одной стране Европы: проверь, берут ли из Украины −15")

    built = {m.lower() for m in AI_BUILD.findall(text)}
    if len(built) >= 2 and lvl not in ("desc_years", "desc_exp") and rt in ("dev", "data", "ai_auto", "nocode", "web", "qa"):
        total += 12
        reasons.append(f"строят продукт с ИИ и не требуют лет опыта ({', '.join(sorted(built)[:3])}) +12")

    if j.get("_ua_friendly"):
        total += 8
        reasons.append("компания нанимает из Украины +8")
    loc = (j.get("location") or "").lower()
    if re.search(r"ukraine|україна|kyiv|kiev", loc):
        total += 10
        reasons.append("Украина в локации +10")
    elif ALLOW_LOC.search(loc):
        total += 6
        reasons.append("Европа/весь мир +6")

    if j.get("ats") in SUPPORTED_ATS:
        total += 5
        reasons.append(f"автоформа {j.get('ats')} +5")
    elif j.get("ats") in ("dover", "linkedin", "wellfound", "workday", "icims"):
        total -= 5
        reasons.append(f"{j.get('ats')}: только вручную −5")

    if JUNIOR.search(title):
        total += 5
        reasons.append("джун в заголовке +5")
    return max(0, min(100, total)), reasons
