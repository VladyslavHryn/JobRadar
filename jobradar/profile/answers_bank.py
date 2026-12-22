"""Банк ответов: канонические ключи вопросов + ответы пользователя (таблица answers)."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date

from jobradar import db

# Канонические категории: один ответ пользователя покрывает все формулировки.
CANON = [
    ("ai_ban", r"__AI__"),
    ("marketing_consent", r"(?:agree|consent|opt|receive|subscribe|allow|permission|contact me|communications?|send me|sign me up).{0,60}"
                          r"(?:marketing|newsletter|promotional|job alerts?|offers|news and updates)|"
                          r"(?:marketing|promotional|newsletter)s? (?:e-?mails?|communications?|messages?|materials?|offers?|consent|opt)|"
                          r"subscribe to (?:our|the) |job alerts?"),
    ("retention_consent", r"\bretain|\bretention|future (?:opportunities|openings|roles|vacancies|positions)|talent (?:pool|community|network)|"
                          r"keep (?:my|your) (?:data|information|resume|details|profile)"),
    ("privacy_consent", r"privacy (?:policy|notice|statement)|personal (?:data|information)|data protection|gdpr|"
                        r"processing of (?:my )?(?:personal )?data|candidate privacy|згод[аиу] на обробку"),
    ("background_check", r"background (?:check|screening|verification)|reference check"),
    ("criminal_record", r"criminal|convicted|conviction|felony|судим"),
    ("nda", r"\bnda\b|non[- ]disclosure|confidentiality agreement"),
    ("terms_consent", r"terms (?:and|&) conditions|terms of (?:use|service)|i (?:confirm|certify) that (?:the )?information"),
    ("eeo_gender", r"\bgender\b|\bsex\b|pronoun|sexual orientation|transgender|\blgbt"),
    ("eeo_race", r"\brace\b|ethnicit|hispanic|latino"),
    ("eeo_veteran", r"veteran"),
    ("eeo_disability", r"disabilit"),
    ("eeo_other", r"which of the following communities|communit(?:y|ies) do you (?:belong|identify)|neurodiver|^self[- ]identify\b"),
    ("security_clearance", r"security clearance|\bclearance\b"),
    ("current_country", r"from which country|which country (?:are you|do you) (?:currently )?(?:live|reside|based|located|work)|"
                        r"country (?:of residence|you (?:currently )?(?:live|reside))|country do you (?:currently )?work|where are you applying from"),
    ("work_location", r"preferred work location|preferred location|where (?:would|do) you (?:like|prefer) to work|"
                      r"work arrangement|work setup|working model"),
    ("sponsorship", r"sponsor"),
    ("work_authorization", r"(?:legally )?(?:authori[sz]ed|eligible|right|permit(?:ted)?) to work|work (?:permit|authori[sz]ation)"),
    ("relocation", r"relocat"),
    ("notice_period", r"notice period|how soon can you start|earliest start|when can you start|start date(?!\s*(?:month|year|\(mm))|availability to start|"
                      r"^available (?:from|date)|earliest possible (?:start|starting)|verfügbar ab|eintrittstermin|startdatum|beschikbaar vanaf"),
    ("hourly_rate", r"hourly|per hour|/\s?h(?:ou)?r\b|rate per hour|\bhour(?:ly)? (?:rate|pay|compensation)"),
    ("salary", r"salary|compensation|pay expectation|desired pay|rate expectation|expected (?:monthly|annual)? ?(?:pay|rate)|зарплат|заробітн|gehalt|salaris"),
    ("internet_backup", r"\binternet (?:connection|connectivity|speed|access|provider|backup|outage|service)|(?:stable|reliable|high[- ]speed|fast) internet|"
                        r"power outage|blackout|electricity|generator|backup (?:power|connection|internet)|відключен"),
    ("time_tracking", r"hubstaff|time[- ]?track|screen ?shot|monitoring software"),
    ("military", r"military|військов|мобіліза|бронюван|reservist"),
    ("telegram", r"telegram"),
    ("address", r"street|address line|home address|адрес|адреса|^\s*(?:full |your |mailing |postal |current )?address\s*[*:]*\s*(?:\(required\))?$"),
    ("postal_code", r"postal|zip ?code|post ?code|індекс"),
    ("how_heard", r"how did you (?:hear|find|learn)|where did you (?:hear|find|see)|source of application|\breferr(?:ed|al) by|звідки"),
    ("referral", r"\breferr(?:al|ed|er)\b(?! by)|who referred|referral (?:person|name|e-?mail|code)"),
    ("nationality", r"nationality|citizenship|citizen of which|what is your citizenship"),
    ("english_level", r"english (?:level|proficiency)|level of english|rate your english|рівень англ"),
    ("years_experience", r"years of (?:professional |commercial |relevant )?experience|\bhow many years\b"),
    ("hours_overlap", r"\btime ?zones?\b|\bworking hours\b|\boverlap(?:ping)?\b|\b(?:us|est|pst|cet|gmt|utc) hours\b|"
                      r"\b(?:night|evening|day|rotating|weekend|flexible|work|working)\s+shifts?\b|\bshift (?:work|schedule|hours)\b"),
    ("equipment", r"\blaptop\b|\bcomputer specs\b|\bown (?:equipment|computer)\b|\bhardware (?:requirements|specs?|setup|you|to)\b|\b(?:work|computer) equipment\b"),
    ("age_18", r"18 years|over 18|at least 18|legal age"),
    ("previously_worked", r"previously (?:worked|employed|applied)|worked (?:for|at) .{0,20} before|former employee"),
    ("relatives", r"relative|family member .{0,30}(?:work|employ)"),
]
CANON_RX = None  # собирается ниже, после AI_BAN

AI_BAN = re.compile(
    r"without (?:the )?(?:use of |using )?(?:any )?(?:ai|chatgpt|gpt|llms?|generative ai|ai tools)|"
    r"do not use (?:any )?(?:ai|chatgpt|gpt|generative)|(?:no|not) (?:use )?(?:ai|chatgpt)[- ](?:generated|written|tools)|"
    r"only your own words|answers? (?:must|should) be (?:written )?(?:entirely )?(?:by you|in your own words)|"
    r"ai[- ]generated (?:answers|responses|applications|content) will be (?:rejected|disqualified|discarded)|"
    r"we (?:will )?(?:reject|disqualify) .{0,40}(?:ai|chatgpt)|(?:use|in) only (?:my|your) own words|"
    r"(?:my|your) own words.{0,80}plagiari[sz]|не використовуй(?:те)? (?:ші|chatgpt|штучний)|"
    r"без використання (?:ші|штучного)", re.I)
CANON_RX = [(k, AI_BAN if rx == "__AI__" else re.compile(rx, re.I)) for k, rx in CANON]

LEGAL_KEYS = {"privacy_consent", "retention_consent", "background_check", "criminal_record", "nda", "terms_consent",
              "marketing_consent", "data_sharing_consent"}
# Ключи, которые всегда уходят человеку (факта нет и быть не может)
HUMAN_KEYS = {"years_experience_tech", "data_sharing_consent", "commitment"}

# --- узкие категории (проверяются до CANON) ---------------------------------------------------
_PRIVACYISH = r"personal (?:data|information)|your data|my data|privacy|gdpr|data protection|consent to"
THIRD_PARTY_RX = re.compile(
    r"third[- ]part|(?-i:\bUSA?\b|(?<!\w)U\.S\.(?:A\.?)?(?!\w))|united states|outside (?:of )?(?:the )?(?:eu|eea|european|your country)|"
    r"cross[- ]border|international(?:ly)? transfer|transfer(?:red|s|ring)? (?:of )?(?:my |your )?(?:personal )?(?:data|information)|"
    r"(?:share|disclos|sell|sold|sharing)\w* (?:of )?(?:my |your |the )?(?:personal )?(?:data|information)|"
    r"\bpartners\b|affiliates?|subsidiar|service providers|vendors", re.I)
PRIVACYISH_RX = re.compile(_PRIVACYISH, re.I)

TECH_WORDS = {
    "python", "java", "javascript", "typescript", "react", "angular", "vue", "node", "nodejs", "node.js", "express", "django",
    "flask", "fastapi", "spring", "laravel", "php", "ruby", "rails", "go", "golang", "rust", "kotlin", "swift", "scala",
    "c", "c#", "c++", ".net", "dotnet", "sql", "mysql", "postgresql", "postgres", "mongodb", "redis", "kafka", "docker",
    "kubernetes", "k8s", "aws", "azure", "gcp", "terraform", "ansible", "jenkins", "linux", "git", "graphql", "html", "css",
    "devops", "qa", "selenium", "cypress", "playwright", "wordpress", "seo", "unity", "flutter", "android", "ios", "macos",
    "windows", "excel", "tableau", "figma", "salesforce", "sap", "oracle", "elasticsearch", "rabbitmq", "nginx", "bash",
    "powershell", "r", "matlab", "pandas", "numpy", "pytorch", "tensorflow", "ml", "ai", "llm", "blockchain", "web3",
}
_TECH_ALT = "|".join(sorted((re.escape(t) for t in TECH_WORDS if len(t) > 1), key=len, reverse=True))
TECH_YEARS_RX = re.compile(
    r"(?:years?|how many years).{0,60}(?<![\w#+.])(?:" + _TECH_ALT + r")(?![\w#])|"
    r"(?<![\w#+.])(?:" + _TECH_ALT + r")(?![\w#]).{0,40}(?:years?|how many years)", re.I)
YEARS_RX = re.compile(r"years of (?:professional |commercial |relevant )?experience|\bhow many years\b|\byears? of\b", re.I)

EDU_LEVEL_RX = re.compile(
    r"highest (?:level of )?(?:education|degree|qualification)|level of education|education(?:al)? level|"
    r"degree (?:level|obtained|type|completed|status)|^\s*(?:your )?(?:highest )?degree\b|"
    r"(?:do you|have you) (?:have|hold|completed|obtained|earned) (?:a |an )?(?:\w+ )?(?:bachelor|master|degree|university|college)|"
    r"(?:bachelor|master)(?:'?s)? degree|educational (?:attainment|background|qualification)|"
    r"(?:currently )?(?:pursuing|enrolled in) (?:a |an )?(?:degree|bachelor|university)", re.I)

COMMITMENT_RX = re.compile(
    r"\btravel|\brelocat|in[- ]person|on[- ]?site|\boffice\b|\bcommut|\bhybrid\b|\bweekends?\b|\bovertime\b|"
    r"\bon[- ]call\b|night shift|\bvisa\b|\bmeet(?:ing)?s? (?:in person|with the team)", re.I)

SEED = {  # стартовый список «анкеты заранее»; answer: null = ещё не ответил
    "privacy_consent": "Согласие на обработку персональных данных / privacy notice (обычно чекбокс или Yes)",
    "retention_consent": "Хранить мои данные для будущих вакансий (talent pool)",
    "terms_consent": "Подтверждаю, что информация верна / terms and conditions",
    "background_check": "Согласны пройти background / reference check?",
    "criminal_record": "Были ли судимости?",
    "nda": "Готовы подписать NDA?",
    "eeo_gender": "Пол / гендер (EEO, можно Decline to self-identify)",
    "eeo_race": "Раса / этничность (EEO, можно Decline)",
    "eeo_veteran": "Статус ветерана США (EEO)",
    "eeo_disability": "Инвалидность (EEO, можно Decline)",
    "eeo_other": "Другие вопросы о разнообразии: ориентация, сообщества (EEO, можно Decline)",
    "relocation": "Готовы к релокации?",
    "internet_backup": "Интернет и резерв при отключениях света",
    "equipment": "Свой ноутбук/техника?",
    "military": "Воинский учёт / бронирование (украинские компании)",
    "telegram": "Ник в Telegram",
    "address": "Домашний адрес (улица, дом)",
    "postal_code": "Почтовый индекс",
    "previously_worked": "Работали/подавались в эту компанию раньше? (обычно No)",
    "relatives": "Есть родственники в компании? (обычно No)",
}


def norm_q(text: str) -> str:
    t = re.sub(r"\s+", " ", (text or "").lower())
    t = re.sub(r"[*:?!.,()\[\]\"'«»]", " ", t)
    return re.sub(r"\s+", " ", t).strip()[:200]


def canonical_key(label: str) -> tuple[str, bool]:
    """(ключ, канонический ли). Неканонический ключ = нормализованный текст вопроса."""
    lab = label or ""
    if AI_BAN.search(lab):
        return "ai_ban", True
    if THIRD_PARTY_RX.search(lab) and PRIVACYISH_RX.search(lab):
        return "data_sharing_consent", True  # передача данных третьим лицам/в США: решает только человек
    if len(lab) <= 110 and EDU_LEVEL_RX.search(lab) and not re.search(r"\bresult|\bgpa|\bgrade|\bscore", lab, re.I):
        return "education_level", True
    if YEARS_RX.search(lab) and TECH_YEARS_RX.search(lab):
        return "years_experience_tech", True  # «сколько лет Python?» — пользователь сам, не «Less than 1 year»
    for k, rx in CANON_RX:
        if rx.search(lab):
            return k, True
    return "q:" + norm_q(label), False


def load() -> list[dict]:
    """Все ответы. Стартовые вопросы, на которые ответа ещё нет, идут с answer=None."""
    import sqlite3
    try:
        with db.db() as con:
            data = db.answers_all(con)
    except sqlite3.OperationalError:  # базы ещё нет
        data = []
    have = {e["key"] for e in data}
    return data + [{"key": k, "question": q, "answer": None, "kind": "legal" if k in LEGAL_KEYS else "factual"} for k, q in SEED.items() if k not in have]


def find(label: str) -> dict | None:
    key, _ = canonical_key(label)
    bank = load()
    for e in bank:
        if e.get("key") == key and e.get("answer") not in (None, ""):
            return e
    # нечёткое совпадение для неканонических вопросов
    if key.startswith("q:"):
        words = set(key[2:].split())
        techs = words & TECH_WORDS
        best, score = None, 0.0
        for e in bank:
            if not str(e.get("key", "")).startswith("q:") or e.get("answer") in (None, ""):
                continue
            w2 = set(e["key"][2:].split())
            if (w2 & TECH_WORDS) != techs:  # другой язык/технология — другой вопрос
                continue
            j = len(words & w2) / max(1, len(words | w2))
            if j > score:
                best, score = e, j
        if best and score >= 0.95:
            return best
    return None


def upsert(key: str, question: str, answer, kind: str = "factual", source: str | None = None, auto_ok: bool | None = None) -> None:
    """Записать ответ. source: human|facts (происхождение факта); auto_ok: можно ли слать юридический ответ без проверки."""
    with db.db() as con:
        old = next((e for e in db.answers_all(con) if e["key"] == key), {})
        db.answer_put(con, {"key": key, "question": old.get("question") or question, "answer": answer, "kind": old.get("kind") or kind,
                            "source": source or old.get("source"), "auto_ok": auto_ok if auto_ok is not None else old.get("auto_ok"),
                            "updated": date.today().isoformat()})


def delete(key: str) -> None:
    with db.db() as con:
        con.execute("DELETE FROM answers WHERE key=?", (key,))


# --- сопоставление ответа с вариантами формы (детерминированно, без «ближайшего») --------------
YES_WORDS = {"yes", "y", "true", "да", "так", "agree", "i agree", "accept", "i accept"}
NO_WORDS = {"no", "n", "false", "нет", "ні", "не"}
DECLINE_WORDS = {"decline", "decline to answer", "decline to self identify", "decline to identify", "prefer not to say",
                 "prefer not to answer", "prefer not to disclose", "i don t wish to answer", "i do not wish to answer",
                 "rather not say", "choose not to disclose", "не раскрываю", "не розкриваю", "отказываюсь", "відмовляюсь",
                 "не хочу отвечать"}
DECLINE_OPT_RX = re.compile(r"decline|prefer not|don.?t wish|do not wish|choose not|not to (?:self[- ])?(?:identify|disclose)|"
                            r"rather not|wish not", re.I)
_NUM_RX = re.compile(r"\d+(?:[.,]\d+)?")


def norm_opt(text) -> str:
    """Регистр, пробелы, пунктуация убраны (буквы и цифры любых алфавитов остаются)."""
    t = re.sub(r"[^\w]+", " ", str(text or "").lower().replace("_", " "))
    return re.sub(r"\s+", " ", t).strip()


_CEFR = {"a1": ("beginner", "basic"), "a2": ("elementary", "pre intermediate", "pre-intermediate"), "b1": ("intermediate",),
         "b2": ("upper intermediate", "upper-intermediate"), "c1": ("advanced",), "c2": ("proficient", "fluent", "native", "mastery")}


def match_option(value, options: list[str]):
    """Точный вариант формы для значения или None. Никакого «похожего»: число совпадает только целиком,
    yes/да/true и decline-синонимы сводятся к классу, остальное только по нормализованному равенству."""
    opts = [o for o in (options or []) if o is not None and str(o).strip()]
    if value in (None, "") or not opts:
        return None
    if isinstance(value, bool):
        value = "yes" if value else "no"
    if isinstance(value, (list, tuple)):
        out = [match_option(v, opts) for v in value]
        return out if out and all(o is not None for o in out) else None
    nv = norm_opt(value)
    if not nv:
        return None
    exact = [o for o in opts if norm_opt(o) == nv]
    if exact:
        return exact[0]
    cefr = _CEFR.get(re.sub(r"[^a-z0-9]", "", nv.split(" ")[0]) if re.match(r"^[abc][12]\b", nv) else "")
    if cefr:  # уровень по шкале CEFR («B1») -> словесный вариант формы; только точные синонимы уровня, не «ближайший»
        hit = [o for o in opts if norm_opt(o) in cefr or any(norm_opt(o).startswith(c + " ") or norm_opt(o).endswith(" " + c) for c in cefr)]
        if len(hit) == 1:
            return hit[0]
        exact_l = [o for o in opts if norm_opt(o) in cefr]
        if len(exact_l) == 1:
            return exact_l[0]
    if _NUM_RX.fullmatch(str(value).strip()):
        n = str(value).strip()  # «4» -> «4 (Advanced)», «5» -> «5 days»; диапазоны («2-5 years», «5+») и чужие числа не подходят
        lead = [o for o in opts if re.match(rf"\s*{re.escape(n)}(?=\s*[(:]|\s+[-–]\s+[^\W\d]|\s+(?:days?|years?)\b)(?!\s*[-–]\s*\d)", o)]
        return lead[0] if len(lead) == 1 else None
    if nv in YES_WORDS or nv in NO_WORDS:
        cls = YES_WORDS if nv in YES_WORDS else NO_WORDS
        base = [o for o in opts if norm_opt(o) in cls]
        if len(base) == 1:
            return base[0]
        if not base:  # «Yes, I am authorized»: вариант начинается с да/нет, ровно один такой
            first = {"yes", "да", "так"} if cls is YES_WORDS else {"no", "нет", "ні"}
            lead = [o for o in opts if norm_opt(o).split(" ")[0] in first]
            return lead[0] if len(lead) == 1 else None
        return None
    if nv in DECLINE_WORDS:
        dec = [o for o in opts if DECLINE_OPT_RX.search(o)]
        return dec[0] if dec else None
    return None


# --- метка <-> тип контрола --------------------------------------------------------------------
TEXT_ONLY_KEYS = {"first_name", "last_name", "full_name", "preferred_name", "email", "phone", "linkedin", "github",
                  "portfolio", "address", "postal_code", "telegram"}
_TEXTUAL = {"text", "email", "tel", "url", "search", "textarea", "input"}
CHOICE_ONLY_KEYS = {"languages"}
_CHOICE = {"select", "combobox", "checkbox", "radio", "multiselect"}
FILE_KEYS = {"resume", "cover_letter", "file"}


def label_control_compatible(canonical_key_: str, field_type: str | None) -> bool:
    """Может ли поле такого типа быть тем, о чём говорит метка. Неизвестный ключ/тип считается совместимым."""
    k, t = (canonical_key_ or ""), (field_type or "").lower()
    if not k or not t:
        return True
    if t == "file":
        return k in FILE_KEYS or k.startswith("q:")
    if k in FILE_KEYS:
        return t in ("textarea", "text", "file") if k == "cover_letter" else t == "file"
    if k in TEXT_ONLY_KEYS:
        return t in _TEXTUAL or (k == "date_of_birth" and t == "date")
    if k == "date_of_birth":
        return t in _TEXTUAL or t == "date"
    if k in CHOICE_ONLY_KEYS:
        return t in _CHOICE
    return True


# --- очередь вопросов, блокирующих вакансии ---------------------------------------------------
BLOCKING_JOB_STATUSES = ("review", "captcha", "manual_only")
# служебные поля вёрстки, не вопросы анкеты: строка поиска по сайту, заглушки «checkbox label»
_SKIP_LABEL = re.compile(r"^\s*(?:search\b|checkbox label\s*$|radio label\s*$|toggle\s*$|consent_(?:file_version|timestamp)\s*$)", re.I)
_SKIP_KEYS = {"ai_ban", "aux_checkbox", "resume", "cover_letter", "cookie_banner", "file", "override"}
_LEGALISH = LEGAL_KEYS | {"military", "security_clearance"}


def risk_class(key: str, label: str = "", ftype: str = "", options=None) -> str:
    """factual | legal | eeo | freeform."""
    if key.startswith("eeo_"):
        return "eeo"
    if key in _LEGALISH:
        return "legal"
    if key.startswith("q:") and not options and (ftype or "").lower() in ("textarea", "text", "input", ""):
        return "freeform"
    return "factual"


def fingerprint(label: str, ftype: str = "", options=None) -> str:
    opts = sorted({norm_opt(o) for o in (options or []) if o and str(o).strip() != "…"})
    raw = f"{norm_q(label)}|{(ftype or '').lower()}|{hashlib.sha1(chr(10).join(opts).encode('utf-8')).hexdigest()[:12]}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _has_answer(key: str, label: str, options) -> tuple[bool, bool]:
    """(есть ответ в банке, подходит ли он к вариантам)."""
    e = find(label)
    if not e:
        e = next((x for x in load() if x.get("key") == key and x.get("answer") not in (None, "")), None)
    if not e:
        return False, False
    if not options:
        return True, True
    return True, match_option(e["answer"], options) is not None


def _done(g: dict) -> tuple[bool, str | None]:
    """(вопрос закрыт, прошлый ответ на подтверждение). Юридический ответ без явного «можно слать» ждёт подтверждения один раз."""
    e = find(g["text"]) or next((x for x in load() if x.get("key") == g["key"] and x.get("answer") not in (None, "")), None)
    if not e:
        return False, None
    fits = not g["options"] or match_option(e["answer"], g["options"]) is not None
    if fits and (e.get("kind") != "legal" and e["key"] not in LEGAL_KEYS or e.get("auto_ok")):
        return True, None
    m = match_option(e["answer"], g["options"]) if g["options"] else e["answer"]
    return False, str(m) if m not in (None, "") else None


def question_queue(con) -> list[dict]:
    """Вопросы, из-за которых вакансии стоят (review/captcha/manual_only), сгруппированные по fingerprint.
    Источник: applications.fields последней заявки каждой такой вакансии (поля с answer.needs_human)."""
    from jobradar.profile import answerer  # ленивый импорт: answerer сам импортирует этот модуль
    from jobradar.config import load_settings
    st = ",".join("?" * len(BLOCKING_JOB_STATUSES))
    thr = int(load_settings().get("score_threshold", 55) or 0)  # ниже порога автоотклик не берёт
    rws = con.execute(
        f"SELECT j.id job_id, j.company, j.score, a.fields FROM jobs j JOIN applications a ON a.id="
        f"(SELECT MAX(id) FROM applications WHERE job_id=j.id) WHERE j.status IN ({st}) AND COALESCE(j.score,0) >= ?",
        (*BLOCKING_JOB_STATUSES, thr)).fetchall()
    groups: dict[str, dict] = {}
    for r in rws:
        try:
            fields = json.loads(r["fields"] or "[]")
        except ValueError:
            continue
        seen_fp = set()
        for f in fields:
            a = f.get("answer") or {}
            label = (f.get("label") or "").strip()
            if not label or not a.get("needs_human") or f.get("type") == "file" or a.get("key") in _SKIP_KEYS \
                    or AI_BAN.search(label) or _SKIP_LABEL.search(label) or answerer.std_key(label) is not None:
                continue
            opts = [o for o in (f.get("options") or []) if o and o != "…"]
            # группа чекбоксов: форма отдаёт каждый вариант отдельным полем с общим вопросом, это ОДИН вопрос
            box = f.get("type") == "checkbox" and len(opts) <= 1
            fp = fingerprint(label, f.get("type", ""), [] if box else opts)
            if box and fp in groups:
                groups[fp]["options"] += [o for o in opts if o not in groups[fp]["options"]]
            if fp in seen_fp:
                continue
            seen_fp.add(fp)
            key, _ = canonical_key(label)
            g = groups.get(fp)
            if g is None:
                g = groups[fp] = {"fingerprint": fp, "key": key, "text": label[:1200], "type": f.get("type", ""),
                                  "options": opts, "jobs": [], "reasons": {}, "company": r["company"]}
            g["jobs"].append((r["job_id"], r["score"] or 0))
            rs = a.get("reason") or ""
            if rs:
                g["reasons"][rs] = g["reasons"].get(rs, 0) + 1
    out = []
    for g in groups.values():
        g["job_ids"] = [i for i, _ in g["jobs"]]
        scores = [s for _, s in g.pop("jobs")]
        has, ok = _has_answer(g["key"], g["text"], g["options"])
        g.update({"blocked_jobs": len(scores), "max_score": max(scores), "avg_score": round(sum(scores) / len(scores), 1),
                  "example_company": g.pop("company"), "risk": risk_class(g["key"], g["text"], g["type"], g["options"]),
                  "has_answer": has, "answer_matches_options": ok,
                  "reasons": sorted(g["reasons"], key=g["reasons"].get, reverse=True)[:3]})
        g["done"], g["suggest"] = _done(g)
        g["priority"] = round(g["blocked_jobs"] * g["avg_score"], 1)
        out.append(g)
    out.sort(key=lambda x: (-x["priority"], x["fingerprint"]))
    return out


def save_question_answer(con, fp: str | None, key: str | None, value, auto_ok=None, question: str = "", source: str = "human") -> dict:
    """Ответ человека на вопрос из очереди -> банк (source=human). Возвращает что сохранено."""
    if value in (None, "") or (isinstance(value, (list, dict)) and not value):
        raise ValueError("пустой ответ")
    if isinstance(value, dict):
        raise ValueError("значение должно быть строкой, числом, булевым или списком")
    group = None
    if fp:
        group = next((g for g in question_queue(con) if g["fingerprint"] == fp), None)
        if not group:
            raise KeyError("вопрос с таким fingerprint не найден в очереди")
        key = group["key"]
        question = question or group["text"]
    if not key or not isinstance(key, str):
        raise ValueError("нужен fingerprint или key")
    if key == "ai_ban":
        raise ValueError("ai_ban не отвечается в банке")
    if not question:
        r = con.execute("SELECT text FROM questions WHERE key=?", (key,)).fetchone()
        question = r["text"] if r else key
    kind = "legal" if key in _LEGALISH else "factual"
    if auto_ok is not None and not isinstance(auto_ok, bool):
        raise ValueError("auto_ok должен быть булевым")
    matched = None
    if group and group["options"]:
        matched = match_option(value, group["options"])
        if matched is None:  # у вопроса есть список вариантов: ответ вне списка форма не примет, и «ближайший» мы не выбираем
            raise ValueError("ответ не совпал ни с одним вариантом формы: выбери один из вариантов")
    upsert(key, question, value, kind, source=source, auto_ok=auto_ok)
    res = {"key": key, "kind": kind, "auto_ok": bool(auto_ok) if auto_ok is not None else None}
    if matched is not None:
        res["matched_option"] = matched
    return res
