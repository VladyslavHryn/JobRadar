"""Уведомления (Windows и Telegram) и бот: запуск, стоп, ответы на вопросы. Токен только из .env."""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import urllib.parse
import urllib.request

from jobradar.config import load_env, load_settings
from jobradar.i18n import T


log = logging.getLogger("jobradar")
_BAD = re.compile("[\x00-\x1f\x7f\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f\u2028\u2029'\"`$]")


def _clean(x: str, n: int) -> str:
    return _BAD.sub(" ", str(x))[:n].strip()


def toast(title: str, text: str) -> bool:
    # текст уходит через переменные окружения, а не склеивается в команду PowerShell
    ps = (
        "$aumid = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
        "$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
        "$x.GetElementsByTagName('text').Item(0).AppendChild($x.CreateTextNode($env:JR_TOAST_TITLE)) > $null;"
        "$x.GetElementsByTagName('text').Item(1).AppendChild($x.CreateTextNode($env:JR_TOAST_BODY)) > $null;"
        "$n = [Windows.UI.Notifications.ToastNotification]::new($x);"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($aumid).Show($n)"
    )
    env = {**os.environ, "JR_TOAST_TITLE": _clean(title, 60), "JR_TOAST_BODY": _clean(text, 240)}
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], timeout=15, capture_output=True, env=env,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0 and not r.stderr.strip()
    except Exception:
        return False


def _creds() -> tuple[str | None, str | None]:
    load_env()
    return os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")


def configured() -> bool:
    return all(_creds())


def _call(method: str, timeout: int = 15, **params) -> dict | None:
    """Вызов Bot API. Ошибка сети или отказ: None. Токен в журнал не попадает."""
    token, _ = _creds()
    if not token:
        return None
    data = urllib.parse.urlencode({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for k, v in params.items()}).encode()
    try:
        with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/{method}", data=data, timeout=timeout) as r:
            d = json.loads(r.read())
            return d if d.get("ok") else None
    except Exception:
        return None


def telegram(text: str, buttons: list | None = None, force_reply: bool = False) -> int | None:
    """Сообщение пользователю. buttons: ряды [(подпись, callback или https-ссылка)]. Возвращает id сообщения."""
    _, chat = _creds()
    if not chat:
        return None
    kw: dict = {"chat_id": chat, "text": T(text)[:4000], "disable_web_page_preview": "true"}
    if buttons:
        kw["reply_markup"] = {"inline_keyboard": [[{"text": T(t)[:60], **({"url": v} if v.startswith("http") else {"callback_data": v})} for t, v in row] for row in buttons]}
    elif force_reply:
        kw["reply_markup"] = {"force_reply": True, "input_field_placeholder": T("Твой ответ")}
    d = _call("sendMessage", **kw)
    return d["result"]["message_id"] if d else None


def send(title: str, text: str, buttons: list | None = None) -> None:
    s = load_settings()
    if s.get("windows_toast", True):
        toast(T(title), T(text))
    if s.get("telegram_enabled"):
        telegram(f"{title}\n{text}", buttons)


def run_summary(res: dict) -> None:
    """Один итог на прогон. Если появились новые вопросы, кнопка «Ответить» прямо в нём."""
    lines = [res.get("text", "")] + [f"Сбой: {p}" for p in (res.get("problems") or [])[:3]]
    buttons = [[("Ответить на вопросы", "ask")]] if res.get("questions") else []
    if res.get("waiting"):
        buttons.append([("Что ждёт меня", "todo")])
    send("JobRadar: прогон закончен", "\n".join(lines), buttons or None)


def reply_alert(kind: str, app: dict, subject: str, deadline: str | None, message_id: str) -> None:
    """Приглашение или тестовое: сразу и со сроком."""
    what = {"test": "Тестовое задание", "question": "Вопрос от работодателя"}.get(kind, "Приглашение")
    send(f"{what}: {app['company']}", f"{app.get('title') or ''}\n{subject}\nСрок: {deadline or 'в письме не указан'}",
         [[("Открыть письмо", f"https://mail.google.com/mail/u/0/#all/{message_id}")]])


CODE_MSGS: dict[int, int] = {}  # id сообщения с просьбой о коде -> id вакансии


def code_request(job: dict) -> None:
    s = load_settings()
    if s.get("windows_toast", True):
        toast(T("JobRadar: нужен код из письма"), T(f"{job['company']}: введи код в панели"))
    if s.get("telegram_enabled"):
        mid = telegram(f"{job['company']} прислал код на почту.\nОтветь на это сообщение кодом, и отклик уйдёт. Жду 15 минут.", force_reply=True)
        if mid:
            CODE_MSGS[mid] = job["id"]


class Bot:
    """Бот слушает только чат пользователя: запуск, стоп, вопросы, вакансии, которые ждут его."""
    HELP = "Команды:\n/go найти и откликнуться\n/stop остановить\n/ask вопросы работодателей\n/todo что ждёт меня\n/status что сейчас происходит"

    def __init__(self, go, stop, status):
        self.go, self.stop, self.status = go, stop, status
        self.offset = 0
        self.waiting: dict[int, str] = {}  # id сообщения с вопросом -> fingerprint

    def loop(self) -> None:
        import time
        if load_settings().get("telegram_enabled") and configured():
            d = _call("getUpdates", offset=-1)  # старые сообщения не выполняем
            if d and d["result"]:
                self.offset = d["result"][-1]["update_id"] + 1
        while True:
            if not (load_settings().get("telegram_enabled") and configured()):
                time.sleep(20)
                continue
            d = self._poll()
            if d is None:
                time.sleep(10)
                continue
            for u in d["result"]:
                self.offset = u["update_id"] + 1
                try:
                    self.handle(u)
                except Exception as e:
                    log.warning("telegram: %s", type(e).__name__)
                    telegram("Не получилось. Открой панель JobRadar на компьютере.")

    def _poll(self) -> dict | None:
        token, _ = _creds()
        q = urllib.parse.urlencode({"offset": self.offset, "timeout": 25, "allowed_updates": '["message","callback_query"]'})
        try:
            with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getUpdates?{q}", timeout=40) as r:
                return json.loads(r.read())
        except Exception:
            return None

    def handle(self, u: dict) -> None:
        cb, msg = u.get("callback_query"), u.get("message")
        chat = str(((cb or {}).get("message") or msg or {}).get("chat", {}).get("id", ""))
        if chat != str(_creds()[1]):
            return  # чужой чат: молчим
        if cb:
            _call("answerCallbackQuery", callback_query_id=cb["id"])
            return self.command(cb.get("data") or "")
        text = (msg.get("text") or "").strip()
        jid = CODE_MSGS.get((msg.get("reply_to_message") or {}).get("message_id"))
        if jid and text:
            from jobradar.apply import give_code
            telegram("Ввожу код." if give_code(jid, text) else "Поздно: форма уже закрылась. Подай ещё раз из очереди.")
            return
        fp = self.waiting.get(((msg.get("reply_to_message") or {}).get("message_id")))
        if fp and text and not text.startswith("/"):
            return self.answer(fp, text)
        self.command(text.lstrip("/").split("@")[0].lower())

    def command(self, c: str) -> None:
        from jobradar import db
        if c == "go":
            telegram("Запускаю. Пришлю итог, когда закончу." if self.go() else "Уже работаю.")
        elif c == "stop":
            self.stop()
            telegram("Останавливаюсь: закончу текущую форму и пришлю итог.")
        elif c == "status":
            telegram(self.status())
        elif c == "ask":
            self.ask()
        elif c.startswith("o:"):  # o:<fingerprint>:<номер варианта>
            _, fp, n = c.split(":")
            q = self._question(fp)
            if not q or int(n) >= len(q["options"]):
                return telegram("Этот вопрос уже закрыт.") and None
            self.answer(fp, q["options"][int(n)])
        elif c == "todo":
            with db.db() as con:
                js = [dict(r) for r in con.execute(
                    "SELECT id, company, title, status, status_reason, COALESCE(NULLIF(apply_url,''), url) url FROM jobs "
                    "WHERE status IN ('link_only','manual_only','captcha','unconfirmed','failed') ORDER BY COALESCE(posted_at,found_at) DESC LIMIT 6")]
            if not js:
                return telegram("Ничего не ждёт.") and None
            for j in js:
                telegram(f"{j['company']}: {j['title']}\n{(j['status_reason'] or '')[:200]}",
                         [[("Открыть", j["url"])], [("Я подал", f"sent:{j['id']}"), ("Убрать", f"skip:{j['id']}")]])
        elif c.startswith(("sent:", "skip:")):
            act, jid = c.split(":")
            with db.db() as con:
                (db.mark_sent_manually if act == "sent" else db.skip_job)(con, int(jid))
            telegram("Записал: подано." if act == "sent" else "Убрал.")
        else:
            telegram(self.HELP)

    @staticmethod
    def _questions() -> list[dict]:
        from jobradar import db
        from jobradar.profile.answers_bank import question_queue
        with db.db() as con:
            return [q for q in question_queue(con) if not q["done"]]

    def _question(self, fp: str) -> dict | None:
        return next((q for q in self._questions() if q["fingerprint"] == fp), None)

    def ask(self) -> None:
        qs = self._questions()
        if not qs:
            telegram("Вопросов нет.")
            return
        q = qs[0]
        left = f"\nЖдёт вакансий: {q['blocked_jobs']}. Всего вопросов: {len(qs)}."
        head = f"{q['example_company']} спрашивает:\n{q['text']}" + (f"\nТвой прошлый ответ: {q['suggest']}. Подтвердить?" if q.get("suggest") else "")
        if q["options"] and len(q["options"]) <= 12:
            telegram(head + left, [[(o, f"o:{q['fingerprint']}:{i}")] for i, o in enumerate(q["options"])])
        else:
            hint = "\nОтветь на это сообщение текстом." + (" Нужен точный вариант из списка на сайте, проще ответить в панели." if q["options"] else "")
            mid = telegram(head + left + hint, force_reply=True)
            if mid:
                self.waiting[mid] = q["fingerprint"]

    def answer(self, fp: str, value) -> None:
        from jobradar import db, pipeline
        from jobradar.profile.answers_bank import save_question_answer
        with db.db() as con:
            try:
                save_question_answer(con, fp, None, value, True)
            except (ValueError, KeyError) as e:
                telegram(f"Не сохранил: {e.args[0]}")
                return
        n = pipeline.requeue_answered()
        telegram("Сохранил." + (f" Вакансий снова в очереди: {n}, уйдут в следующий запуск." if n else ""))
        if self._questions():
            self.ask()
