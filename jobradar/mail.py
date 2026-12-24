"""Gmail: письма работодателей -> подтверждения, отказы, приглашения, тестовые.

Права: gmail.readonly и gmail.send (отправка только из outbox.py по кнопке человека; изменить или удалить письма нельзя). Без сторонних библиотек (urllib).
Настройка один раз:
  1) Google Cloud Console: проект -> включить Gmail API -> OAuth consent screen (External, Testing, добавь свой адрес в Test users)
     -> Credentials -> OAuth client ID -> тип «Desktop app» -> скачать JSON.
  2) Сохранить скачанный файл как data/gmail_client.json (папка data/ не коммитится).
  3) кнопка «Подключить» в разделе «Профиль» (или python cli.py gmail-auth; откроется браузер, согласие даёшь сам; токен ляжет в data/gmail_token.json)
Что хранится: id письма, дата, тема, домен отправителя, адрес для ответа (если он живой, нужен для напоминаний), тип и срок. Тексты писем не сохраняются, ИИ письма не видит.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import logging
import re
import secrets
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr, parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

from jobradar import db
from jobradar.config import DATA
from jobradar.util import norm_company, now_iso

log = logging.getLogger("jobradar")

SCOPE = "https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/gmail.send"
CLIENT_PATH = DATA / "gmail_client.json"
TOKEN_PATH = DATA / "gmail_token.json"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me"

# письма, которые вообще стоит смотреть: по теме и тексту (отсев рассылок и спама на стороне Gmail)
QUERY = ('(application OR applying OR applied OR interview OR candidate OR candidacy OR position OR "your role" '
         'OR assessment OR "take-home" OR "coding challenge" OR "thank you for your interest" OR "meeting invite" OR "invites you" OR "intro call" OR calendly '
         'OR вакансія OR вакансію OR вакансії OR вакансия OR вакансию OR відгук OR отклик OR співбесіда OR співбесіду OR собеседование OR інтервʼю OR "інтерв\'ю" '
         'OR резюме OR кандидат OR дзвінок OR "тестове завдання" OR "тестовое задание" OR "Повідомлення від" '
         'OR from:(teamtailor-mail.com OR greenhouse-mail.io OR ashbyhq.com OR lever.co OR breezy-mail.com OR workablemail.com OR applytojob.com '
         'OR smartrecruiters.com OR recruitee.com OR peopleforce.io OR calendly.com)) -category:promotions -category:social -in:sent -in:drafts')

SCHEMA = """
CREATE TABLE IF NOT EXISTS mail_events (
  message_id TEXT PRIMARY KEY,
  received_at TEXT,
  job_id INTEGER,
  app_id INTEGER,
  kind TEXT NOT NULL,
  subject TEXT,
  from_domain TEXT,
  matched_by TEXT,
  deadline TEXT,             -- срок из письма (тестовое, приглашение), как написано
  reply_to TEXT              -- живой адрес работодателя, не no-reply
);
CREATE INDEX IF NOT EXISTS ix_mail_job ON mail_events(job_id);
"""

_RX = {
    # код проверки почты (Greenhouse и др.): заявка НЕ принята, пока код не введён на сайте. Это не подтверждение
    "verification": re.compile(r"security code|verification code|verify your (?:email|e-mail)|confirm your (?:email|e-mail)|one-time (?:code|password)", re.I),
    "rejection": re.compile(r"unfortunately|not (?:be )?moving forward|will not be (?:moving|proceeding)|decided to (?:move|proceed|go) (?:forward )?with (?:other|another)|"
                            r"regret to inform|not (?:been )?(?:selected|successful)|(?:have |we.ve )?(?:chosen|decided) (?:not to|to not)|(?:won't|will not) be (?:moving|proceeding|progressing|advancing|continuing|considered)|unable to (?:move|proceed|offer)|"
                            r"not (?:to )?(?:move|proceed|progress|advance|continue)(?: you| your \w+)? (?:forward|further|to the next)|not (?:advancing|continuing with) your|"
                            r"(?:moving|move|proceed\w*|going) (?:ahead|forward) with (?:other|another|candidates (?:who|that)|someone)|(?:more|most) closely (?:match|align|fit)|"
                            r"pursue other candidates|other candidates (?:whose|who)|not be progressing|no longer (?:considering|being considered)|position has been filled|not a (?:fit|match)|"
                            r"к сожалению|\bвідмова\b|відмовляємо|(?:змушені|вимушені|вирішили|мусимо) (?:вам )?відмовити|на жаль|не підійшли один одному|(?:вимушені|вирішили) відхилити|зупинили свій вибір на (?:інших )?кандидатах", re.I),
    "test": re.compile(r"assessment|take-?home|coding (?:challenge|test|exercise)|technical (?:task|test|challenge)|test task|hackerrank|codility|"
                       r"codesignal|testgorilla|(?:first|trial|paid|test) (?:task|assignment)\b|тестов(?:ое|е) завдан|тестов(?:ое|ое) задан", re.I),
    # приглашение = конкретное предложение назначить время, а не слово «interview» в автоответе
    "interview": re.compile(r"(?:we(?:'d| would) like to|would like to|want to) (?:invite|schedule|set up|arrange|speak|chat|talk)|"
                            r"invite you (?:to (?:an? |the |our )?(?:[\w-]+ ){0,3}?(?:interview|call|chat|meeting|conversation|screening)\b|to (?:schedule|book|speak|talk|meet)\b)|invitation to (?:an? )?(?:interview|call)|"
                            r"book a (?:time|call|slot)|(?:select|choose|pick) a (?:time|slot|date)|your availability|are you available (?:for|on|at|this|next|tomorrow)\b|"
                            r"schedule (?:a|your) (?:call|interview|time|meeting) with|calendly\.com|"
                            r"meeting invite\b|invites you to (?:an? )?(?:[\w-]+ ){0,2}?(?:meeting|call|interview)|choose a (?:\w+ )?time\b|^intro(?:ductory)? call\b|"
                            r"meet\.google\.com/|teams\.microsoft\.com/|zoom\.us/j/|"
                            r"(?:обрати|обери|оберіть|вибрати|виберіть|выбрать|выберите) (?:\w+ ){0,3}(?:час|слот|время)\b|(?:зручн\w+|удобн\w+) (?:для вас )?(?:час|слот|время) (?:можна|можно|для)|"
                            r"посилання на (?:мій |наш |свій )?календар|ссылк\w+ на (?:мой |наш )?календарь|дзвін\w+-знайомств|"
                            r"(?:запросити|пригласить) (?:вас|тебе|тебя) на (?:\w+ ){0,3}(?:інтерв|співбесід|дзвін|розмов|зустріч|интерв|собеседован|звон|созвон|встреч)|"
                            r"(?:пропоную|пропонуємо|предлагаю|предлагаем) (?:\w+ ){0,3}(?:зідзвон|поспілкув|зустріт|созвон|пообщат)|актуальн\w+ (?:вам|тобі|для вас) поспілкув|"
                            r"(?:запрошу|запрошуємо|приглашаем) (?:вас )?(?:на )?(?:співбесід|собеседован)", re.I),
    "confirmation": re.compile(r"thank you for (?:applying|your application|your interest)|received your application|application (?:was )?(?:received|submitted)|"
                               r"we(?:'ve| have) received|successfully (?:submitted|applied)|your application (?:to|for|at)|thanks for applying|"
                               r"дякуємо за (?:відгук|заявку)|спасибо за (?:отклик|заявку)", re.I),
}
_ORDER = ("verification", "rejection", "test", "interview", "confirmation")  # приоритет: отказ важнее вежливой шапки «thank you for applying»
ALERT = ("test", "interview", "question")  # о таких письмах говорим сразу
OUTCOME = {"rejection": "rejected", "interview": "interview", "test": "test"}
_ATS_SENDERS = re.compile(r"greenhouse|lever\.co|ashbyhq|workable|smartrecruiters|recruitee|breezy|bamboohr|personio|teamtailor|jobvite|"
                          r"icims|workday|pinpoint|gem\.com|dover|notifications", re.I)


# рассылки досок вакансий перечисляют чужие компании: это не ответ на отклик
_JOB_BOARDS = re.compile(r"(?:^|\.)(?:djinni\.co|dou\.ua|linkedin\.com|r[ao]bota\.ua|work\.ua|adzuna\.\w+|jooble\.org|careerjet\.com|jobgether\.com|"
                         r"himalayas\.app|weworkremotely\.com|jobicy\.com|oneroadmap\.io|indeed\.com|glassdoor\.com)$", re.I)
_NO_NAME = {"company", "confidential", "unknown", "startup"}  # вместо компании заглушка: сопоставлять не по чему


def _names(company: str) -> list[str]:
    """«Translate.One (Corinthian Capital)»: письма приходят от любого из двух имён."""
    out = [norm_company(company)] + [norm_company(x) for x in re.findall(r"\(([^)]+)\)", company or "")]
    return [n for i, n in enumerate(out) if len(n) >= (3 if i == 0 else 5) and n not in _NO_NAME]


def _title_hits(title: str, text: str) -> int:
    """Сколько слов названия роли есть в письме: у одной компании бывает несколько откликов."""
    words = lambda s: set(re.findall(r"[a-zа-яіїєґ0-9+#]{2,}", (s or "").lower()))
    return len(words(title) & words(text))


_CONDITIONAL = re.compile(r"if you (?:are|'re|get|will be) (?:among|selected|shortlisted|chosen)|are planning to|planning to schedule|we may (?:contact|reach|invite)|"
                          r"\b(?:якщо|якби|у разі|если|в случае)\b|in case you (?:are|'re)|should you be selected|if selected|if your (?:profile|application) (?:is|matches)", re.I)


_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
_WHEN = (rf"(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day,?\s+)?(?:{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{4}})?|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH}(?:\s+\d{{4}})?|"
         r"\d{4}-\d{2}-\d{2}|\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?)")
_DEADLINE = [re.compile(rf"(?:deadline|due(?: date)?|submit(?:ted)?(?: it| your \w+)?|complete(?:d)?(?: it| the \w+)?|return(?: it)?|no later than|expires?|until|до|дедлайн|термін)\W{{1,4}}(?:is |on |by |до |before )*({_WHEN})", re.I),
             re.compile(rf"\b(?:by|before|until)\s+({_WHEN})", re.I),
             re.compile(r"\b(?:within|in the next|have|протягом|в течение)\s+((?:\d+|two|three|four|five|seven|ten)\s+(?:hours?|(?:business |working |calendar )?days?|weeks?|годин|дн\w+|час\w+))", re.I)]


def find_deadline(text: str) -> str | None:
    """Срок из письма словами письма: «January 5», «within 3 days». Нет явного срока: None, не додумываем."""
    for rx in _DEADLINE:
        m = rx.search(text or "")
        if m:
            return re.sub(r"\s+", " ", m.group(1)).strip()
    return None


# Djinni после слов работодателя ставит кнопки «Відповісти», «Відмовити» и текст вакансии: это не письмо
_BOARD_TAIL = re.compile(r"Відповісти\s*<https?:|===\s*Вакансія")


def body_text(payload: dict) -> str:
    """Текст письма из ответа Gmail (format=full): text/plain, иначе text/html без тегов."""
    plain, rich = [], []

    def walk(p):
        data = (p.get("body") or {}).get("data")
        if data:
            t = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
            if p.get("mimeType") == "text/plain":
                plain.append(t)
            elif p.get("mimeType") == "text/html":
                rich.append(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(style|script).*?</\1>", " ", t)))
        for x in p.get("parts") or []:
            walk(x)
    walk(payload or {})
    text = re.sub(r"\s+", " ", html.unescape(" ".join(plain or rich)))
    return _BOARD_TAIL.split(text, maxsplit=1)[0][:20000]


# «если тебя не выберут…», «наш процесс включает тест»: рассказ о процессе в автоответе, а не решение
_HYPOTHETIC = re.compile(r"\bif (?:you|your|we|not|selected|there)\b|\bshould (?:you|your|we)\b|in (?:the event|case)|\bmay (?:be|include|contact|reach|invite|ask)|"
                         r"\b(?:hiring|interview|recruit\w+|selection|application) process\b|next steps? (?:may|could|usually|typically|include)|only (?:those|candidates|selected)", re.I)
_TEST_ASK = re.compile(r"(?:complete|take|submit|start|finish|attached|invit\w+|sent you|sending you|link to|access)\b.{0,80}(?:assessment|take-?home|coding (?:challenge|test|exercise)|technical (?:task|test|challenge)|test task|hackerrank|codility|codesignal|testgorilla|(?:first|trial|paid|test) (?:task|assignment)\b)|"
                       r"(?:complete|take) (?:our|the|this|a) (?:[\w-]+ )?challenge|"
                       r"send (?:us|me) (?:a |the |your )?screenshots?\b|"
                       r"тестов(?:ое|е) завдан|тестов(?:ое|ое) задан", re.I)


# Workable и другие присылают копию анкеты: вопросы формы («Are you available to work…?») не приглашение
_FORM_COPY = re.compile(r"here(?:'|’)?s a copy of your application|a copy of your application data|here is a copy of your (?:application|responses|answers)", re.I)


_TO_YOU = re.compile(r"\b(?:you|your|ви|вам|вас|ваш\w*|ти|тобі|тебе|чи|вы|тебя|тебе|ли)\b", re.I)
_COURTESY = re.compile(r"\b(?:any|have|got) (?:\w+ )?questions\b|(?:є|есть|виникли|возникли) (?:\w+ )?(?:питання|запитання|вопросы)|what(?:'s| is| happens) next", re.I)


# «we are unable to move forward in the hiring process»: решение, хотя в нём и есть слова про процесс найма
_DECIDED = re.compile(r"\b(?:we are|we're) (?:unable|not able) to (?:move|proceed|progress|offer)|\b(?:we have|we've) decided\b", re.I)


def classify(subject: str, text: str) -> str:
    """Тип письма. Длинное тело разбираем по предложениям: «если…» и описание процесса решением не считаются."""
    subject, text = (re.sub("[\u2019\u02bc]", "'", x or "") for x in (subject, text))  # «won’t», «інтервʼю»: апострофы пишут по-разному
    m = _FORM_COPY.search(text)
    if m:
        text = text[:m.start()]  # дальше идут наши же ответы и вопросы формы
    sents = [s for s in re.split(r"(?<=[.!?])\s+|\n+", text or "") if s.strip()]
    firm = " \n".join(s for s in sents if (not _HYPOTHETIC.search(s) or (_DECIDED.search(s) and not re.search(r"\bif\b", s, re.I))) and not _CONDITIONAL.search(s))
    head = subject if not _CONDITIONAL.search(subject or "") else ""
    for k in _ORDER:
        if k == "test":
            if _RX[k].search(head or "") or _TEST_ASK.search(firm):
                return k
        elif k in ("rejection", "interview"):
            if _RX[k].search(f"{head}\n{firm}"):
                return k
        elif _RX[k].search(f"{subject}\n{text}"):
            return k
    if any(s.rstrip().endswith("?") and _TO_YOU.search(s) and not _COURTESY.search(s) for s in sents):
        return "question"  # живой вопрос незнакомыми словами: пусть человек прочитает сам
    return "other"


# --- OAuth (installed app, PKCE, loopback) -------------------------------------------------------
def _client() -> dict:
    if not CLIENT_PATH.exists():
        raise RuntimeError(f"нет {CLIENT_PATH.name}: см. инструкцию в jobradar/mail.py (скачай OAuth client «Desktop app» из Google Cloud)")
    d = json.loads(CLIENT_PATH.read_text(encoding="utf-8"))
    return d.get("installed") or d.get("web") or d


def _post(url: str, data: dict) -> dict:
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(), method="POST")
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())


def auth() -> str:
    """Один раз: открыть браузер, получить refresh-токен: читать почту и отправлять письма по кнопке."""
    c = _client()
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    got: dict = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            got.update({k: v[0] for k, v in q.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("<h3>Готово, вкладку можно закрыть.</h3>".encode())

    srv = HTTPServer(("127.0.0.1", 0), H)
    redirect = f"http://127.0.0.1:{srv.server_port}"
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": c["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
        "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
        "access_type": "offline", "prompt": "consent"})
    print("Открываю браузер для согласия (чтение почты и отправка писем по твоей кнопке). Если не открылся, перейди по ссылке:\n" + url)
    webbrowser.open(url)
    t = threading.Thread(target=srv.handle_request, daemon=True)
    t.start()
    t.join(timeout=300)
    srv.server_close()
    if got.get("state") != state or "code" not in got:
        raise RuntimeError("согласие не получено (таймаут или чужой state)")
    tok = _post(TOKEN_URL, {"code": got["code"], "client_id": c["client_id"], "client_secret": c.get("client_secret", ""),
                            "redirect_uri": redirect, "grant_type": "authorization_code", "code_verifier": verifier})
    if "refresh_token" not in tok:
        raise RuntimeError("Google не выдал refresh_token: отзови доступ на myaccount.google.com/permissions и повтори")
    tok["obtained"] = time.time()
    DATA.mkdir(parents=True, exist_ok=True)
    TOKEN_PATH.write_text(json.dumps(tok), encoding="utf-8")
    return "ok"


def _access_token() -> str:
    if not TOKEN_PATH.exists():
        raise RuntimeError("Gmail не подключён: раздел «Профиль», кнопка «Подключить Gmail»")
    tok = json.loads(TOKEN_PATH.read_text(encoding="utf-8"))
    if time.time() < tok.get("obtained", 0) + tok.get("expires_in", 0) - 60 and tok.get("access_token"):
        return tok["access_token"]
    c = _client()
    new = _post(TOKEN_URL, {"client_id": c["client_id"], "client_secret": c.get("client_secret", ""),
                            "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"})
    tok.update(new)
    tok["obtained"] = time.time()
    TOKEN_PATH.write_text(json.dumps(tok), encoding="utf-8")
    return tok["access_token"]


def _api(path: str, params: dict | None = None) -> dict:
    url = f"{API}/{path}" + ("?" + urllib.parse.urlencode(params, doseq=True) if params else "")
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {_access_token()}"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode())


# --- сопоставление с откликами ----------------------------------------------------------------
def _norm_text(s: str) -> str:
    return re.sub(r"[^a-z0-9а-яіїєґ]+", "", (s or "").lower())


_BOARD_LETTER = re.compile(r"^(?:Повідомлення від |Роботодавець зазначив)")  # Djinni пересылает слова работодателя, а не подборку вакансий


def match_application(apps: list[dict], from_hdr: str, subject: str, snippet: str, received: datetime) -> tuple[dict | None, str]:
    """Отклик, к которому относится письмо: название компании в отправителе, теме или тексте; письмо позже отправки.
    Несколько откликов в одну компанию: сначала тот, чья роль названа в письме, затем ближайший по времени."""
    name, addr = parseaddr(from_hdr)
    dom = addr.split("@")[-1].lower() if "@" in addr else ""
    board = _JOB_BOARDS.search(dom)
    if board and not _BOARD_LETTER.search(subject):
        return None, ""
    hay = _norm_text(f"{subject} {snippet[:160]}") if board else _norm_text(f"{name} {dom.split('.')[0] if not _ATS_SENDERS.search(dom) else ''} {subject} {snippet}")
    best: list[tuple[dict, str]] = []
    for a in apps:
        if not any(n in hay for n in _names(a["company"])):
            continue
        when = a.get("when")
        if when and received < when - timedelta(hours=1):
            continue  # письмо раньше отправки: чужое
        best.append((a, "company"))
    if not best:
        return None, ""
    def rank(x):
        title = x[0].get("title")
        hits = _title_hits(title, f"{subject} {snippet}")
        return -hits, -hits / max(1, _title_hits(title, title)), abs((x[0]["when"] or received) - received)  # «System Engineer» точнее, чем «Intern System Engineer»
    best.sort(key=rank)
    top = best[0][0]
    same = [b for b in best if norm_company(b[0]["company"]) == norm_company(top["company"])]
    return top, ("company" if len(same) == 1 else "company+nearest")


_FORM_MAIL = {"applytojob.com": "jazzhr", "greenhouse-mail.io": "greenhouse", "ashbyhq.com": "ashby", "lever.co": "lever", "breezy-mail.com": "breezy",
              "workablemail.com": "workable", "teamtailor-mail.com": "teamtailor", "smartrecruiters.com": "smartrecruiters"}


def match_by_form(apps: list[dict], from_hdr: str, received: datetime, confirmed: set[int]) -> dict | None:
    """Письмо подписано юридическим именем («Acme Holding»), а в базе имя доски («acme-jobs»). Та же система найма, письмо сразу после отправки
    и такой неподтверждённый отклик один: это он. Двое и больше: не гадаем."""
    dom = parseaddr(from_hdr)[1].split("@")[-1].lower()
    ats = next((a for d, a in _FORM_MAIL.items() if dom == d or dom.endswith("." + d)), None)
    near = [a for a in apps if ats and a.get("ats") == ats and a["job_id"] not in confirmed and a.get("when")
            and timedelta(minutes=-2) <= received - a["when"] <= timedelta(minutes=10)]
    return near[0] if len({a["job_id"] for a in near}) == 1 else None


def reply_address(headers: dict) -> str:
    """Адрес, на который работодателю можно ответить. Робот (no-reply): пусто."""
    from jobradar.outbox import NOREPLY
    addr = parseaddr(headers.get("reply-to") or headers.get("from", ""))[1].lower()
    return addr if "@" in addr and not NOREPLY.search(addr) else ""


def outside_company(from_hdr: str, subject: str, snippet: str) -> str:
    """Компания из письма «получили ваш отклик», которого нет в базе (подал не через программу). Пусто: не такое письмо.
    Только письма от систем найма и доменов .careers: рассылки и магазины сюда не попадают."""
    name, addr = parseaddr(from_hdr)
    dom = addr.split("@")[-1].lower() if "@" in addr else ""
    ats = bool(_ATS_SENDERS.search(dom) or re.search(r"applytojob\.com$", dom))
    if _JOB_BOARDS.search(dom) or not (ats or dom.endswith(".careers")):
        return ""
    if classify(subject, snippet) != "confirmation":
        return ""
    who = re.sub(r"(?i)\b(recruit\w*|talent( acquisition)?|careers?|hiring|team|hr|jobs|via .*)\b|[|@].*$", " ", name)
    who = " ".join(who.split()).strip(" -,:")
    if not who or re.search(r"(?i)no.?reply|notification|do.?not", who):
        who = dom.split(".")[0].title() if dom.endswith(".careers") else ""
    return who


def add_outside(con, company: str, subject: str, received_iso: str, mid: str) -> dict | None:
    """Завести отклик по письму-подтверждению, чтобы он считался. None, если такая вакансия уже есть."""
    m = re.search(r"(?i)\bfor (?:the )?(.{4,80}?) (?:position|role)\b", subject or "")
    title = m.group(1) if m else "Отклик (из письма)"
    link = f"https://mail.google.com/mail/u/0/#all/{mid}"
    jid = db.insert_job(con, {"url": link, "apply_url": link, "company": company, "title": title, "location": "", "source": "manual",
                              "status": "submitted", "status_reason": "подтверждено письмом работодателя", "found_at": received_iso})
    if not jid:
        return None
    cur = con.execute("INSERT INTO applications(job_id, created_at, submitted_at, outcome, mode, notes) VALUES(?,?,?,?,?,?)",
                      (jid, received_iso, received_iso, "sent", "mail", "найдено по письму"))
    return {"app_id": cur.lastrowid, "job_id": jid, "outcome": "sent", "status": "submitted", "company": company, "title": title,
            "when": datetime.fromisoformat(received_iso), "mode": "mail"}


def _apps(con, days: int) -> list[dict]:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = con.execute(
        "SELECT a.id app_id, a.job_id, a.outcome, a.submitted_at, a.created_at, a.notes, j.company, j.title, j.status, j.ats, a.mode "
        "FROM applications a JOIN jobs j ON j.id=a.job_id "
        "WHERE (a.submitted_at IS NOT NULL OR a.notes LIKE ?) AND COALESCE(a.submitted_at, a.created_at) >= ?",
        (db.CLICK_MARK + "%", since)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["when"] = datetime.fromisoformat(d["submitted_at"] or d["created_at"])
            if d["when"].tzinfo is None:
                d["when"] = d["when"].replace(tzinfo=timezone.utc)
            if d["mode"] == "tracker":  # в таблице есть только дата, часа отправки нет
                d["when"] = d["when"].replace(hour=0, minute=0)
        except (TypeError, ValueError):
            d["when"] = None
        out.append(d)
    return out


def apply_event(con, app: dict, kind: str, received_iso: str) -> None:
    """Применить письмо к отклику: подтверждение закрывает unconfirmed, отказ/приглашение/тест меняют итог."""
    if kind == "confirmation" and app["status"] == "unconfirmed":
        con.execute("UPDATE applications SET submitted_at=COALESCE(submitted_at, ?), outcome='sent' WHERE id=?", (received_iso, app["app_id"]))
        db.set_job_status(con, app["job_id"], "submitted", "подтверждено письмом работодателя")
    elif kind in OUTCOME and app["outcome"] != "offer":
        con.execute("UPDATE applications SET outcome=? WHERE id=?", (OUTCOME[kind], app["app_id"]))
    db.log_event(con, app["job_id"], "reply", "pass", kind)


def _ensure(con) -> None:
    con.executescript(SCHEMA)
    have = {r[1] for r in con.execute("PRAGMA table_info(mail_events)")}
    for col in ("deadline", "reply_to"):
        if col not in have:
            con.execute(f"ALTER TABLE mail_events ADD COLUMN {col} TEXT")


_SYNC_LOCK = threading.Lock()


def sync(days: int = 14, max_messages: int = 200) -> dict:
    """Прочитать свежие письма и привязать к откликам. Идемпотентно (письмо учитывается один раз)."""
    with _SYNC_LOCK:  # большой прогон и фоновая сверка не должны учесть одно письмо дважды
        return _sync(days, max_messages)


def _sync(days: int, max_messages: int) -> dict:
    with db.db() as con:
        _ensure(con)
        apps = _apps(con, 60)
        known = {r[0] for r in con.execute("SELECT message_id FROM mail_events")}
        confirmed = {r[0] for r in con.execute("SELECT job_id FROM mail_events WHERE kind='confirmation'")}
    res = {"scanned": 0, "matched": 0, "by_kind": {}, "need_code": 0}
    verif: dict[int, dict] = {}  # job_id -> отклик, которому пришёл код проверки в этом прогоне
    ids, page = [], None
    while len(ids) < max_messages:
        r = _api("messages", {"q": f"{QUERY} newer_than:{days}d", "maxResults": 100, **({"pageToken": page} if page else {})})
        ids += [m["id"] for m in r.get("messages", [])]
        page = r.get("nextPageToken")
        if not page:
            break
    for mid in reversed(ids[:max_messages]):  # от старых к новым: итог отклика решает последнее письмо
        if mid in known:
            continue
        try:
            m = _api(f"messages/{mid}", {"format": "metadata", "metadataHeaders": ["From", "Reply-To", "Subject", "Date"]})
        except Exception as e:  # одно письмо не должно ронять сверку
            log.warning("gmail %s: %s", mid, e)
            continue
        res["scanned"] += 1
        h = {x["name"].lower(): x["value"] for x in m.get("payload", {}).get("headers", [])}
        subj, frm, snippet = h.get("subject", ""), h.get("from", ""), m.get("snippet", "")
        try:
            received = parsedate_to_datetime(h["date"]).astimezone(timezone.utc)
        except Exception:
            received = datetime.fromtimestamp(int(m.get("internalDate", "0")) / 1000, tz=timezone.utc)
        app, how = match_application(apps, frm, subj, snippet, received)
        if not app and classify(subj, snippet) == "confirmation" and (app := match_by_form(apps, frm, received, confirmed)):
            how = "ats+time"
        if not app and (who := outside_company(frm, subj, snippet)):
            with db.db() as con:
                app = add_outside(con, who, subj, received.isoformat(), mid)
            if app:
                apps.append(app)
                how = "new"
        if not app:
            continue  # чужие письма не сохраняем
        try:  # письмо от работодателя: читаем целиком, отказ и срок часто не попадают в первые строки
            text = body_text(_api(f"messages/{mid}", {"format": "full"}).get("payload", {})) or snippet
        except Exception as e:
            log.warning("gmail body %s: %s", mid, e)
            text = snippet
        kind = classify(subj, text)
        deadline = find_deadline(text) if kind in ("test", "interview") else None
        with db.db() as con:
            con.execute("INSERT OR IGNORE INTO mail_events(message_id,received_at,job_id,app_id,kind,subject,from_domain,matched_by,deadline,reply_to) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?)", (mid, received.isoformat(), app["job_id"], app["app_id"], kind, subj[:160],
                                                        parseaddr(frm)[1].split("@")[-1].lower(), how, deadline, reply_address(h)))
            if kind not in ("other", "question", "verification"):
                apply_event(con, app, kind, received.isoformat())
        res["matched"] += 1
        if kind == "confirmation":
            confirmed.add(app["job_id"])
        if kind in ALERT and received > datetime.now(timezone.utc) - timedelta(days=5):
            try:  # сразу, не дожидаясь итога прогона
                from jobradar import telegram
                telegram.reply_alert(kind, app, subj, deadline, mid)
            except Exception as e:
                log.warning("reply alert: %s", e)
        res["by_kind"][kind] = res["by_kind"].get(kind, 0) + 1
        if kind == "verification":
            verif[app["job_id"]] = app
    res["need_code"] = notify_need_code(verif)
    try:
        res["rechecked"] = _recheck()
    except Exception as e:
        log.warning("gmail recheck: %s", e)
    return res


RULES_VERSION = 4  # 2026-12-24: приглашения на украинском, ссылки на календарь и часть отказов раньше не распознавались


def _recheck(limit: int = 150) -> int:
    """Один раз после смены правил: перечитать сохранённые «подтверждения» и «прочее». Нашёлся отказ, тест или приглашение: исправить итог."""
    if db.kv_get("mail_rules", 1) == RULES_VERSION:
        return 0
    with db.db() as con:
        old = [dict(r) for r in con.execute("SELECT e.message_id, e.job_id, e.app_id, e.kind, e.received_at, a.outcome, j.status, j.company, j.title FROM mail_events e "
                                            "JOIN jobs j ON j.id=e.job_id LEFT JOIN applications a ON a.id=e.app_id "
                                            "WHERE e.kind IN ('confirmation','other') ORDER BY e.received_at DESC LIMIT ?", (limit,))]
    changed = failed = 0
    for e in reversed(old):
        try:
            m = _api(f"messages/{e['message_id']}", {"format": "full"})
        except Exception as x:
            log.warning("gmail recheck %s: %s", e["message_id"], x)
            failed += 1
            continue
        h = {x["name"].lower(): x["value"] for x in m.get("payload", {}).get("headers", [])}
        text = body_text(m.get("payload", {})) or m.get("snippet", "")
        kind = classify(h.get("subject", ""), text)
        deadline = find_deadline(text) if kind in ("test", "interview") else None
        with db.db() as con:
            con.execute("UPDATE mail_events SET reply_to=? WHERE message_id=?", (reply_address(h), e["message_id"]))
            if kind not in OUTCOME and kind != "question":
                continue
            con.execute("UPDATE mail_events SET kind=?, deadline=? WHERE message_id=?", (kind, deadline, e["message_id"]))
            if e["outcome"] == "sent" and kind in OUTCOME:  # итог, который человек поставил сам, не трогаем
                apply_event(con, e, kind, e["received_at"])
        changed += 1
    if not old or failed < len(old):  # почта не отвечала совсем: повторим в следующую сверку
        db.kv_set("mail_rules", RULES_VERSION)
    return changed


def notify_need_code(verif: dict[int, dict]) -> int:
    """Письмо с кодом проверки пришло, а заявка ещё не подтверждена: сообщить пользователю. Код вводит только он сам.
    Уведомляем, если для этой вакансии нет письма-подтверждения и она не в статусе «подано»."""
    n = 0
    for job_id, app in verif.items():
        with db.db() as con:
            j = db.get_job(con, job_id)
            done = con.execute("SELECT 1 FROM mail_events WHERE job_id=? AND kind='confirmation'", (job_id,)).fetchone()
            if not j or done or j["status"] == "submitted":
                continue
            db.set_job_status(con, job_id, "unconfirmed", "ждёт код из письма: введи его на странице формы")
            url = j.get("apply_url") or j.get("url") or ""
        try:
            from jobradar import telegram as notify
            notify.send("JobRadar: ждёт код от тебя", f"{j['company']}: введи код из письма на странице формы. {url}")
        except Exception as e:  # уведомление не должно ронять сверку
            log.warning("notify need_code: %s", e)
        n += 1
    return n


def replies(limit: int = 100) -> list[dict]:
    with db.db() as con:
        _ensure(con)
        return [dict(r) for r in con.execute(
            "SELECT e.message_id, e.received_at, e.kind, e.subject, e.deadline, e.from_domain, e.matched_by, j.company, j.title, j.id job_id "
            "FROM mail_events e JOIN jobs j ON j.id=e.job_id ORDER BY e.received_at DESC LIMIT ?", (limit,))]
