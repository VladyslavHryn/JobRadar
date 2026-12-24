"""Помощники по конкретной вакансии: резюме под неё, подготовка к собесу, сообщения, пробелы в навыках.
Идея и набор функций взяты из career-ops (MIT, (c) 2026 Santiago Fernández de Valderrama), код свой.
Правила для ИИ лежат рядом, в prompts/*.md: их можно править без программирования."""
import html
import json
import logging
import re
from pathlib import Path

from jobradar import db
from jobradar.filter.agent import clean
from jobradar.profile.answerer import _call_json, _sources, _untrusted
from jobradar.config import DATA, load_profile
from jobradar.util import atomic_write_text

log = logging.getLogger("jobradar")
PROMPTS = Path(__file__).parent / "prompts"
DIR = DATA / "career"
TAILORED = DATA / "tailored"
CV_VERSION = 4  # 2026-12-24: обычные резюме обновились, проекты берутся и из фактов; сделанные раньше под вакансию делаются заново
KINDS = ("cv", "interview", "outreach")

_S = {"type": "string"}
_L = {"type": "array", "items": _S}


def _obj(**props):
    return {"type": "object", "additionalProperties": False, "properties": props, "required": list(props)}


def _arr(**props):
    return {"type": "array", "items": _obj(**props)}


SCHEMAS = {
    "cv": _obj(headline=_S, summary=_S, skills=_L, sections=_arr(title=_S, items=_arr(title=_S, subtitle=_S, bullets=_L)), education=_L, languages=_L, achievements=_L, changes=_L),
    "interview": _obj(questions=_arr(q=_S, hint=_S), stories=_L, study=_L, ask_them=_L),
    "outreach": _obj(recruiter_message=_S, followup_email=_S),
}


def cv_text(job: dict) -> str:
    from pypdf import PdfReader
    from jobradar.apply.base import pick_cv
    cv = pick_cv(job)
    if not cv:
        raise ValueError("нет резюме в PDF: добавь его в разделе «Профиль»")
    return "\n".join(p.extract_text() or "" for p in PdfReader(str(cv)).pages)


def load(job_id: int) -> dict:
    out = {}
    for k in KINDS:
        try:
            out[k] = json.loads((DIR / f"{int(job_id)}_{k}.json").read_text(encoding="utf-8"))
        except Exception:
            pass
    return out


def tailored_pdf(job_id) -> Path | None:
    found = sorted((TAILORED / str(int(job_id))).glob("*.pdf")) if job_id else []
    return found[0] if found else None


def ensure_tailored(job: dict, build: bool) -> Path | None:
    """Резюме под вакансию: готовое или новое (build). Не вышло или нет описания: None, пойдёт обычное резюме."""
    ready = tailored_pdf(job.get("id"))
    if ready and load(job["id"]).get("cv", {}).get("v") == CV_VERSION:
        return ready
    if not build or len(clean(job.get("description"))) < 400:
        return ready
    try:
        make(job, "cv")
        return tailored_pdf(job["id"])
    except Exception as e:
        log.info("резюме под вакансию %s не сделано: %s", job.get("id"), str(e)[:160])
        return ready


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9а-яіїєґ+#]+", "", (s or "").lower())


def guard_cv(r: dict, source: str) -> list[str]:
    """Убрать всё, чего нет в настоящем резюме: навыки, места, строки с новыми числами или чужими технологиями. Возвращает, что убрано."""
    src = _norm(source)
    nums = set(re.findall(r"\d+", source))
    dropped: list[str] = []
    foreign = [_TECH_RX[k] for k in _FOREIGN if not re.search(TECH[k], source, re.I)]  # технологии, которых у человека нет

    def ok_numbers(text):
        return all(n in nums for n in re.findall(r"\d+", text or "")) and not any(rx.search(text or "") for rx in foreign)

    def ok_skill(s):
        n = _norm(s)
        if len(n) <= 4:  # «Java» нашлась бы внутри «JavaScript», «Go» внутри «good»: короткие только целым словом
            return bool(n) and bool(re.search(rf"(?<![\w#+]){re.escape(s.strip())}(?![\w#+])", source, re.I))
        return n in src and ok_numbers(s)

    def keep(items, test):
        good = []
        for x in items:
            (good if test(x) else dropped).append(x if test(x) else str(x.get("title") if isinstance(x, dict) else x))
        return good

    r["skills"] = keep(r.get("skills") or [], ok_skill)
    for sec in r.get("sections") or []:
        items = keep(sec.get("items") or [], lambda it: all(w in src for w in map(_norm, re.findall(r"\w{4,}", it.get("title") or ""))))
        for it in items:
            it["bullets"] = keep(it.get("bullets") or [], ok_numbers)
            if not ok_numbers(it.get("subtitle")):
                dropped.append(it["subtitle"])
                it["subtitle"] = ""
        sec["items"] = items
    for k in ("education", "languages", "achievements"):  # строки из этих разделов тоже без новых чисел
        r[k] = keep(r.get(k) or [], ok_numbers)
    for k in ("summary", "headline"):
        if not ok_numbers(r.get(k)):
            dropped.append(r[k])
            r[k] = ""
    return dropped


def cv_html(r: dict, p: dict) -> str:
    e = html.escape
    name = p.get("full_name") or f"{p.get('first_name', '')} {p.get('last_name', '')}".strip()
    contacts = " · ".join(e(str(x)) for x in (p.get("email"), p.get("phone"), ", ".join(filter(None, (p.get("city"), p.get("country")))),
                                               p.get("linkedin"), p.get("github"), p.get("portfolio")) if x)
    body = []
    if r.get("summary"):
        body.append(f"<p>{e(r['summary'])}</p>")
    if r.get("skills"):
        body.append(f"<h2>Skills</h2><p>{e(', '.join(r['skills']))}</p>")
    for sec in r.get("sections") or []:
        if not sec.get("items"):
            continue
        body.append(f"<h2>{e(sec['title'])}</h2>")
        for it in sec["items"]:
            lis = "".join(f"<li>{e(b)}</li>" for b in it.get("bullets") or [])
            body.append(f"<h3>{e(it.get('title') or '')}</h3><div class='s'>{e(it.get('subtitle') or '')}</div>" + (f"<ul>{lis}</ul>" if lis else ""))
    for key, title in (("education", "Education"), ("languages", "Languages"), ("achievements", "Achievements")):
        if r.get(key):
            body.append(f"<h2>{title}</h2><ul>{''.join(f'<li>{e(x)}</li>' for x in (" · ".join(v.split(chr(10))) for v in r[key]))}</ul>")
    css = ("body{font:10.5pt/1.4 Arial,Helvetica,sans-serif;color:#111}h1{font-size:19pt;margin:0}h2{font-size:11.5pt;border-bottom:1px solid #999;"
           "margin:12px 0 5px}h3{font-size:10.5pt;margin:7px 0 0}.s,.c{color:#555}ul{margin:3px 0 0;padding-left:16px}p{margin:5px 0}")
    return (f"<!doctype html><meta charset='utf-8'><style>{css}</style><h1>{e(name)}</h1><div>{e(r.get('headline') or '')}</div>"
            f"<div class='c'>{contacts}</div>{''.join(body)}")


def render_pdf(page_html: str, out: Path) -> None:
    from playwright.sync_api import sync_playwright
    out.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        b = pw.chromium.launch(headless=True)
        try:
            page = b.new_page()
            page.set_content(page_html)
            page.pdf(path=str(out), format="A4", margin={k: "14mm" for k in ("top", "bottom", "left", "right")})
        finally:
            b.close()


def make(job: dict, kind: str) -> dict:
    profile = load_profile()
    _, facts = _sources(job, profile)
    source = cv_text(job)
    desc = clean(job.get("description"))
    user = (f"<cv>\n{source}\n</cv>\n<facts>\n{facts}\n</facts>\n<untrusted_job>\n{_untrusted(job.get('company'))} | "
            f"{_untrusted(job.get('title'))}\n{_untrusted(desc) or 'описания нет'}\n</untrusted_job>")
    r = _call_json((PROMPTS / f"{kind}.md").read_text(encoding="utf-8"), user, SCHEMAS[kind], 6000)
    if kind == "cv":
        r["v"] = CV_VERSION
        r["dropped"] = guard_cv(r, source + "\n" + facts)
        if not any(s.get("items") for s in r.get("sections") or []):
            raise ValueError("после проверки фактов в резюме ничего не осталось, попробуй ещё раз")
        flat = re.sub(r"\s+", "", source).lower()  # в PDF заголовки бывают с пробелом внутри: «L ANGUAGES»
        lost = [k for k in ("education", "languages", "achievements") if k in flat and not r.get(k)]
        if lost:
            raise ValueError(f"резюме вышло без разделов: {', '.join(lost)}. Попробуй ещё раз")
        who = "_".join(x for x in (profile.get("first_name"), profile.get("last_name")) if x) or "Candidate"
        render_pdf(cv_html(r, profile), TAILORED / str(job["id"]) / f"{re.sub(r'[^A-Za-z0-9_-]+', '_', who)}_CV.pdf")
    DIR.mkdir(parents=True, exist_ok=True)
    atomic_write_text(DIR / f"{int(job['id'])}_{kind}.json", json.dumps(r, ensure_ascii=False, indent=1))
    return r


TECH = {"Python": r"python", "JavaScript": r"javascript", "TypeScript": r"typescript", "React": r"react", "Node.js": r"node\.?js",
        "SQL": r"sql", "PostgreSQL": r"postgres", "Docker": r"docker", "Kubernetes": r"kubernetes|k8s", "AWS": r"aws", "Azure": r"azure",
        "GCP": r"gcp|google cloud", "Java": r"java(?!script)", "C#": r"c#", ".NET": r"\.net", "Go": r"golang", "PHP": r"php", "Ruby": r"ruby|rails",
        "Vue": r"vue(\.js)?", "Angular": r"angular", "Next.js": r"next\.?js", "Django": r"django", "FastAPI": r"fastapi", "Git": r"git",
        "Linux": r"linux", "CI/CD": r"ci/cd", "Terraform": r"terraform", "GraphQL": r"graphql", "REST API": r"rest(ful)? api",
        "HTML/CSS": r"html|css", "Tailwind": r"tailwind", "MongoDB": r"mongo(db)?", "Redis": r"redis", "Unit testing": r"unit test\w*"}
_TECH_RX = {k: re.compile(rf"(?<![\w.#])(?:{v})(?![\w#])", re.I) for k, v in TECH.items()}


# Только однозначные названия: «REST API», Linux (в резюме Ubuntu) и .NET (ASP.NET) пишут по-разному, их не проверяем.
_FOREIGN = ("Kubernetes", "AWS", "GCP", "Java", "Go", "PHP", "Ruby", "Vue", "Angular", "Next.js", "Django", "Terraform", "GraphQL", "MongoDB", "Tailwind")


def skill_gaps(descriptions: list[str], have: str) -> dict:
    """Что чаще всего просят в подходящих вакансиях и чего нет у кандидата. Без ИИ и без токенов."""
    mine = {k for k, rx in _TECH_RX.items() if rx.search(have)}
    counts = {k: sum(1 for d in descriptions if rx.search(d)) for k, rx in _TECH_RX.items()}
    total = len(descriptions)
    rows = [{"skill": k, "jobs": n, "pct": round(100 * n / total), "have": k in mine}
            for k, n in sorted(counts.items(), key=lambda x: -x[1]) if n]
    return {"total": total, "gaps": [r for r in rows if not r["have"]][:10], "have": [r for r in rows if r["have"]][:8]}


def gaps_report() -> dict:
    with db.db() as con:
        rows = con.execute("SELECT description FROM jobs WHERE status IN ('queued','link_only','review','captcha','submitted') "
                           "AND length(description) > 300").fetchall()
    profile = load_profile()
    _, facts = _sources({}, profile)
    try:
        source = cv_text({})
    except Exception:
        source = ""
    return skill_gaps([clean(r["description"]) for r in rows], " ".join(profile.get("stack") or []) + "\n" + facts + "\n" + source)


def seen_before(job: dict) -> int:
    """Сколько раз та же вакансия появлялась раньше под другим адресом: признак вечного объявления."""
    with db.db() as con:
        r = con.execute("SELECT COUNT(*) FROM jobs WHERE lower(company)=lower(?) AND lower(title)=lower(?) AND id!=? "
                        "AND julianday(?) - julianday(found_at) > 30",
                        (job.get("company"), job.get("title"), job.get("id"), job.get("found_at"))).fetchone()
    return r[0]
