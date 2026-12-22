"""Кто кандидат: всё, что раньше было зашито в коде про одного человека, берётся из профиля."""
from __future__ import annotations


def english(p: dict) -> str:
    """«B1», «B2»…: поле english или строка English в languages."""
    if p.get("english"):
        return str(p["english"]).strip()
    for x in p.get("languages") or []:
        if str(x.get("language", "")).lower().startswith("eng"):
            return str(x.get("level") or "").strip()
    return ""


def place(p: dict) -> str:
    return ", ".join(str(x) for x in (p.get("city"), p.get("country")) if x) or "Ukraine"


def study(p: dict) -> str:
    """«BSc Software Engineering at KSE (2025-2029)» или пусто."""
    e = p.get("education") or {}
    what = e.get("degree") or e.get("field")
    if not what or not e.get("school"):
        return ""
    years = "-".join(str(x) for x in (e.get("start"), e.get("end")) if x)
    return f"{what} at {e['school']}" + (f" ({years})" if years else "")


def experience(p: dict) -> str:
    job = p.get("current_job") or {}
    if job.get("company"):
        since = f" since {job['start']}" if job.get("start") else ""
        return f"{job.get('title') or 'current job'} at {job['company']}{since}"
    return ""


def brief(p: dict) -> str:
    """Короткое описание кандидата для ИИ-проверки «подходит ли вакансия»."""
    e = p.get("education") or {}
    lines = [f"Candidate: lives in {place(p)}; {p.get('citizenship') or 'Ukrainian'} citizen; no work permit, visa or residence anywhere else; "
             "will not relocate before getting an offer."]
    facts = []
    if study(p):
        facts.append(f"{'Graduated: ' if e.get('completed') else 'Student, no completed degree yet: '}{study(p)}" + (f", {e['status']}" if e.get("status") else "") + ".")
    facts.append(f"Commercial experience: {p.get('years_experience') or 'under 1'} year(s)" + (f", {experience(p)}" if experience(p) else "") + ".")
    if p.get("stack"):
        facts.append("Skills: " + ", ".join(map(str, p["stack"][:40])) + ".")
    lines.append(" ".join(facts))
    wants = p.get("wants") or ("any junior IT job: software development (web, backend, frontend, full stack), QA/testing, "
                               "technical support, data/automation, technical SEO")
    lines.append(f"Wants {wants}." + (f" English {english(p)}." if english(p) else ""))
    return "\n".join(lines)
