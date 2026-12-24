"""Жёсткие отсечки (п. 3 ТЗ). check(job) -> (ok, причина)."""
from __future__ import annotations

import re

from jobradar.filter import places, prefs

from jobradar.util import age_days

# lead/staff не признак сеньора в «Lead Generation», «Staff Augmentation», «Lead time»
SENIOR = re.compile(r"\b(senior|sr\.?|lead(?!\s+(?:gen|generation|time)\b)|staff(?!\s+augmentation\b)|principal|head|"
                    r"director|vp|vice president|chief|architect|manager|mid[- ]?level|middle|expert)\b", re.I)
HIGH_TITLE = re.compile(r"\b(director|vp|vice president|chief|architect|principal)\b", re.I)
SENIOR2 = re.compile(r"\b(senior|sr\.?|lead(?!\s+(?:gen|generation|time)\b)|staff(?!\s+augmentation\b)|principal|head of)\b", re.I)
JUNIOR_MANAGER_OK = re.compile(r"\b(?:junior|trainee|intern)\b.*\bmanager\b|\bmanager\b.*\b(?:junior|trainee|intern)\b", re.I)
_JUNIOR_BASE = re.compile(r"\b(junior|jr\.?|intern|interns|internship|trainee|graduate|grad|entry[- ]level|"
                          r"werkstudent|working student|apprentice|apprenticeship|praktikant|praktikum|"
                          r"stagiaire|stażysta|staż|beginner|early career|new grad|"
                          r"tier ?1|level ?1|l1|1st line|first line)\b", re.I)
_JUNIOR_COND = re.compile(r"\b(associate|student|stage)\b", re.I)
_JUNIOR_CTX = re.compile(r"\b(software|developer|engineer|analyst|qa|support)\b", re.I)
_JUNIOR_BAD = re.compile(r"\b(director|manager|principal|vp|vice president)\b", re.I)


class _Junior:
    """JUNIOR.search(title): associate/student/stage считаются джуном только рядом с IT-словом и без director/manager."""

    @staticmethod
    def search(title: str):
        title = title or ""
        m = _JUNIOR_BASE.search(title)
        if m:
            return m
        m = _JUNIOR_COND.search(title)
        if m and _JUNIOR_CTX.search(title) and not _JUNIOR_BAD.search(title):
            return m
        return None


JUNIOR = _Junior()

ROLE_TYPES = [  # порядок важен: первый совпавший
    ("qa", re.compile(r"\b(qa|quality assurance|tester|testing|test engineer|test automation|sdet)\b", re.I)),
    ("support", re.compile(r"\b(support|helpdesk|help desk|service desk|technical account|implementation|"
                           r"onboarding specialist|customer success engineer|solutions? engineer|game operations)\b", re.I)),
    ("ops", re.compile(r"\b(devops|sre|site reliability|sysadmin|system administrator|systems? engineer|cloud|"
                       r"infrastructure|network engineer|it specialist|it support|platform engineer)\b", re.I)),
    ("seo", re.compile(r"\b(seo|link ?builder|linkbuilding|content operations|web content|affiliate)\b", re.I)),
    ("data", re.compile(r"\b(data analyst|data engineer|bi analyst|business analyst|analytics|data scientist|"
                        r"machine learning|ml engineer|ai engineer)\b", re.I)),
    ("dev", re.compile(r"\b(developer|engineer|engineering|software|programmer|frontend|front[- ]end|backend|"
                       r"back[- ]end|full[- ]?stack|web dev|python|javascript|typescript|react|node|java|golang|"
                       r"php|laravel|\.net|c#|ios|android|mobile|flutter|ai|automation|gtm engineer|coding)\b", re.I)),
]
NON_IT = re.compile(r"\b(sales|account executive|recruiter|recruiting|talent|hr\b|people partner|legal|lawyer|"
                    r"paralegal|accountant|accounting|finance|nurse|medical|teacher|tutor|driver|warehouse|"
                    r"designer|marketing manager|copywriter|bookkeep|insurance|underwriter|claims|"
                    r"mechanical|electrical engineer|civil engineer|chemical|construction|sales engineer)\b", re.I)

ALLOW_LOC = re.compile(r"\b(ukraine|україна|kyiv|kiev|lviv|kharkiv|odesa|dnipro|emea|europe|european|eu|eea|cet|"
                       r"cee|eastern europe|worldwide|anywhere|global|globally|international|eet|eest|msk|"
                       r"gmt\s*\+?\s*[0-4]|utc\s*\+?\s*[0-4])\b", re.I)
STRONG_ALLOW = re.compile(r"\b(ukraine|україна|kyiv|kiev|lviv|kharkiv|odesa|dnipro|worldwide|anywhere)\b", re.I)
DENY_LOC = re.compile(r"\b(us only|usa only|u\.s\. only|united states only|uk only|canada only|us[- ]based|"
                      r"must (?:be )?(?:reside|located|live|based) in (?:the )?(?:us|u\.s\.|united states|usa|uk|"
                      r"canada|india|australia|germany|poland|spain|france|netherlands|brazil|mexico|philippines|latam)|"
                      r"(?:authori[sz]ed|eligible|right) to work in (?:the )?(?:us|u\.s\.|united states|usa|uk|"
                      r"united kingdom|canada|eu|european union|germany|australia|india)|"
                      r"no visa sponsorship.{0,40}(?:us|united states))\b", re.I)
CLEARANCE = re.compile(r"\b(us citizens?|security clearance|green card)\b", re.I)
US_LOC = re.compile(r"\b(united states|usa|u\.s\.a?|us|new york|san francisco|seattle|austin|boston|chicago|"
                    r"los angeles|denver|atlanta|miami|dallas|houston|washington)\b", re.I)
DENY_CTX = re.compile(r"\b(location|candidates?|must|eligible|based in|applicants?|reside|resident|authori[sz]ed)\b", re.I)
DENY_VETO = re.compile(r"\b(ukraine|worldwide|europe|or|and)\b", re.I)


# 2026-12-21: вакансии «только для резидентов / в офисе», которые выглядят как remote (площадки UK/US, допуски, дежурства на месте)
RESIDENT_ONLY = [
    (re.compile(r"studysmarter|talents by vaia|\bvaia\b", re.I), "площадка только для резидентов UK (StudySmarter)"),
    (re.compile(r"myownjobsite|my own jobsite", re.I), "площадка не работает в Украине (MyOwnJobsite)"),
    (re.compile(r"\b(?:uk|british|u\.s\.?|us|american) citizen(?:ship)?s?\b|\b(?:sc|dv|ctc|bpss|public trust|top secret|ts/sci) (?:security )?clearance\b|"
                r"\bsecurity clearance\b|\bsecurity[- ]cleared\b", re.I), "нужен допуск или гражданство UK/US"),
    (re.compile(r"\b24\s?[x×]\s?[57]\b[^.\n]{0,90}\bon-?\s?site\b|\bon-?\s?site\b[^.\n]{0,90}\b24\s?[x×]\s?[57]\b", re.I), "поддержка 24x5/24x7 на месте в офисе"),
    (re.compile(r"\b(?:must|need to|required to) (?:be|work) (?:on-?\s?site|in[- ]office|in the office)\b|\bon-?\s?site (?:position|role) only\b", re.I), "работа только в офисе"),
]
RESIDENT_HOSTS = re.compile(r"(?:^|\.)(?:studysmarter\.[a-z.]+|dice\.com|myownjobsite\.com|talents\.studysmarter\.[a-z.]+)$", re.I)


# Платные «обучим и трудоустроим» под видом вакансий (разбор 2026-12-21)
PAID_PLACEMENT = re.compile(r"synergistic\s?it", re.I)


def resident_only(j: dict) -> str | None:
    """Причина отсева или None. Смотрим весь текст описания и хост ссылки (если она не редирект Google)."""
    from urllib.parse import urlparse
    for u in (j.get("apply_url"), j.get("url")):
        try:
            host = (urlparse(u or "").hostname or "")
        except ValueError:
            host = ""
        if host and RESIDENT_HOSTS.search(host):
            return f"площадка только для резидентов ({host})"
    text = f"{j.get('title', '')}\n{(j.get('description') or '')[:9000]}"
    neg = re.compile(r"\b(?:no|not|without|never|isn't|aren't|n't|doesn't|don't)\b", re.I)
    for rx, why in RESIDENT_ONLY:
        for m in rx.finditer(text):
            around = text[max(0, m.start() - 40):m.end() + 40]
            if neg.search(around):
                continue  # «security clearance is not needed» не требование
            return why
    return None


def desc_deny(desc: str):
    """Отказ по локации в описании: только в первых ~600 символах, рядом с location/must/eligible…, без «or Ukraine»."""
    txt = (desc or "")[:600]
    for m in DENY_LOC.finditer(txt):
        if re.search(r"\b(?:no|not|non|isn't|aren't)\W*$", txt[max(0, m.start() - 12):m.start()], re.I):
            continue
        if not DENY_CTX.search(txt[max(0, m.start() - 60):m.end() + 60]):
            continue
        if DENY_VETO.search(txt[max(0, m.start() - 30):m.start()] + " " + txt[m.end():m.end() + 30]):
            continue
        return m
    return None


COUNTRIES_NOT_UA = re.compile(r"\b(united states|usa|u\.s\.|us|canada|united kingdom|uk|england|london|india|"
                              r"australia|new zealand|singapore|japan|brazil|mexico|argentina|colombia|chile|"
                              r"philippines|germany|berlin|munich|france|paris|spain|madrid|barcelona|italy|"
                              r"netherlands|amsterdam|ireland|dublin|sweden|stockholm|norway|denmark|finland|"
                              r"switzerland|zurich|austria|vienna|belgium|portugal|lisbon|poland|warsaw|krakow|"
                              r"czech|prague|romania|bucharest|hungary|budapest|israel|tel aviv|turkey|istanbul|"
                              r"uae|dubai|south africa|nigeria|kenya|egypt|pakistan|bangladesh|vietnam|indonesia|"
                              r"malaysia|thailand|china|korea|hong kong|taiwan|new york|san francisco|seattle|"
                              r"austin|boston|chicago|toronto|vancouver|latam|apac|americas|north america|amer|asia|asia only|"
                              r"vilnius|kaunas|riga|tallinn|sofia|belgrade|zagreb|ljubljana|bratislava|athens|cyprus|limassol|malta|"
                              r"estonia|latvia|lithuania|bulgaria|serbia|croatia|slovenia|slovakia|greece|georgia|tbilisi|armenia|yerevan|"
                              r"kazakhstan|almaty|moldova|chisinau|tokyo|osaka|seoul|beijing|shanghai|shenzhen|bangalore|bengaluru|mumbai|"
                              r"delhi|hyderabad|pune|chennai|manila|jakarta|sydney|melbourne|sao paulo|são paulo|buenos aires|"
                              r"bogota|bogotá|lima|santiago|montreal|ottawa|calgary|los angeles|denver|atlanta|miami|dallas|houston|"
                              r"washington|philadelphia|portland|san diego|san jose|palo alto|mountain view|espoo|helsinki|oslo|"
                              r"copenhagen|gothenburg|hamburg|frankfurt|cologne|stuttgart|lyon|milan|rome|porto|valencia|"
                              r"rotterdam|utrecht|eindhoven|brussels|antwerp|geneva|basel|lausanne|edinburgh|glasgow|manchester|"
                              r"birmingham|bristol|cambridge|oxford|cork|galway|wroclaw|gdansk|poznan|lodz|brno|cluj|iasi|"
                              r"timisoara|novi sad|gb|nl|fr|pt|pl|se|ie|ch|dk|fi|cz|ro|"
                              r"[a-z]+, (?:ca|ny|tx|wa|ma|il|co|ga|fl|nc|va|pa|nj|oh|or|az|mn|mi|ut))\b", re.I)
FULLY_REMOTE = re.compile(r"\b(fully[- ]remote|100% remote|remote[- ]first|work from anywhere|remote position|"
                          r"this is a remote)\b", re.I)
REMOTE = re.compile(r"\b(remote|remotely|work from home|wfh|distributed|telecommut|anywhere|віддалено|удал[её]нно)\b", re.I)

EN_HIGH = re.compile(r"\b(?:c1|c2)\b|native[- ](?:level )?english|english.{0,25}\bnative\b|native speaker|"
                     r"mother tongue|bilingual|near[- ]native", re.I)
OTHER_LANGS = ("german|deutsch|french|français|spanish|español|italian|dutch|(?-i:Polish)|czech|portuguese|swedish|"
               "norwegian|danish|finnish|japanese|hebrew|arabic|turkish|romanian|hungarian|greek|slovak|"
               "korean|mandarin|chinese|bulgarian|croatian|serbian|lithuanian|latvian|estonian")
LANG_REQ = re.compile(
    rf"(?:fluent|fluency|native|proficient|proficiency|excellent|strong|good|business[- ]level|professional|"
    rf"working knowledge of|written and spoken|verbal and written|speak|speaking|speaker|knowledge of)\s+"
    rf"(?:in\s+|command of\s+)?(?:both\s+)?(?:english\s+and\s+)?(?:{OTHER_LANGS})\b|"
    rf"\b(?:{OTHER_LANGS})\s*(?:\(|-|–|:)?\s*(?:language\s+)?(?:skills?\s+)?(?:is\s+)?(?:required|a must|mandatory|"
    rf"essential|fluency|fluent|native|c1|c2|b2|level)\b|\b(?:{OTHER_LANGS})[- ]speaking\b|deutschkenntnisse|"
    rf"sehr gute deutsch|fließend", re.I)
SOFT_CTX = re.compile(r"\b(plus|nice to have|preferred|not required|not needed|is a bonus|a bonus|advantage|desirable|"
                      r"optional)\b|желательно|будет плюсом", re.I)


def _soft_near(text: str, m: re.Match, w: int = 40) -> bool:
    return bool(SOFT_CTX.search(text[max(0, m.start() - w):m.end() + w]))


def clean_text(text: str) -> str:
    """Убирает CSS, <style>/<script> и class-имена, чтобы 'job-type bilingual' не считалось требованием."""
    t = text or ""
    t = re.sub(r"<style\b.*?</style>|<script\b.*?</script>", " ", t, flags=re.I | re.S)
    t = re.sub(r"\bclass\s*=\s*(?:\"[^\"]*\"|'[^']*'|\S+)", " ", t, flags=re.I)
    t = re.sub(r"[.#][\w-]+(?:\s*[,>+~ ]\s*[.#]?[\w-]+)*\s*\{[^{}]*\}", " ", t)
    return t


def en_high(full: str):
    for m in EN_HIGH.finditer(full):
        g = m.group(0).lower()
        if g in ("c1", "c2"):
            pre = full[max(0, m.start() - 14):m.start()]
            post = full[m.end():m.end() + 14]
            if re.search(r"b2\+?\s*(?:[-–/]|or|to|and)\s*$", pre, re.I) or re.match(r"\s*(?:[-–/]|or|to|and)\s*b2\b", post, re.I):
                continue
        if g == "bilingual" and re.search(r"ukrainian|україн", full[m.end():m.end() + 40], re.I):
            continue  # «Bilingual: Ukrainian (native) and English (B2+)»
        if _soft_near(full, m):
            continue
        return m
    return None


def lang_req(full: str):
    for m in LANG_REQ.finditer(full):
        if _soft_near(full, m):
            continue
        return m
    return None


_NUMW = "one|two|three|four|five|six|seven|eight|nine|ten"
_NUMMAP = {w: i + 1 for i, w in enumerate(_NUMW.split("|"))}
YEARS = re.compile(rf"(?<![\w.])(?<!\d,)(?P<n>\d{{1,2}}(?:[.,]\d)?|{_NUMW})\s*\+?\s*(?:(?:-|–|to)\s*(?:\d{{1,2}}|{_NUMW})\s*\+?\s*)?"
                   rf"(?P<unit>years?|yrs?|роки|років|рік|рок|року|года|годa|год|лет|months?|місяц\w*|месяц\w*)\b"
                   r"(?=(?P<ctx>.{0,80}))", re.I | re.S)
GERMAN_TEXT = re.compile(r"\b(und|wir|für|mit|deine|dich|bei uns|aufgaben|anforderungen|kenntnisse)\b", re.I)
POLISH_TEXT = re.compile(r"\b(oraz|jest|się|wymagania|obowiązki|znajomość|doświadczenie)\b", re.I)


def role_type(title: str) -> str | None:
    extra = prefs.extra_role(title)
    if extra:
        return extra
    if NOT_IT_ENGINEER.search(title):
        return None
    if NON_IT.search(title) and not re.search(r"engineer|developer|software|support|qa|seo", title, re.I):
        return None
    for name, rx in ROLE_TYPES:
        if rx.search(title):
            return name
    return None


EXPERIENCED_DESC = re.compile(r"\b(extensive|proven|significant|substantial|solid|strong|deep|considerable|hands-on|demonstrated|"
                              r"professional|commercial|production|industry) (?:\w+ ){0,3}(?:experience|track record|expertise|background)|"
                              r"\bexperienced (?:in|with|engineer|developer)|\byears of experience\b|\bseasoned\b|"
                              r"\b(?:senior|mid|middle|lead)[- ]level\b|\bmentor(?:ing)? (?:junior|other)|\bexpert(?:ise)? in\b", re.I)


HARD_LEVEL = re.compile(r"\b(?:mid|middle|senior|lead|staff)[- ]level\b|\bseasoned\b|\bmentor(?:ing)? (?:junior|other|less)|"
                        r"\b(?:several|multiple|many|\d\+) years\b|\byears of (?:\w+ ){0,3}experience\b", re.I)


_OUR_YEARS = re.compile(r"\b(?:we have|we've|we bring|(?:company|team|agency|studio) (?:has|with))\b[^.;\n]{0,40}$", re.I)
_YEARS_BEFORE = re.compile(rf"(?:(\d{{1,2}})(?:[.,]\d)?|\b({_NUMW}))\s*\+?\s*$", re.I)


def hard_level(desc: str, rt: str | None = None) -> str | None:
    """Фраза «ищут опытного» или None. Срок цифрой судит min_years: «2+ years» при пороге три года и
    «we have 15 years of experience» здесь уже не повод для отказа."""
    text = desc[:8000]
    for m in HARD_LEVEL.finditer(text):
        at = m.group(0).lower().find("years")
        num = _YEARS_BEFORE.search(text[max(0, m.start() + at - 12):m.start() + at]) if at >= 0 else None
        if num:
            n = int(num.group(1)) if num.group(1) else _NUMMAP[num.group(2).lower()]
            pre, post = text[max(0, m.start() - 60):m.start() + at], text[m.start() + at + 5:m.end() + 80]
            if n < _years_limit(rt) or _OUR_YEARS.search(pre) or _OR_PROOF.search(post) or _PLUS_POST.search(post) \
                    or _TOO_MUCH.search(post) or _NEG_PRE.search(_YEARS_BEFORE.sub("", pre)):
                continue
        return m.group(0)
    return None


def _level_title(title: str) -> str:
    """Название для проверок уровня: в выбранном направлении «Content Manager» рядовая должность (prefs.level_title)."""
    return getattr(prefs, "level_title", lambda t: t)(title)


def title_candidate(title: str) -> bool:
    """Дешёвый префильтр до загрузки описания."""
    if not title:
        return False
    if any(hit for r, hit in prefs.own_rules({"title": title}, "always") if r.get("field") == "title"):
        return True
    level = _level_title(title)  # «Content Manager» в выбранном направлении: рядовая должность
    if prefs.on("senior") and ((SENIOR.search(level) and not JUNIOR_MANAGER_OK.search(level) and not JUNIOR.search(level))
                               or SENIOR2.search(level)):
        return False
    if prefs.on("manager") and (re.search(r"\bhead\b", level, re.I) or HIGH_TITLE.search(level)):
        return False
    if prefs.on("level_title") and NOT_ENTRY_TITLE.search(level) and not JUNIOR.search(level):
        return False
    return bool(role_type(title)) or not prefs.on("non_it")


ENTRY_DESC = re.compile(r"\b(entry[- ]level|new grads?|recent grad(?:uate)?s?|graduates? (?:are )?welcome|"
                        r"no (?:prior |previous |commercial )?experience (?:is )?(?:required|needed|necessary)|"
                        r"0\s*[-–]\s*[12]\s*years?|(?:up to|less than|under) [12] years? (?:of )?(?:\w+ )?(?:experience|exp)|first (?:full[- ]time )?job|"
                        r"early[- ]career|career starters?|this is an? (?:junior|entry)|junior[- ](?:level|role|position)|"
                        r"we(?:'ll| will) train you|full training (?:is )?provided)\b", re.I)
NOT_ENTRY_TITLE = re.compile(r"\b(?:(?:level|tier|engineer|developer|specialist|analyst)\s*[2-4]|(?:ii|iii|iv)(?=\s*(?:[-–,(|/]|$)))\b|"
                             r"\b(intermediate|mid|middle|experienced|level ?[2-5]|l[2-5]|"
                             r"tier ?[23]|2nd line|3rd line|second line|third line|consultant|manager|owner|"
                             r"architect|expert|advisor|evangelist|security|penetration|forward deployed|fde|"
                             r"applied ai|research scientist|founding)\b", re.I)
NOT_IT_ENGINEER = re.compile(r"\b(sales engineer|pre-?sales|patent|actuarial|mechanical|hardware|electrical|"
                             r"civil|chemical|manufacturing|field engineer)\b", re.I)
EU_COUNTRIES = re.compile(r"\b(espoo|helsinki|oslo|copenhagen|gothenburg|hamburg|frankfurt|cologne|stuttgart|lyon|milan|"
                          r"rome|porto|valencia|rotterdam|utrecht|eindhoven|brussels|antwerp|geneva|basel|lausanne|edinburgh|"
                          r"glasgow|manchester|birmingham|bristol|cambridge|oxford|cork|galway|wroclaw|gdansk|poznan|lodz|"
                          r"brno|cluj|iasi|timisoara|novi sad|gb|nl|fr|pt|pl|se|ie|ch|dk|fi|cz|ro|"
                          r"germany|berlin|munich|france|paris|spain|madrid|barcelona|italy|netherlands|amsterdam|"
                          r"ireland|dublin|sweden|stockholm|norway|denmark|finland|switzerland|zurich|austria|vienna|"
                          r"belgium|portugal|lisbon|poland|warsaw|krakow|czech|prague|romania|bucharest|hungary|budapest|"
                          r"estonia|tallinn|latvia|riga|lithuania|vilnius|bulgaria|sofia|serbia|belgrade|croatia|zagreb|"
                          r"slovenia|slovakia|greece|athens|cyprus|limassol|malta|moldova|georgia|tbilisi|armenia|"
                          r"united kingdom|uk|england|london|scotland|turkey|istanbul)\b", re.I)


_NEG_PRE = re.compile(r"(?:less than|fewer than|no(?:t)? more than|up to|max(?:imum)?(?: of)?|at most|under|не более|не больше|"
                      r"менше ніж|не більше|до)\s*$", re.I)
_COMPANY_AGE = re.compile(r"\b(company|founded|history|old|age|warranty|established|since|we have been)\b", re.I)
_SELF_MARK = re.compile(r"\b(we have|we've|we are|we've been|our (?:company|team|agency|firm|studio|business|clients?|"
                        r"\w+)|the company has|company has|for over|for more than)\b", re.I)
_CAND_MARK = re.compile(r"\b(you|your|candidate|ideal|looking for|required|must|requirements?|need)\b", re.I)
_PLUS_POST = re.compile(r"^[^.;\n]{0,30}?\b(plus|nice to have|bonus|advantage)\b", re.I | re.S)
_DEGREE_POST = re.compile(r"^\W*(?:college|university|bachelor\S*|undergraduate|academic)?\s*(?:degree|diploma)\b", re.I)
_OR_PROOF = re.compile(r"^[^.;\n]{0,60}?\bor\b(?: an?)?(?: \w+){0,2} (?:portfolio|pet[- ]projects?|side projects?|personal projects?|graduate(?! degree)|self[- ]taught)\b", re.I)
_TOO_MUCH = re.compile(r"^.{0,60}?\b(?:won't|will not|cannot|can't|not) be considered\b", re.I | re.S)


_OUR_WISHES = re.compile(r"\bour (?:criteria|requirements|expectations|ideal candidate|must[- ]haves?)\b", re.I)


def min_years(desc: str) -> int | None:
    best = None
    desc = desc or ""
    for m in YEARS.finditer(desc):
        ctx = (m.group("ctx") or "").lower()
        pre = desc[max(0, m.start() - 60):m.start()].lower()
        if not re.search(r"experience|exp\b|commercial|professional|досвід|опыт|стаж|working", ctx + " " + pre):
            continue
        if _NEG_PRE.search(pre[-25:]):
            continue  # «less than 2 years», «up to 2 years», «не более 2 лет» — не требование
        if _COMPANY_AGE.search(pre[-25:] + " " + ctx[:20]):
            continue
        sm = list(_SELF_MARK.finditer(_OUR_WISHES.sub("", pre)))  # «Our criteria: 1+ years» это про кандидата
        if sm and not _CAND_MARK.search(_OUR_WISHES.sub("", pre)[sm[-1].end():]):
            continue  # «We have 15 years of experience» — про компанию
        if _PLUS_POST.search(ctx):
            continue  # «3 years is a plus»
        if _DEGREE_POST.match(ctx):
            continue  # «4 year college degree» — срок учёбы
        if _OR_PROOF.search(ctx):
            continue  # «3 years or a strong portfolio» — стаж можно заменить проектами
        if re.search(r"(?:more than|over)\s*$", pre) and _TOO_MUCH.search(ctx):
            continue  # «candidates with more than 3 years won't be considered» — верхняя граница
        raw = m.group("n").lower()
        n = _NUMMAP.get(raw) or float(raw.replace(",", "."))
        if m.group("unit").lower().startswith(("month", "місяц", "месяц")):
            n /= 12
        n = 2 if 1 < n < 2 else int(n)  # «1,5 года» это больше года
        if 0 < n < 30:
            best = n if best is None else max(best, n)  # самое строгое требование
    return best


GENERIC_LOC = re.compile(r"\b(remote|remotely|anywhere|worldwide|global(?:ly)?|international|multiple locations|"
                         r"various|flexible|work from home|wfh|distributed|telecommut\w*|virtual|online|n/?a|locations?|jobs?|fully|full|home ?office|home|nationwide|m|w|f|d|x)\b", re.I)
OFFICE_DESC = re.compile(r"\bhybrid (?:setup|role|position|model|work(?:ing)?|schedule) in\b|"
                         r"\b(?!(?i:remote|home|ukraine|ukrainian|kyiv|europe|european|global)\b)(?-i:[A-Z][a-z]+)-based role\b|\bthis (?:role|position) is (?:a |an )?(?:based )?(?:on-?site|in[- ]office|hybrid)\b|#LI-(?:hybrid|onsite)\b|\bthis is (?:a |an )(?:hybrid|on-?site|in[- ]office) (?:position|role|job)\b|"
                         r"\b\d (?:days?|times) (?:a|per) week (?:in|at) (?:the|our) office\b", re.I)
UA_OTHER_CITY = re.compile(r"\b(lviv|kharkiv|odesa|odessa|dnipro|zaporizhzhia|vinnytsia|ivano-frankivsk|ternopil|uzhhorod|chernivtsi|львів|харків|одеса|дніпро)\b", re.I)


# 2026-12-21, решение пользователя: только удалёнка. Офис и гибрид не берём, даже в Киеве.
HYBRID = re.compile(r"\b(onsite|on-site|on site|hybrid|in[- ]office|гібрид|гибрид)\b|офіс", re.I)
OR_REMOTE = re.compile(r"(?<![:\w])\s*\b(?:fully )?remote\b\s*(?:/|\||,|;|\bor\b)|(?:/|\||,|;|\bor\b)\s*(?:fully )?remote\b", re.I)
UA_PLACE = re.compile(r"\b(ukraine|україна|kyiv|kiev|київ|lviv|kharkiv|odesa|odessa|dnipro|львів|харків|одеса|дніпро)\b", re.I)


_TITLE_REMOTE = re.compile(r"\b(?:fully )?remote\b(?! (?:support|access|sensing|monitoring|control|site|hands))|\bвіддалено\b|\bудал[её]нно\b", re.I)
_FORMAT_REMOTE = re.compile(r"\b(?:opportunity|option|possibility) (?:to work|of working) remotely\b|\b(?:office\w*|hybrid)(?: \w+)? or (?:fully )?remote(?: work)?\b|"
                            r"\bremote or (?:hybrid|office)|\bформат\w*(?: роботи| работы)?\s*[—–:-]\s*(?:віддален|удал[её]н|remote)|"
                            r"\b(?:у|в) віддаленому форматі\b|\bвіддалений або (?:гібридн|офіс)|\bпрацювати віддалено\b", re.I)


_UKRAINIAN_REQ = re.compile(r"\bukrainian\s*(?:language\s*)?(?:\(|-|–|:)?\s*(?:proficien|fluent|native|c1|c2|b2)|\b(?:fluent|native|proficient)(?: in)? ukrainian\b(?! (?:or|/))|"
                            r"\bукраїнськ\w+(?: мов\w+)?\s*(?:\(|-|–|—|:)?\s*(?:вільн|рідн|досконал)", re.I)


def _open_location(title: str, location: str, desc: str) -> str:
    """Локация «Ukraine» или «Europe» без слова remote, а удалёнка названа в заголовке или в условиях: дописываем её сами."""
    if REMOTE.search(location) and not ALLOW_LOC.search(location) and not HYBRID.search(location) and _UKRAINIAN_REQ.search(desc):
        return "Remote, Ukraine"  # «Remote: Bratislava», но требуют свободный украинский: ищут людей из Украины
    if not location.strip() or REMOTE.search(location) or HYBRID.search(location) or not ALLOW_LOC.search(location):
        return location
    if _TITLE_REMOTE.search(title) or (UA_PLACE.search(location) and _FORMAT_REMOTE.search(desc)):
        return f"{location}, remote"
    return location


_BARE_REMOTE = re.compile(r"\s*(?:fully )?(?:remote|remote job|anywhere)(?: \((?:fully )?remote\))?\s*", re.I)
_DESC_PLACE = re.compile(r"(?:^|[\n.;•*|>])\s*(?:job |work |duty )?location\s*\**\s*:\s*\**\s*([^\n<]{2,80})", re.I)


def _place_in_text(location: str, desc: str) -> str | None:
    """В поле места одно «Remote», а в тексте строка «Location: Zürich, CH» или «Remote (US or Canada)»: чужая страна названа."""
    if not _BARE_REMOTE.fullmatch(location):
        return None
    m = _DESC_PLACE.search(desc[:4000])
    place = m.group(1).strip() if m else ""
    if not place or ALLOW_LOC.search(place) or UA_PLACE.search(place) or re.search(r"\bor (?:fully )?remote\b", place, re.I):
        return None
    if COUNTRIES_NOT_UA.search(re.split(r"[.!;]\s", place)[0]) or re.search(r", (?!UA\b)[A-Z]{2}\s*$", place):
        return place
    return None


def location_ok(location: str, desc: str, remote_flag: bool | None, relaxed: bool = False) -> tuple[bool, str]:
    """Правила места с учётом выключенных: «только удалённо» и «только моя страна» отключаются по отдельности."""
    ok, why = _location_rules(location, desc, remote_flag, relaxed)
    if ok:
        return ok, why
    loc = location or ""
    if why.startswith(("офис", "гибрид", "нет признака удал")):
        if prefs.on("remote"):
            return False, why
        if prefs.on("country") and loc.strip() and not ALLOW_LOC.search(loc):
            return False, f"локация: {loc[:60]}"
        return True, ""
    if prefs.on("country"):
        return False, why
    if prefs.on("remote") and not (remote_flag or REMOTE.search(loc) or FULLY_REMOTE.search((desc or "")[:6000])):
        return False, f"офис без remote: {loc[:60]}"
    return True, ""


def _location_rules(location: str, desc: str, remote_flag: bool | None, relaxed: bool = False) -> tuple[bool, str]:
    loc = location or ""
    head = (desc or "")[:6000]
    if prefs.own_city(loc):  # разрешил офис и гибрид в своём городе
        return True, ""
    if HYBRID.search(loc) and not OR_REMOTE.search(loc) and not FULLY_REMOTE.search(head):
        return False, f"офис/гибрид: {loc[:60]}"
    if UA_PLACE.search(loc) and not (remote_flag or REMOTE.search(loc) or FULLY_REMOTE.search(head)
                                     or re.search(r"\b(worldwide|anywhere)\b", loc, re.I)):
        return False, f"офис без remote: {loc[:60]}"
    anywhere_us = re.search(r"(?:United States|\bUSA?|U\.S\.(?:A\.)?)\s*[-–—]\s*(?i:remote)\b|(?i:must (?:reside|be located|be based|live)) (?i:with)?in (?:the )?"
                            r"(?i:continental )?(?:United States|US\b|U\.S\.|USA\b)", (desc or "")[:8000])
    if anywhere_us and not STRONG_ALLOW.search(loc):
        return False, f"локация: «{anywhere_us.group(0)[:60]}»"
    us = re.search(r"\b(?i:remote)\s*[-–—,:(|]\s*(?:US|USA|U\.S\.|United States)(?![\w])(?!\s*(?:or|/|,|and)\s*\w)", head[:300])
    if us and not STRONG_ALLOW.search(loc):
        return False, f"локация: «{us.group(0)}»"
    office = OFFICE_DESC.search((desc or "")[:20000])  # «#LI-Hybrid» и «3 дня в офисе» часто в самом конце (Jamf, 2026-12-22)
    if office:
        return False, f"офис/гибрид по описанию: «{office.group(0)[:50]}»"
    if UA_OTHER_CITY.search(loc) and not REMOTE.search(loc) and not (remote_flag and REMOTE.search(head)):
        return False, f"офис в другом городе: {loc[:40]}"
    m = DENY_LOC.search(loc) or desc_deny(head)
    if m:
        return False, f"локация: «{m.group(0)[:60]}»"
    if US_LOC.search(loc) and CLEARANCE.search(loc + " " + head[:600]):
        return False, f"локация: «{CLEARANCE.search(loc + ' ' + head[:600]).group(0)}»"
    if STRONG_ALLOW.search(loc):
        return True, ""
    weak = bool(ALLOW_LOC.search(loc))
    if weak and not COUNTRIES_NOT_UA.search(REMOTE.sub(" ", loc)):
        return True, ""
    # weak + перечислены страны («London / Europe, Berlin, UK»): неясно, решаем по стране ниже
    is_remote = remote_flag or bool(REMOTE.search(loc))
    if not is_remote:
        if not loc.strip():
            return (True, "") if FULLY_REMOTE.search(head) else (False, "нет признака удалёнки")
        if weak and FULLY_REMOTE.search(head):
            return True, "soft"  # «EMEA / UK, Spain, Germany» + «fully remote» в описании: неясно, штраф soft
        return False, f"офис без remote: {loc[:60]}"
    # remote, но в локации конкретное место, которое не Украина/Европа/весь мир: «Lagos, NG», «Ontario», «Spain»
    left = re.sub(r"[\W\d_]+", " ", GENERIC_LOC.sub(" ", loc)).strip()
    ua_in_desc = re.search(r"\bukrain|\banywhere in the world\b", head, re.I)
    if left and not ALLOW_LOC.search(loc) and not ua_in_desc:
        return False, f"remote только для: {loc[:60]}"
    # remote, но конкретная страна не Украина
    loc_wo_remote = REMOTE.sub(" ", loc)
    if COUNTRIES_NOT_UA.search(loc_wo_remote):
        rest = EU_COUNTRIES.sub(" ", loc_wo_remote)
        if relaxed and EU_COUNTRIES.search(loc_wo_remote) and not COUNTRIES_NOT_UA.search(rest):
            return True, "soft"
        return False, f"remote только для: {loc[:60]}"
    return True, ""


def location_hopeless(location: str, remote_flag=None) -> bool:
    """Отказ по одной строке локации, без описания: конкретный офис, ни remote, ни Европы/мира, ни Украины."""
    loc = location or ""
    if prefs.own_city(loc):
        return False
    return bool(loc.strip()) and not (remote_flag or REMOTE.search(loc) or ALLOW_LOC.search(loc) or GENERIC_LOC.search(loc))


MICRO_TASK = re.compile(r"\b(ai (?:trainer|data rater|rater|research contributor|tutor|grader|annotator)|"
                        r"data annotat\w+|annotator|rater|labell?er|data labell?ing)\b", re.I)
SUPPORT_NONIT = re.compile(r"\b(customer (?:support|service|care)|claims|night shift|call cent(?:er|re)|contact cent(?:er|re))\b", re.I)
SUPPORT_IT_TITLE = re.compile(r"\b(technical|it|helpdesk|help desk|service desk|application|software|saas|l1|tier ?1|"
                              r"customer success|developer|engineer|devops|platform|product)\b", re.I)
SUPPORT_IT_DESC = re.compile(r"\b(technical support|saas|software|api|troubleshoot\w*|debug\w*|sql|integrations?|"
                             r"ticketing|jira|zendesk|application support|it support)\b", re.I)


_TZ_TITLE = re.compile(r"\btime ?zones?\b|\b(?:hours|overlap)\b|\b(?:US|UK|Singapore|EST|PST) time\b|\bmarkets?\b|\bGEO\b", re.I)


def title_country(title: str, location: str) -> str | None:
    """Хвост названия, если в нём чужая страна: «Data Analyst - Remote USA». Часовой пояс («US West Timezone Overlap»), рынок («US Market»)
    и список, где есть Европа («(Europe, Asia)»), не ограничение; Украина в локации важнее, если в хвосте нет remote/only."""
    if not re.search(r"[,(\-–|]", title):
        return None
    tail = re.split(r"[,(\-–|]", title)[-1]
    if not COUNTRIES_NOT_UA.search(tail) or ALLOW_LOC.search(tail):
        return None
    group = re.search(r"\(([^()]*)\)?\s*$", title)
    whole = group.group(1) if group else tail
    if _TZ_TITLE.search(whole):  # пояс отбрасываем, но «Remote (Philippines) | US Hours» остаётся Филиппинами
        return title_country(title[:title.rfind(whole)].rstrip(" ,(-–|"), location)
    if ALLOW_LOC.search(whole) or re.search(r"\bor remote\b", whole, re.I):
        return None
    if UA_PLACE.search(location or "") and not re.search(r"\b(?:remote|only|based)\b", tail, re.I):
        return None
    return tail.strip()


_YEAR_OK = ("dev", "seo", "web", "nocode", "gamedev", "ai_auto", "content", "linkbuilding")  # где свой опыт уже есть


def _years_limit(rt: str | None = None) -> int:
    """С какого требования опыта вакансия не подходит. Уровень mine: год только в разработке и SEO, в остальном без опыта."""
    level = prefs.get()[0]["level"]
    if level == "mine":
        return 2 if rt in _YEAR_OK else 1
    return 3 if level == "two" else 2


def check(j: dict, max_age_days: int = 30, relaxed_loc: bool = True) -> tuple[bool, str]:
    title = j.get("title", "")
    desc = j.get("description", "") or ""
    extra = prefs.extra_role(title)  # направление вне обычного IT: правила «не IT» его не касаются
    if prefs.excluded(title):
        return False, f"стоп-слово в названии: {prefs.excluded(title)[:30]}"
    if any(hit for _, hit in prefs.own_rules(j, "always")):  # своё правило «брать всегда»: встроенные не спрашиваем
        j["_level"], j["_loc_soft"] = "title", False
        return True, ""
    for r, hit in prefs.own_rules(j, "block"):
        if hit:
            return False, f"своё правило: не брать «{str(r['words'])[:40]}»"
    need: dict[str, bool] = {}
    for r, hit in prefs.own_rules(j, "require"):
        need[r["field"]] = need.get(r["field"], False) or hit
    if not all(need.values()):
        return False, "своё правило: нет обязательных слов"
    level = _level_title(title)
    if prefs.on("senior") and SENIOR.search(level) and not JUNIOR_MANAGER_OK.search(level) and not JUNIOR.search(level):
        return False, "сеньорный заголовок"
    if prefs.on("senior") and SENIOR2.search(level):
        return False, "сеньорный заголовок"
    if prefs.on("manager") and (HIGH_TITLE.search(level) or (re.search(r"\bmanager\b", level, re.I) and not JUNIOR_MANAGER_OK.search(level))):
        return False, "сеньорный/управленческий заголовок"
    if prefs.on("remote") and re.search(r"\(hy(?:brid)?\b|\bhybrid\b|\bon-?site\b", title, re.I) and not prefs.own_city(f"{title} {j.get('location', '')}"):
        return False, "гибрид/офис в заголовке"
    if prefs.on("student") and re.search(r"\bco-?op\b|\bwerkstudent|\bworking student\b|\bmasterarbeit|\bbachelorarbeit|\bstage\b.{0,30}\(f/h\)|\balternance\b", title, re.I):
        return False, "студенческая программа одной страны (co-op, Werkstudent, stage)"
    if prefs.on("non_it") and not extra and re.search(r"\b(?:fire|civil|mechanical|electrical|structural|chemical|hvac|process) engineer|\bleader\b|\bhead\b", title, re.I):
        return False, "не IT / не джун"
    if prefs.on("non_it") and not extra and re.search(r"\b(clinical|administrative|accounting|nurs(?:e|ing)|pharma|legal assistant|recruit(?:er|ing))\b", title, re.I):
        return False, "не IT-роль"
    if prefs.on("micro") and MICRO_TASK.search(title):
        return False, "не IT-разработка (разметка/микро-задачи)"
    rt = role_type(title)
    if not rt:
        if prefs.on("non_it"):
            return False, "не IT-роль"
        rt = "other"
    chosen = prefs.get()[0]
    if not extra and (chosen["roles"] or chosen["custom"]) and ("support" if rt == "ops" else rt) not in chosen["roles"]:
        return False, "роль не из выбранных"
    if prefs.on("non_it") and rt == "support" and SUPPORT_NONIT.search(title) and not SUPPORT_IT_TITLE.search(title) \
            and not SUPPORT_IT_DESC.search(desc[:3000]):
        return False, "не IT (клиентский саппорт без IT-контекста)"
    tail = title_country(title, j.get("location", "")) if prefs.on("country") else None
    if tail:
        return False, f"страна в заголовке: {tail[:40]}"
    place = prefs.on("country") and _place_in_text(j.get("location") or "", desc)
    if place:
        return False, f"remote только для: {place[:60]}"
    ok, why = location_ok(_open_location(title, j.get("location") or "", desc), desc, j.get("remote"), relaxed_loc)
    if not ok and why.startswith("remote только") and relaxed_loc and places.open_elsewhere(j):
        ok, why, j["_wide"] = True, "soft", True  # одна роль сразу в разных частях света: решают ИИ и человек
    if not ok:
        return False, why
    j["_loc_soft"] = why == "soft"
    hint = (j.get("seniority_hint") or "").lower()
    j["_level"] = "title"
    if not JUNIOR.search(level) and "entry" not in hint and "intern" not in hint:
        if prefs.on("level_title") and NOT_ENTRY_TITLE.search(level):
            return False, "уровень выше джуна в заголовке"
        y0 = min_years(desc)
        hard = hard_level(desc, rt)
        if prefs.on("level_desc") and y0 is not None and y0 >= _years_limit(rt):
            return False, f"опыт {y0}+ лет"
        if y0 is not None:
            j["_level"] = "desc_years"
        elif ENTRY_DESC.search(desc):
            j["_level"] = "desc_words"
        elif prefs.on("level_desc") and hard and not j.get("_ua_friendly"):
            return False, f"ищут опытного: «{hard[:50]}»"
        elif rt == "support":
            j["_level"] = "support"
        elif j.get("_ua_friendly"):
            j["_level"] = "ua_company"  # компания нанимает из Украины: опыт не указан, пусть решает ИИ-проверка
        elif EXPERIENCED_DESC.search(desc[:8000]):
            j["_level"] = "desc_exp"  # «strong experience» без срока: не отказ, решает ИИ-проверка (2026-12-21)
        else:
            j["_level"] = "desc_none"  # 2026-12-20: опыт не требуют прямо; подходит ли пользователю, решает ИИ-проверка
    if chosen["level"] == "junior" and j["_level"] in ("desc_none", "desc_exp", "ua_company", "support"):
        return False, "нет прямого признака джуна"
    full = f"{title}\n{clean_text(desc)}"
    m = prefs.on("english") and en_high(full)
    if m:
        return False, f"английский: «{m.group(0)}»"
    mt = re.search(rf"\b({OTHER_LANGS})(?:\s*\([^)]*\))?\s+(?:language|speaking|speaker|native|translator|linguist)", title, re.I)
    if prefs.on("language") and mt:
        return False, f"язык в заголовке: «{mt.group(0)[:40]}»"
    m = prefs.on("language") and lang_req(full)
    if m:
        return False, f"язык: «{m.group(0)[:50]}»"
    if prefs.on("language") and len(GERMAN_TEXT.findall(desc[:3000])) >= 12:
        return False, "описание на немецком"
    if prefs.on("language") and len(POLISH_TEXT.findall(desc[:3000])) >= 8:
        return False, "описание на польском"
    if prefs.on("paid") and PAID_PLACEMENT.search(j.get("company") or ""):
        return False, "платная программа трудоустройства вместо вакансии (SynergisticIT)"
    why_res = prefs.on("residents") and resident_only(j)
    if why_res:
        return False, why_res
    y = min_years(desc)
    if prefs.on("level_desc") and y is not None and y >= _years_limit(rt):  # сколько лет уже много, выбирается в «Фильтрах»
        return False, f"опыт {y}+ лет"
    a = age_days(j.get("posted_at"))
    if a is not None:
        loc = j.get("location", "") or ""
        if re.search(r"\b(ukraine|україна|kyiv|kiev)\b", loc, re.I) or j.get("_ua_friendly"):
            lim = max(max_age_days, 60)
        else:
            lim = max_age_days + 1.5  # допуск на границу (30 -> 31.5)
        if a > lim:
            return False, f"старше {max_age_days} дней ({int(a)})"
    return True, ""


FILTER_VERSION = 2
FILTERS_FIXED = True
