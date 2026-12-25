"""Движок автозаполнения: поиск полей, ответы, заполнение, капча, отправка."""
from __future__ import annotations

import re
import time
from pathlib import Path

from jobradar.profile import answerer
from jobradar.config import CV_DIR, DATA

FIELDS_JS = (Path(__file__).parent / "fields.js").read_text(encoding="utf-8")
BUTTONS_JS = (Path(__file__).parent / "buttons.js").read_text(encoding="utf-8")

from jobradar.profile.answers_bank import AI_BAN  # noqa: E402  единый источник
CAPTCHA_SEL = ("iframe[src*='recaptcha/api2/anchor'], iframe[src*='hcaptcha.com'], iframe[src*='challenges.cloudflare.com'], "
               ".cf-turnstile, .h-captcha, .g-recaptcha:not([data-size='invisible'])")
CAPTCHA_CHALLENGE = "iframe[src*='recaptcha/api2/bframe'], iframe[src*='hcaptcha.com'][src*='challenge'], iframe[title*='challenge' i]"
SUCCESS_TXT = re.compile(
    r"thank(?:s| you) for (?:your )?(?:applying|application|interest|submitting)|application (?:has been |was )?"
    r"(?:received|submitted|sent)|we(?:'ve| have) received your application|successfully (?:submitted|applied)|"
    r"your application is (?:in|on its way)|дякуємо за (?:відгук|заявку)|заявку (?:отримано|надіслано)", re.I)
# запрос, которым ATS принимает заявку (Ashby / Greenhouse / Lever / Workable / SmartRecruiters / Breezy)
SUBMIT_CALL = re.compile(r"ApiSubmit\w*Application|greenhouse\.io/.*/applications?(?:\?|$)|boards-api\.greenhouse|"
                         r"lever\.co/.*/apply|workable\.com/.*/apply|smartrecruiters\.com/.*/application|breezy\.hr/.*/apply|"
                         r"recruitee\.com/.*(?:candidates|/c/new|applications)|bamboohr\.com/.*(?:applicant|application|careers)|"
                         r"personio\.(?:com|de)/.*(?:recruiting|application|apply)|/jobs/[^/]+/applications?(?:\?|$)|applytojob\.com/apply", re.I)
TEXT_ONLY_KEYS = ("first_name", "last_name", "full_name", "email", "phone", "linkedin", "github", "portfolio")
SUCCESS_URL = re.compile(r"confirm|thank|success|submitted|applied|/done", re.I)


# Какое резюме под какой заголовок: первое совпадение. Файла нет в cv/: берём похожее из CV_INSTEAD, потом dev.pdf.
CV_BY_TITLE = (("linkbuilding", r"link ?-?build|\boutreach\b|backlink|л[іи]нкб[іи]лд|аутрич"),
               ("content", r"^(?!.*video).*(?:copy ?-?writ|content (?:manag|writ|edit|special|coord|assist|market|associate|operat)|\bwriter\b|\beditor\b|контент|коп[іи]райт|редактор)"),
               ("seo", r"\bseo\b|affiliate"), ("gamedev", r"\bunity\b|game ?dev|gameplay|game (?:developer|programmer|designer)|roblox|level design"),
               ("qa", r"\bqa\b|quality assurance|\btest(?:er|ing)\b|\btest (?:engineer|automation)|sdet"),
               ("web", r"word ?press|woo ?commerce|shopify|webflow|elementor|web ?master|\bcms\b|\bweb ?site|веб-?майстер|верстальник"),
               ("support", r"support|game operations|help ?desk|service desk|sys ?admin|system administrator|implementation|onboarding|customer success|п[іо]д?[дт]рим|техпод"),
               ("marketing", r"^(?!.*\b(?:engineer|developer|analyst)\b).*(?:marketing|\bppc\b|\bsmm\b|media ?buy|paid (?:media|search|social|ads)|google ads|social media|user acquisition|таргетолог|маркетолог)"),
               ("automation", r"\bn8n\b|zapier|\brpa\b|\bai (?:automation|workflow)|automation (?:specialist|expert|assistant)|(?:process|workflow) automation|"
                              r"low[- ]?code|no[- ]?code|power (?:platform|apps|automate)"),
               ("data", r"\bdata\b|analyst|analytics|\bbi\b"),
               ("frontend", r"front[- ]?end|\breact\b|\bui\b|\bux\b|web developer"), ("backend", r"back[- ]?end|python|node\.?js|nestjs|\bapi\b|golang|\bc#|\.net"),
               ("ai", r"\bai\b|automation|prompt|\bllm\b|agent"))  # последним: «NestJS Developer (AI-Assisted)» это backend
CV_BY_ROLE = {"seo": "seo", "qa": "qa", "support": "support", "ops": "support", "data": "data", "ai_auto": "automation", "web": "web", "nocode": "automation",
              "gamedev": "gamedev", "saas_support": "support", "content": "content", "linkbuilding": "linkbuilding", "ppc": "marketing", "marketing": "marketing",
              "va": "automation", "ai_qa": "qa"}
CV_INSTEAD = {"web": "frontend", "content": "seo", "linkbuilding": "seo", "marketing": "seo", "automation": "ai"}  # пока вариант не собран


def pick_cv(job: dict) -> Path | None:
    title = (job.get("title") or "").lower()
    name = next((n for n, rx in CV_BY_TITLE if re.search(rx, title)), None) or CV_BY_ROLE.get(job.get("role_type") or "", "dev")
    if re.search(r"full[- ]?stack", title):
        name = "dev"
    for n in (name, CV_INSTEAD.get(name, "dev"), "dev"):
        if (CV_DIR / f"{n}.pdf").exists():
            return CV_DIR / f"{n}.pdf"
    pdfs = sorted(CV_DIR.glob("*.pdf"))
    return pdfs[0] if pdfs else None


def named_cv(cv: Path | None, profile: dict) -> Path | None:
    """Копия резюме с человеческим именем: рекрутер видит Имя_Фамилия_CV.pdf, а не dev.pdf."""
    if not cv:
        return None
    who = "_".join(x for x in (profile.get("first_name"), profile.get("last_name")) if x) or "CV"
    who = re.sub(r"[^\w-]+", "_", who, flags=re.ASCII).strip("_") or "Candidate"
    out = DATA / "upload" / f"{who}_CV.pdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    if not out.exists() or out.read_bytes() != cv.read_bytes():
        out.write_bytes(cv.read_bytes())
    return out


def collect_fields(page) -> list[dict]:
    fields = page.evaluate(FIELDS_JS)
    for fr in page.frames[1:]:  # формы во фреймах (встроенный Greenhouse и т. п.)
        try:
            if fr.url and not re.search(r"recaptcha|hcaptcha|cloudflare|google|stripe|youtube|vimeo", fr.url):
                sub = fr.evaluate(FIELDS_JS)
                for f in sub:
                    f["frame"] = fr.url
                fields += sub
        except Exception:
            pass
    return fields


def _frame_for(page, f):
    if f.get("frame"):
        for fr in page.frames:
            if fr.url == f["frame"]:
                return fr
    return page


def _loc(page, f, idx: int | None = None):
    fid = f["ids"][idx] if idx is not None and f.get("ids") else f["id"]
    return _frame_for(page, f).locator(f"[data-jr='{fid}']").first


def _visible_options(page, f):
    fr = _frame_for(page, f)
    if f.get("controls"):
        loc = fr.locator(f"[id='{f['controls']}'] [role='option']")
        if loc.count():
            return loc
    return fr.locator("[role='option']:visible")


def _open_combo(page, f):
    el = _loc(page, f)
    try:
        el.click(timeout=2500)
    except Exception:
        try:
            el.click(timeout=2500, force=True)
        except Exception:
            el.focus()
            el.press("ArrowDown")
    time.sleep(0.5)
    if f.get("controls") is not None:
        try:
            f["controls"] = el.get_attribute("aria-controls") or f.get("controls") or ""
        except Exception:
            pass
    return el


def _close_combo(page, f, el):
    try:
        el.press("Escape")
        el.evaluate("e => e.blur()")
    except Exception:
        pass
    time.sleep(0.2)


def combobox_options(page, f) -> list[str]:
    try:
        el = _open_combo(page, f)
        opts = _visible_options(page, f).all_inner_texts()
        _close_combo(page, f, el)
        return [o.strip() for o in opts if o.strip()][:300]
    except Exception:
        return []


def text_pdf(text: str, stem: str) -> Path:
    """Простой PDF (A4, Helvetica) без сторонних библиотек: для письма-вложения."""
    import textwrap
    from jobradar.config import DATA
    lines = []
    for para in text.splitlines():
        lines += textwrap.wrap(para, 92) or [""]
    enc = lambda t: t.encode("cp1252", "replace").decode("latin-1").replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    pages = [lines[i:i + 50] for i in range(0, len(lines), 50)] or [[""]]
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    kids = []
    for pg in pages:
        body = "BT /F1 11 Tf 14 TL 60 790 Td " + " ".join(f"({enc(l)}) '" for l in pg) + " ET"
        objs.append(f"<< /Length {len(body.encode('latin-1'))} >>\nstream\n{body}\nendstream")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> /Contents {len(objs)} 0 R >>")
        kids.append(len(objs))
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>"
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    x = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF".encode()
    path = DATA / f"{stem}.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(out)
    return path


_IS_ON_JS = """e => {
  if (typeof e.checked === 'boolean') return e.checked;
  const a = e.getAttribute('aria-checked') || e.getAttribute('aria-pressed');
  if (a) return a === 'true';
  return /\\b(checked|selected|active)\\b/.test(e.className || '');
}"""


def set_on(page, f: dict, idx: int, want: bool = True) -> bool:
    """Включить радио/чекбокс и УБЕДИТЬСЯ, что состояние изменилось. Кастомные (скрытый input + стилизованный label)
    не переключаются через check(): пробуем по очереди сам input, label, ближайшего предка, пробел."""
    el = _loc(page, f, idx)

    def on() -> bool:
        try:
            return bool(el.evaluate(_IS_ON_JS))
        except Exception:
            return False
    if on() == want:
        return True
    fr = _frame_for(page, f)
    attempts = [
        lambda: el.set_checked(want, timeout=2000),
        lambda: fr.locator(f"label[for='{el.get_attribute('id')}']").first.click(timeout=2000) if el.get_attribute("id") else el.click(timeout=2000),
        lambda: el.locator("xpath=ancestor::label[1]").click(timeout=2000),
        lambda: el.locator("xpath=ancestor::*[@role='checkbox' or @role='radio'][1]").click(timeout=2000),
        lambda: (el.focus(), page.keyboard.press("Space")),
        lambda: el.click(timeout=2000, force=True),
    ]
    for a in attempts:
        try:
            a()
        except Exception:
            continue
        time.sleep(0.15)
        if on() == want:
            return True
    return False


def fill_one(page, f: dict, value, cv: Path | None) -> tuple[bool, str]:
    """Заполнить одно поле. (успех, ошибка)."""
    t = f["type"]
    try:
        if t == "file":
            if value is None and not re.search(r"resume|\bcv\b|curriculum", f.get("label") or "", re.I):
                a = f.get("answer")
                if isinstance(a, dict):
                    a["needs_human"] = True
                    a["reason"] = "файл не резюме: нужен ответ человека"
                return False, "файл не резюме: нужен ответ человека"
            if value is None or value == "__cv__":
                if not cv:
                    return False, "нет CV"
                _loc(page, f).set_input_files(str(cv))
                return True, ""
            if value == "__cover__":
                text = (f.get("answer") or {}).get("text") or ""
                if not text:
                    return False, "нет текста письма"
                stem = ("upload/" + Path(cv).stem.replace("_CV", "_Cover_Letter")) if cv and Path(cv).stem.endswith("_CV") else "cover_letter"
                _loc(page, f).set_input_files(str(text_pdf(text, stem)))
                return True, ""
            return False, "не CV-файл"
        if value in (None, ""):
            return False, "нет ответа"
        if t == "number":
            m = re.search(r"\d[\d,. ]*", str(value))
            if not m:
                return False, "нужно число"
            num = float(re.sub(r"[ ,]", "", m.group(0)).rstrip("."))
            lab = (f.get("label") or "").lower()
            if re.search(r"annual|year|per annum|yearly", lab) and re.search(r"month", str(value), re.I):
                num *= 12
            _loc(page, f).fill(str(int(num)))
            return True, ""
        if t in ("radio",):
            for i, opt in enumerate(f["options"]):
                if opt.strip().lower() == str(value).strip().lower():
                    if set_on(page, f, i):
                        return True, ""
                    return False, f"не удалось выбрать «{value}»: состояние не изменилось"
            return False, f"нет варианта «{value}»"
        if t == "checkbox":
            vals = value if isinstance(value, list) else [value]
            if len(f["options"]) == 1:  # одиночный чекбокс-согласие
                yes = str(vals[0]).strip().lower() in ("yes", "true", "1", "agree", "i agree", "да", "так") or \
                      str(vals[0]).strip().lower() == f["options"][0].strip().lower()
                if yes:
                    if not set_on(page, f, 0):
                        return False, "чекбокс не переключился"
                elif f.get("required"):
                    return False, "обязательный чекбокс, а ответ «No»: нужен человек"
                else:
                    return False, ""  # необязательный чекбокс с ответом «No»: оставляем не отмеченным, полем не считаем заполненным
                return True, ""
            done = False
            for i, opt in enumerate(f["options"]):
                if any(opt.strip().lower() == str(v).strip().lower() for v in vals):
                    if not set_on(page, f, i):
                        return False, f"чекбокс «{opt[:40]}» не переключился"
                    done = True
            return done, "" if done else f"нет варианта «{value}»"
        if t == "select":
            _loc(page, f).select_option(label=str(value), timeout=5000)
            return True, ""
        if t == "combobox":
            full = str(value)
            variants = list(dict.fromkeys(v.strip() for v in (full, full.split(",")[0], full.split(" ")[0]) if v.strip()))
            for vi, want in enumerate(variants):
                el = _open_combo(page, f)
                try:
                    el.fill("")
                except Exception:
                    pass
                el.type(want[:40], delay=25)
                time.sleep(1.4 if vi else 0.9)
                opts = _visible_options(page, f)
                if opts.count() or vi == len(variants) - 1:
                    break
                _close_combo(page, f, el)
            cnt = opts.count()
            target = None
            texts = [opts.nth(i).inner_text().strip() for i in range(min(cnt, 60))]
            wl = want.lower()
            idx = [(i, tx.lower()) for i, tx in enumerate(texts) if tx]  # пустые подсказки пропускаем
            for i, tl in idx:
                if tl == wl:
                    target = i
                    break
            if target is None:
                for i, tl in idx:
                    if tl.startswith(wl) or (len(tl) >= 3 and wl.startswith(tl)):
                        target = i
                        break
            if target is None:
                for i, tl in idx:
                    if wl in tl or (len(tl) >= 3 and tl in wl):
                        target = i
                        break
            if target is None and len(idx) == 1:  # единственная подсказка: берём, только если она похожа на запрос
                import difflib
                if difflib.SequenceMatcher(None, wl, idx[0][1]).ratio() >= 0.6:
                    target = idx[0][0]
            if target is None:
                _close_combo(page, f, el)
                return False, f"нет варианта «{want[:40]}» ({cnt} подсказок)"
            opts.nth(target).click(timeout=3000)
            time.sleep(0.2)
            return True, ""
        if t == "date":
            _loc(page, f).fill(str(value)[:10], timeout=5000)
            return True, ""
        el = _loc(page, f)
        if (f.get("answer") or {}).get("as_date"):
            y, m, d = str(value)[:10].split("-")
            hint = f"{f.get('placeholder') or ''} {f.get('label') or ''}".lower()
            value = f"{d}.{m}.{y}" if re.search(r"(?:dd|tt)\.mm", hint) else f"{m}/{d}/{y}" if "mm/dd" in hint else f"{d}/{m}/{y}" if "dd/mm" in hint else str(value)[:10]
            el.fill(value, timeout=5000)
            el.press("Tab")
            time.sleep(0.3)
            if el.evaluate("e => e.getAttribute('aria-invalid') === 'true' || !e.value"):
                return False, "сайт не принял дату"
            return True, ""
        el.fill(str(value), timeout=5000)
        fb = (f.get("answer") or {}).get("fallback")
        if fb and fb != value:  # форма не принимает значение (напр. N/A в поле email): подставить запасное
            try:
                el.evaluate("e => e.blur()")
                time.sleep(0.3)
                ok = el.evaluate("e => e.checkValidity() && e.getAttribute('aria-invalid') !== 'true'")
            except Exception:
                ok = True
            if not ok:
                el.fill(str(fb), timeout=5000)
        return True, ""
    except Exception as e:
        return False, str(e).split("\n")[0][:160]


def answer_for(f: dict, job: dict, profile: dict, overrides: dict, ai_banned: bool) -> dict:
    label = f.get("label") or f.get("placeholder") or f.get("name") or ""
    if label in overrides and overrides[label] not in (None, ""):
        v = overrides[label]
        if f.get("options") and f["type"] in ("checkbox", "radio", "select", "combobox"):
            v = answerer.map_to_options(v, f["options"]) or v  # «Python, TypeScript/JavaScript, C#» -> отметить Python, JavaScript
        return answerer.ans(v, "user", key="override")
    if f["type"] == "checkbox" and (f.get("options") or []) in (["on"], []) and answerer.std_key(label) in (
            "first_name", "last_name", "full_name", "email", "phone", "city", "country", "location"):
        f["required"] = False  # служебный чекбокс рядом с полем (Breezy и т.п.), его не трогаем
        return answerer.ans(None, "skip", key="aux_checkbox")
    if re.search(r"\bcookies?\b|tracking technolog|analytics (?:cookies|consent)|marketing cookies|"
                 r"strictly necessary|functional cookies|privacy preference center", label, re.I) and not f.get("required_hard"):
        f["required"] = False  # переключатели cookie-баннера, не вопросы анкеты: не трогаем (по умолчанию выключены)
        return answerer.ans(None, "skip", key="cookie_banner")
    if AI_BAN.search(label):
        # галочка «пишу своими словами»: её ставит сам пользователь в открытом окне перед отправкой, не блокирует заполнение
        f["required"] = False
        return answerer.ans(None, "skip", key="ai_ban", reason="галочку «свои слова» ставишь сам перед отправкой")
    if f["type"] == "date":  # «Company», «Title» рядом с датой: подпись соседнего поля, это не стандартное поле
        if answerer.std_key(label) in ("current_company", "current_title", "school"):
            f["required"] = False
            return answerer.ans(None, "skip", key="aux_date")
    if f["type"] == "file":
        if not f.get("required") and re.search(r"additional|other (?:files?|documents?)|attachments?", label, re.I):
            return answerer.ans(None, "skip", key="extra_file")  # второе такое же резюме не нужно
        if re.search(r"resume|cv\b|curriculum", label, re.I) or not re.search(r"cover|letter|photo|portfolio|transcript|\breferences?\b|recommendation|certificat|diploma", label, re.I):
            return answerer.ans("__cv__", "cv", key="resume")
        if re.search(r"cover|letter|motivation", label, re.I):  # и необязательное: письмо под вакансию лучше пустого поля
            if ai_banned:
                return answerer.ans(None, "rule", needs_human=f.get("required", False), reason="форма без ИИ", key="cover_letter")
            a = answerer.cover_letter(job, profile)
            if a.get("value") and not a.get("needs_human"):
                return dict(a, value="__cover__", text=a["value"])
            return a
        return answerer.ans(None, "rule", needs_human=f.get("required", False), reason="файл не CV", key="file")
    std = answerer.std_key(label)
    if std in TEXT_ONLY_KEYS and f["type"] in ("select", "radio", "checkbox"):
        # метка текстового поля («Full name», «Email»), а элемент выбор из списка: форма устроена не так, как мы думаем
        return answerer.ans(None, "rule", needs_human=True, key=std, reason=f"метка «{label[:40]}» не подходит к полю типа {f['type']}")
    if std == "cover_letter" and f["type"] in ("textarea", "text"):
        if ai_banned:
            return answerer.ans(None, "rule", needs_human=f.get("required", False), reason="форма без ИИ", key="cover_letter")
        return answerer.cover_letter(job, profile)
    opts = f.get("options") or []
    if ai_banned:
        # форма запрещает ИИ: для любого типа поля только банк и правила, без вызова ИИ
        a = answerer.answer_field(label, f["type"], opts, job, required=f.get("required", False),
                                  max_len=f.get("maxlength"), profile=profile, use_claude=False, ai_banned=True)
        if a["source"] == "none":
            a["needs_human"] = f.get("required", False)
            a["reason"] = "форма без ИИ: пиши сам"
        return a
    return answerer.answer_field(label, f["type"], opts, job, required=f.get("required", False),
                                 max_len=f.get("maxlength"), profile=profile)


def has_visible_captcha(page) -> bool:
    for fr in [page] + list(page.frames[1:]):
        try:
            loc = fr.locator(CAPTCHA_SEL)
            for i in range(loc.count()):
                if loc.nth(i).is_visible():
                    return True
        except Exception:
            pass
    return False


def challenge_open(page) -> bool:
    try:
        loc = page.locator(CAPTCHA_CHALLENGE)
        return any(loc.nth(i).is_visible() for i in range(loc.count()))
    except Exception:
        return False


_CODE_TXT = re.compile(r"(?:security|verification|confirmation|one-time) code|enter the (?:\w+[- ])?code|code (?:was |has been )?sent to", re.I)
_CODE_JS = """() => {
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && !e.disabled; };
  const all = [...document.querySelectorAll('input[type=text], input[type=tel], input[type=number], input:not([type])')].filter(vis);
  const boxes = all.filter(e => e.maxLength === 1 && !e.value);
  const el = boxes.length >= 4 ? boxes[0] : all.find(e => /security.?(?:code|input)|verification.?code|one-?time|otp/i.test([e.id, e.name, e.getAttribute('aria-label'), e.autocomplete, e.labels?.[0]?.innerText].join(' ')));
  if (!el) return false;
  document.querySelectorAll('[data-jr-code]').forEach(e => e.removeAttribute('data-jr-code'));
  el.setAttribute('data-jr-code', '1');
  return true;
}"""


def code_input(page):
    """Поле для кода из письма (Greenhouse просит его после «Отправить»). None, если сайт кода не просит."""
    for fr in [page.main_frame] + [f for f in page.frames if f != page.main_frame]:
        try:
            if _CODE_TXT.search(fr.inner_text("body", timeout=2000)) and fr.evaluate(_CODE_JS):
                return fr.locator("[data-jr-code]").first
        except Exception:
            continue
    return None


def enter_code(page, code: str) -> bool:
    el = code_input(page)
    if not el:
        return False
    el.click()
    page.keyboard.type(code.strip(), delay=60)
    page.wait_for_timeout(800)
    btn = find_submit(page)
    if btn and btn.is_enabled():
        btn.click(timeout=10000)
    return True


def page_text(page) -> str:
    try:
        return page.inner_text("body", timeout=5000)
    except Exception:
        return ""


def _hits(text: str) -> set[str]:
    return {m.group(0).lower() for m in SUCCESS_TXT.finditer(text or "")}


def submitted_ok(page, start_url: str, baseline: str | None = None) -> bool:
    """Успех = фраза подтверждения, которой НЕ было до клика (baseline), либо редирект на thanks/confirmation.
    Без baseline старая фраза на странице (например, в тексте формы) засчитала бы успех ложно."""
    now = _hits(page_text(page)[:20000])
    if baseline is not None:
        now -= _hits(baseline[:20000])
    if now:
        return True
    return page.url != start_url and bool(SUCCESS_URL.search(page.url))


def response_ok(entry: dict) -> bool:
    """Ответ на POST отправки считаем успехом, только если статус 2xx и тело выглядит как успех:
    JSON без ошибок (errors/error/success=false/ok=false). HTML и пустое тело сами по себе успехом не считаются."""
    import json
    if not (200 <= int(entry.get("status") or 0) < 300) or not SUBMIT_CALL.search(entry.get("url") or ""):
        return False
    body = (entry.get("body") or "").strip()
    if not body:
        return False
    try:
        d = json.loads(body)
    except Exception:
        return False
    if not isinstance(d, dict):
        return False

    def bad(x, depth=0):
        if not isinstance(x, dict) or depth > 2:
            return False
        if x.get("errors") or x.get("error") or x.get("success") is False or x.get("ok") is False:
            return True
        if str(x.get("status", "")).lower() in ("error", "failed", "failure"):
            return True
        return any(bad(v, depth + 1) for v in x.values() if isinstance(v, dict))
    return not bad(d)


_EMPTY_REQ_JS = """() => {
  const out = [];
  const shown = e => { const r = e.getBoundingClientRect(); if (r.width > 0 && r.height > 0) return true;
    if (e.type === 'radio' || e.type === 'checkbox') { const p = e.parentElement; return !!p && (p.checkVisibility ? p.checkVisibility() : p.getClientRects().length > 0); }
    return false; };
  const name = e => ((e.labels && e.labels[0] && e.labels[0].innerText) || e.getAttribute('aria-label') || e.name || e.id || e.tagName).replace(/\\s+/g, ' ').trim().slice(0, 60);
  const radios = new Set();
  for (const e of document.querySelectorAll('input[required], select[required], textarea[required], [role="checkbox"][aria-required="true"], [role="radio"][aria-required="true"]')) {
    const type = (e.type || '').toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset'].includes(type)) continue;
    if (e.disabled || e.closest('[class*="select__"], [role="listbox"], [aria-hidden="true"]') || e.getAttribute('role') === 'combobox') continue;
    if (type !== 'file' && !shown(e)) continue;
    if (type === 'radio') {
      if (radios.has(e.name)) continue; radios.add(e.name);
      if (![...document.querySelectorAll('input[type=radio]')].some(r => r.name === e.name && r.checked)) out.push(name(e));
    } else if (type === 'checkbox') { if (!e.checked) out.push(name(e)); }
    else if (type === 'file') { if (!(e.files && e.files.length)) out.push(name(e)); }
    else if (e.getAttribute('role') === 'checkbox' || e.getAttribute('role') === 'radio') { if (e.getAttribute('aria-checked') !== 'true') out.push(name(e)); }
    else if (!String(e.value || '').trim()) out.push(name(e));
  }
  return out;
}"""


def empty_required(page) -> list[str]:
    """Названия видимых обязательных полей, оставшихся пустыми (страховка перед нажатием «Отправить»)."""
    res: list[str] = []
    for fr in [page] + list(page.frames[1:]):
        try:
            res += fr.evaluate(_EMPTY_REQ_JS)
        except Exception:
            pass
    return res


def _button(page, kind: str):
    """Кнопка по назначению (submit | next | apply) на странице или во встроенной форме. Правила в buttons.js."""
    for fr in [page.main_frame] + [f for f in page.frames if f != page.main_frame]:
        if fr != page.main_frame and re.search(r"recaptcha|hcaptcha|cloudflare|google|stripe|youtube|vimeo", fr.url or ""):
            continue
        try:
            if fr.evaluate(BUTTONS_JS, kind):
                return fr.locator(f"[data-jr-btn='{kind}']").first
        except Exception:
            continue
    return None


def click_next(page) -> bool:
    """Кнопка следующего шага многошаговой формы (не «Submit»)."""
    btn = _button(page, "next")
    if not btn:
        return False
    try:
        btn.click(timeout=4000)
        return True
    except Exception:
        return False


def find_submit(page):
    return _button(page, "submit")


def dismiss_cookies(page) -> None:
    """Баннер cookie закрывает форму: отказываемся от необязательных, если такая кнопка есть."""
    for rx in (r"^(reject|decline|refuse)( all)?( cookies)?$", r"^(only |use )?(necessary|essential)( cookies)?( only)?$", r"^(deny|disable) all$", r"^alle ablehnen$", r"^continue without accepting$"):
        loc = page.get_by_role("button", name=re.compile(rx, re.I))
        try:
            if loc.count() and loc.first.is_visible():
                loc.first.click(timeout=1500)
                return
        except Exception:
            continue


def click_apply_button(page) -> bool:
    btn = _button(page, "apply")
    if not btn:
        loc = page.locator("a:visible[href$='/apply'], a:visible[href*='/apply?'], a:visible[href$='#apply']")
        btn = loc.first if loc.count() else None
    if not btn:
        return False
    try:
        btn.click(timeout=5000)
        page.wait_for_load_state("domcontentloaded", timeout=15000)
        try:  # форма часто дорисовывается скриптом (Vue/React) после перехода
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        time.sleep(1.5)
        return True
    except Exception:
        return False


BOARD_HOSTS = re.compile(r"himalayas\.app|jobicy\.com|remotive\.com|remoteok\.com|weworkremotely\.com|euremotejobs\.com|news\.ycombinator\.com", re.I)
ATS_HOSTS = re.compile(r"greenhouse\.io|lever\.co|ashbyhq\.com|workable\.com|smartrecruiters\.com|recruitee\.com|"
                       r"bamboohr\.com|breezy\.hr|personio\.|teamtailor\.com|dover\.com|myworkdayjobs\.com|jobvite\.com", re.I)


def resolve_board(page, ctx) -> str | None:
    """Со страницы борда перейти на настоящую форму работодателя. Возвращает новый URL или None."""
    if not BOARD_HOSTS.search(page.url):
        return None
    hrefs = page.eval_on_selector_all("a[href]", "els => els.map(e => [e.href, (e.innerText||'').trim().toLowerCase()])")
    ats = [h for h, t in hrefs if ATS_HOSTS.search(h)]
    applyish = [h for h, t in hrefs if re.search(r"apply|відгук", t) and not BOARD_HOSTS.search(h) and h.startswith("http")]
    target = (ats or applyish or [None])[0]
    if target:
        page.goto(target, wait_until="domcontentloaded", timeout=45000)
        return page.url
    # кнопка Apply открывает новую вкладку или редирект
    for sel in ("a:visible:text-matches('apply', 'i')", "button:visible:text-matches('apply', 'i')"):
        loc = page.locator(sel)
        if not loc.count():
            continue
        try:
            with ctx.expect_page(timeout=8000) as pi:
                loc.first.click()
            np = pi.value
            np.wait_for_load_state("domcontentloaded", timeout=30000)
            url = np.url
            np.close()
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            return page.url
        except Exception:
            try:
                page.wait_for_load_state("domcontentloaded", timeout=10000)
                if not BOARD_HOSTS.search(page.url):
                    return page.url
            except Exception:
                pass
    return None
