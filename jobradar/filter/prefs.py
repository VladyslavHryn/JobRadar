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
# Направления: (как объяснить ИИ, какие названия подходят, какие похожие названия не брать).
# Первые девять уже, чем общие роли, последние пять широкие и «не IT»: общие правила отсеяли бы их сами.
FIELDS = {
    "ai_auto": ("AI automation: n8n, Zapier or Make workflows, AI agents and chatbots, business process automation, RPA",
                r"\bn8n\b|\bzapier\b|\bmake\.com\b|\bagentic\b|\bllm\b|\brpa\b|\bprompt (?:engineer|specialist)|\bchat ?bots?\b|"
                r"\bai[- ](?:\w+[- ])?(?:automations?|integrat\w+|workflows?|agents?|operations|ops|implementation|enablement|builder|generalist|specialist)\b|"
                r"\bautomations?\b.{0,14}\bai\b|\b(?:business|process|marketing|workflow) automations?\b|автоматизац|(?:ai|іі|ии)[- ]?(?:агент|спец[іи]ал[іи]ст|[іи]нтегратор)",
                r"\bqa\b|\btest|\bquality\b|industrial|\bplc\b|scada|robotics|manufactur|electric|hvac|warehouse|evaluat|trainer|training|tutor|coach|annotat|"
                r"\bsales\b|account (?:exec|manag)|radiolog|professor|\bpresales\b"),
    "web": ("building and maintaining websites: WordPress, WooCommerce, Shopify, Webflow, other CMS, HTML markup, webmaster work",
            r"\bword ?press\b|\bwoo ?commerce\b|\belementor\b|\bshopify\b|\bwebflow\b|\bwix\b|\bsquarespace\b|\bweb-?master|\bcms\b|"
            r"\bweb ?sites?\b.{0,24}\b(?:specialist|manager|editor|developer|builder|administrator|assistant|coordinator|support|maintenance)\b|"
            r"\bweb (?:content|administrator|producer|specialist|assistant)\b|\bhtml\b.{0,12}\b(?:developer|coder)\b|\bmarkup developer|веб-?ма[йи]?стер|верстальни?щ?ик",
            r"trainer|training|evaluat|\bsales\b|account (?:exec|manag)|medicare|medicaid"),
    "nocode": ("no-code and low-code: Power Platform, Bubble, Airtable, Retool, FlutterFlow, CRM setup and integrations",
               r"\b(?:no|low)[- ]?code\b|\bbubble(?:\.io| developer)|\bairtable\b|\bretool\b|\bflutterflow\b|\bsoftr\b|\bpower (?:platform|apps?|automate)\b|"
               r"\bbitrix ?24\b|\bzoho\b|\bhubspot\b|\bmendix\b|\boutsystems\b|\bcrm\b.{0,3}(?:admin\w*|implement\w*|developer|integrat\w*|technical)|впровадження crm|внедрени\w crm",
               r"\bsales\b|account (?:exec|manag)|coach|trainer|\bpresales\b"),
    "gamedev": ("game development: Unity, Unreal, Roblox, gameplay programming, game and level design",
                r"\bunity ?3d\b|\bunity\b.{0,20}\b(?:developer|engineer|programmer|intern|trainee|c#)|\b(?:developer|engineer|programmer)\b.{0,6}\bunity\b|\bunreal\b|"
                r"\bgame ?dev\w*|\bgame ?play\b|\bgames? (?:developer|programmer|engineer|designer|tester|operations|producer)\b|(?<!wafer-)\blevel design|\broblox\b|\bgodot\b|геймдиз|розробник ігор",
                r"artist|animat|buyer|marketing|\bsales\b|acquisition|finance|controller|coach|trainer|training|unity (?:catalog|health|point)"),
    "saas_support": ("technical and product support of software (SaaS): support engineer, application support, onboarding and implementation specialist",
                     r"\b(?:technical|tech|product|application|software|saas|platform|api|web|integration) support\b|\bsupport engineer|\bhelp ?desk\b|"
                     r"\bcustomer (?:success|experience) (?:specialist|associate|engineer|coordinator|assistant|intern|advocate|representative)\b|"
                     r"\b(?:onboarding|implementation) (?:specialist|associate|coordinator|engineer|analyst)\b|техн[іи]ч\w+ п[іо]д?д[те]рж?\w*|technical customer support",
                     r"medical|clinic|patient|pharm|nurs|school|travel|reservation|hotel|vacation|insurance|payroll|vehicle|material|inbound|\bvoice\b|on-?site|\bsales\b"),
    "content": ("content management, SEO content, copywriting and editing of web pages (not video, not on camera)",
                r"\bcontent (?:manager|writer|editor|specialist|marketer|marketing (?:specialist|assistant|intern|associate|coordinator)|coordinator|assistant|associate|"
                r"intern|executive|operations|uploader|administrator)\b|\bcopy ?-?writer|\bcopy ?editor|\beditorial (?:assistant|intern)|"
                r"\b(?:seo|web|blog|article|news|technical|ai|casino|gambling|igaming|gaming|finance|crypto) (?:content )?(?:writer|editor|author)\b|"
                r"контент[- ]?(?:менеджер|райтер|редактор|маркетолог)|коп[іи]райтер|рерайтер|\bредактор",
                r"moderat|video|v[іи]део|монтаж|creator|\bugc\b|annotat|trainer|training|evaluat|medical|legal|linguist|translat|engineer|developer|grant|proposal|scien|virtual assistant"),
    "linkbuilding": ("link building and SEO outreach: finding sites, writing to webmasters, guest posts, digital PR for SEO",
                     r"\blink[- ]?build|\blink (?:acquisition|outreach)\b|\bseo outreach\b|\boutreach (?:specialist|manager|assistant|coordinator|intern|спец)|\boff-?page\b|"
                     r"\bbacklinks?\b|\bdigital pr\b|л[іи]нкб[іи]лд|аутрич",
                     r"\bsales\b|recruit|talent|clinical|patient|health|campus|student|enrol|influencer|cacp|virtual assistant|community outreach|crowd|крауд|reddit|utility|\bwic\b|insights|client support"),
    "ppc": ("junior PPC and marketing roles: assistant, coordinator, trainee, SMM, email and affiliate marketing (level_ok = no when the posting asks for own "
            "experience of running paid ads, ad budgets or cases)",
            r"\bppc\b|\bsem (?:specialist|manager|assistant)|\bgoogle ads\b|\b(?:meta|facebook|fb|tiktok) ads\b|\bpaid (?:search|social|media|ads|advertising|acquisition|traffic)\b|"
            r"\bmedia[- ]?buy|\bperformance market|\buser acquisition\b|\btraffic manager|\bsmm\b|\bsocial media (?:manager|specialist|assistant|intern|coordinator)\b|"
            r"\bmarketing (?:assistant|intern|trainee|coordinator|specialist|associate)\b|\bmarketing manager\b|\b(?:email|retention) (?:marketing|manager|specialist)\b|"
            r"\baffiliate (?:manager|specialist|assistant|coordinator)\b|таргетолог|контекстн|мед[іи]а-?ба|маркетолог|асистент\w*.{0,15}маркет|\bmarketer\b",
            r"product marketing|field marketing|partner marketing|\bevents?\b|trade marketing|medical|\bsales\b|virtual assistant|\bqa\b|engineer|developer|trainer|playable|recruit|рекрут|mentor|founder|коуч|coach|"
            r"^(?!.*\b(?:junior|trainee|intern|assist\w*|coordinator|helper)\b).*(?:media[- ]?buy|мед[іи]а-?ба)"),
    "va": ("virtual assistant work: executive, administrative or operations assistant working online, back office, data entry",
           r"\bvirtual assistant|\b(?:remote|personal|executive|administrative|admin|operations|back[- ]?office|e-?commerce|founder'?s?|ceo|business) assistant\b|"
           r"\bassistant to (?:the )?(?:ceo|founder)|\bdata entry\b|\bback[- ]?office (?:specialist|agent|associate|coordinator|operator)\b|"
           r"(?:в[іи]ртуальн|персональн|особист|личн|б[іи]знес|операц)\w*[- ]?ас+истент|ас+истент\w* (?:кер[іи]вника|руководителя|ceo|засновника)|пом[іо]щ?ч?ник (?:кер[іи]вника|руководителя)",
           r"medical|clinic|dental|veterin|\bvet\b|health|hospital|nurs|patient|physician|therap|pharm|phlebot|teach|school|legal|\blaw\b|laborator|construction|real estate|"
           r"maintenance|appointment|\bstore\b|retail|warehouse|\bcaregiver"),
    "ai_qa": ("quality checks of AI products and data as a permanent job: AI QA, chatbot quality, data quality and data operations (never paid per task or per hour)",
              r"\b(?:ai|llm|model|chat ?bot|prompt)\b.{0,14}\b(?:qa|quality|testing|tester|reviewer)\b|\bquality\b.{0,14}\bai\b|"
              r"\bdata (?:quality|collection|curation|operations|verification) (?:specialist|associate|analyst|coordinator|assistant|operator)\b|\btrust (?:and|&) safety\b|розм[іе]т|разметк",
              r"freelanc|trainer|tutor|\brater|evaluat|annotator|contributor|project[- ]based|\bhourly\b|\bgig\b|speaker|speaking|\blanguages?\b|linguist|native|fluent|dialect|"
              r"engineer|scientist|clinical|medical"),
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
_GIG = re.compile(r"\bai train(?:ing|er)\b|\bphysician\b|\bsurgeon\b", re.I)  # «Data Entry Clerk - AI Training»: сдельная оценка ИИ, а не работа
_FIELD_RX = {k: (re.compile(v[1], re.I), re.compile(v[2], re.I) if len(v) > 2 else None) for k, v in FIELDS.items()}
IT_ROLES = ("dev", "qa", "support", "data", "seo")
_LABELS = {"it": "Всё IT (все пять ролей сразу)", "dev": "Разработка", "qa": "Тестирование", "support": "Поддержка и админ", "data": "Данные", "seo": "SEO",
           "ai_auto": "ИИ-автоматизация (n8n, агенты)", "web": "WordPress и сайты", "nocode": "No-code и CRM", "gamedev": "Unity и геймдев",
           "saas_support": "Техподдержка SaaS", "content": "Контент и SEO-контент", "linkbuilding": "Линкбилдинг и аутрич",
           "ppc": "PPC и маркетинг-ассистент", "va": "Виртуальный ассистент", "ai_qa": "Контроль качества ИИ и данных (постоянная работа)",
           "electronics": "Электроника и радио", "economics": "Экономика, финансы, бухгалтерия", "marketing": "Маркетинг и контент (широко)",
           "design": "Дизайн", "operations": "Операции, проекты, HR, логистика"}
_IT_KEYS = ("it", *IT_ROLES, "ai_auto", "web", "nocode", "gamedev", "saas_support")


def directions() -> list[dict]:
    """Все направления для «Фильтров». Ничего не выбрано = всё IT. Ключ it включает пять ролей IT разом:
    с ним новое направление добавляется к IT, а не заменяет его."""
    return [{"key": k, "group": "it" if k in _IT_KEYS else "other", "label": v} for k, v in _LABELS.items()]


def _words(text: str) -> str:
    """«radio engineer, економіст» -> регулярка по любому из названий."""
    items = [re.escape(x.strip().lower()) for x in str(text or "").split(",") if len(x.strip()) >= 2]
    return "|".join(items)


def _build(chosen: dict) -> tuple[dict, str]:
    p = {**DEFAULT, **(chosen or {})}
    if "it" in p["roles"]:  # «всё IT» и выбранные сверху направления
        p["roles"] = [*IT_ROLES, *(r for r in p["roles"] if r != "it" and r not in IT_ROLES)]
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
    before = getattr(_LOCAL, "trial", None)
    _LOCAL.trial = _build(chosen)
    try:
        yield
    finally:
        _LOCAL.trial = before  # вложенная проба возвращает внешнюю, а не живые настройки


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
    return next((k for k in p["roles"] if k in FIELDS and matches(k, title)), None)


def matches(key: str, title: str) -> bool:
    """Заголовок относится к направлению и не похож на него случайно («content moderator» это не контент)."""
    yes, no = _FIELD_RX[key]
    title = title or ""
    return bool(yes.search(title)) and not (no and (no.search(title) or _GIG.search(title)))


# «Content Manager», «SMM Manager»: рядовая должность, хотя слово manager общие правила считают руководящим
_PLAIN_MANAGER = re.compile(r"\b(content|smm|social media|affiliate|ppc|sem|traffic|seo|outreach|link ?-?building|e?-?mail marketing|retention|web ?site|"
                            r"web content|community|support)([ -]+(?:marketing )?)manager\b", re.I)


def level_title(title: str) -> str:
    """Название для проверки уровня. В выбранном направлении «Content Manager» читается как «Content specialist»; без выбора ничего не меняется."""
    title = title or ""
    return _PLAIN_MANAGER.sub(r"\1\2specialist", title) if extra_role(title) in FIELDS else title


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
    elif p["level"] == "mine":
        out.append("A requirement of up to one year of experience is level_ok = yes only in software or web development and in SEO, content or link building (AI and workflow automation with scripts, n8n or LLM agents counts as development). "
                   "In any other field (support, QA, data, DevOps, administration, analysis and so on) level_ok = no when the posting requires previous experience "
                   "in that field, even one year or without a number; experience listed only as a plus is fine.")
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
        if r.get("words") and r.get("act") != "block":  # запреты уже проверил код, а регулярки ИИ читает неверно
            out.append(f"{ {'require': 'Apply only when', 'always': 'Always fine when'}.get(r.get('act'), 'Note:')} "
                       f"{r.get('field')} mentions: {str(r['words'])[:200]}")
    if p["wishes"]:
        out.append(f"The candidate's wishes in their own words, follow them when deciding: {str(p['wishes'])[:1500]}")
    return ("\nThe candidate's own choices, they override the rules above:\n" + "\n".join(out)) if out else ""
