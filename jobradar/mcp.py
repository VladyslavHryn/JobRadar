"""Официальные MCP-серверы площадок (Djinni, Himalayas): вход по OAuth, согласие даёт человек на странице самой площадки.

Пароль программа не видит. Токены лежат в data/<площадка>_token.json (папка data не коммитится).
Программа только читает вакансии и берёт ссылки на отклик; сама откликов и правок профиля через MCP не делает."""
from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

from jobradar.config import DATA

# права просим самые узкие: ни рекрутерских, ни покупок, ни сообщений
SERVERS = {
    "djinni": {"name": "Djinni", "mcp": "https://djinni.co/mcp", "register": "https://djinni.co/oauth/register/",
               "authorize": "https://djinni.co/oauth/authorize/", "token": "https://djinni.co/oauth/token/",
               "scope": "candidate:read candidate:profile candidate:apply applications:read applications:write"},
    "himalayas": {"name": "Himalayas", "mcp": "https://mcp.himalayas.app/mcp", "register": "https://mcp.himalayas.app/oauth/register",
                  "authorize": "https://mcp.himalayas.app/authorize", "token": "https://mcp.himalayas.app/oauth/token",
                  "scope": "read_jobs read_profile write_jobs", "need": "write_jobs"},
}
UA = "JobRadar/1.0"


def token_path(server: str):
    return DATA / f"{server}_token.json"


def connected(server: str) -> bool:
    return token_path(server).exists()


def _http(url: str, data: bytes, headers: dict, timeout: float = 30):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.headers, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:200]
        raise RuntimeError(f"Сервер ответил {e.code}: {body}")


def _form(url: str, fields: dict) -> dict:
    return json.loads(_http(url, urllib.parse.urlencode(fields).encode(), {"Content-Type": "application/x-www-form-urlencoded"})[1])


def _save(server: str, token: dict) -> None:
    token["obtained"] = time.time()
    DATA.mkdir(parents=True, exist_ok=True)
    token_path(server).write_text(json.dumps(token), encoding="utf-8")


def connect(server: str) -> str:
    """Открыть страницу согласия площадки в обычном браузере человека и получить токен (OAuth + PKCE)."""
    cfg = SERVERS[server]
    got: dict = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            got.update({k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("<h3>Готово, вкладку можно закрыть.</h3>".encode())

    srv = HTTPServer(("127.0.0.1", 0), H)
    redirect = f"http://127.0.0.1:{srv.server_port}/callback"
    try:
        client = json.loads(_http(cfg["register"], json.dumps({
            "client_name": "JobRadar", "redirect_uris": [redirect], "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"], "token_endpoint_auth_method": "none", "scope": cfg["scope"]}).encode(), {"Content-Type": "application/json"})[1])
        verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(16)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        webbrowser.open(cfg["authorize"] + "?" + urllib.parse.urlencode({
            "response_type": "code", "client_id": client["client_id"], "redirect_uri": redirect, "scope": cfg["scope"], "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256", "resource": cfg["mcp"]}))
        t = threading.Thread(target=srv.handle_request, daemon=True)
        t.start()
        t.join(timeout=300)
    finally:
        srv.server_close()
    if got.get("state") != state or "code" not in got:
        raise RuntimeError(f"{cfg['name']}: согласие не получено")
    token = _form(cfg["token"], {"grant_type": "authorization_code", "code": got["code"], "redirect_uri": redirect,
                                           "client_id": client["client_id"], "code_verifier": verifier, "resource": cfg["mcp"]})
    _save(server, {**token, "client_id": client["client_id"]})
    return f"{cfg['name']} подключён"


def _access_token(server: str) -> str:
    token = json.loads(token_path(server).read_text(encoding="utf-8"))
    if time.time() < token.get("obtained", 0) + token.get("expires_in", 0) - 60:
        return token["access_token"]
    new = _form(SERVERS[server]["token"], {"grant_type": "refresh_token", "refresh_token": token["refresh_token"], "client_id": token["client_id"]})
    token.update(new)
    _save(server, token)
    return token["access_token"]


def outdated(server: str) -> bool:
    """Подключали, когда программа ещё не просила нужное право: часть функций не заработает, пока не переподключить.
    Сверяем только "need": Djinni выдаёт не всё, что у него просят, и переподключение этого не меняет."""
    try:
        granted = json.loads(token_path(server).read_text(encoding="utf-8")).get("scope")
    except (OSError, ValueError):
        return False
    return bool(granted) and not set(SERVERS[server].get("need", "").split()) <= set(str(granted).split())


def disconnect(server: str) -> None:
    token_path(server).unlink(missing_ok=True)


def _message(text: str, want_id) -> dict:
    """Ответ MCP приходит обычным JSON или потоком событий."""
    chunks = [ln[5:].strip() for ln in text.split("\n") if ln.startswith("data:")] or [text]  # не splitlines: внутри JSON бывают U+2028
    for c in chunks:
        try:
            m = json.loads(c)
        except ValueError:
            continue
        if m.get("id") == want_id:
            if "error" in m:
                raise RuntimeError(f"MCP: {m['error'].get('message')}")
            return m.get("result") or {}
    raise RuntimeError("MCP: пустой ответ")


def rpc(server: str, method: str, params: dict | None = None) -> dict:
    """Один запрос к MCP-серверу вместе с рукопожатием. Без входа работает то, что сервер отдаёт всем."""
    url = SERVERS[server]["mcp"]
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    if connected(server):
        headers["Authorization"] = f"Bearer {_access_token(server)}"

    def send(body: dict):
        return _http(url, json.dumps(body).encode(), headers)
    h, text = send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "JobRadar", "version": "1.0"}}})
    init = _message(text, 1)
    if h.get("Mcp-Session-Id"):
        headers["Mcp-Session-Id"] = h["Mcp-Session-Id"]
    headers["MCP-Protocol-Version"] = init.get("protocolVersion", "2025-06-18")
    send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    return _message(send({"jsonrpc": "2.0", "id": 2, "method": method, "params": params or {}})[1], 2)


def call(server: str, tool: str, args: dict) -> str:
    """Текст ответа инструмента."""
    r = rpc(server, "tools/call", {"name": tool, "arguments": args})
    text = "\n".join(c.get("text", "") for c in r.get("content") or [] if c.get("type") == "text")
    if r.get("isError"):
        raise RuntimeError(f"MCP: {text[:200]}")
    return text


# ---------------------------------------------------------------- Himalayas
_JOB_URL = re.compile(r"^https?://(?:www\.)?himalayas\.app/companies/([\w-]+)/jobs/([\w-]+)", re.I)


def himalayas_job(url: str) -> dict | None:
    """Вакансия Himalayas по ссылке (сайт программам показывает проверку «вы не робот», а MCP отдаёт без неё)."""
    m = _JOB_URL.match(url or "")
    if not m:
        return None
    text = call("himalayas", "get_job_details", {"company_slug": m[1], "job_slug": m[2]})
    title = re.search(r"^#\s+(.+)$", text, re.M)
    if not title:
        return None
    field = lambda name: (re.search(rf"^\*\*{name}:\*\*\s*(.+)$", text, re.M) or [None, ""])[1].strip()
    company = re.search(r"🏢\s*\*\*(.+?)\*\*", text)
    where = field("Location")
    short = "Remote: Ukraine+" if "Ukraine" in where else f"Remote: {where}"[:120]
    body = text.split("## Job Description", 1)[-1].strip()
    from jobradar.sources.common import job
    return job(url=url, company=company[1] if company else m[1], title=title[1].strip(), source="himalayas", location=short,
               description=body[:15000], ats=None, remote=True)


def himalayas_apply_url(url: str) -> str:
    """Прямая ссылка на анкету работодателя. Нужен вход: без него или без ссылки в ответе пусто."""
    m = _JOB_URL.match(url or "")
    if not m or not connected("himalayas") or outdated("himalayas"):
        return ""
    text = call("himalayas", "get_apply_link", {"company_slug": m[1], "job_slug": m[2]})
    for link in re.findall(r"https?://[^\s)\]>\"']+", text):
        link = link.rstrip(".,;:*_")
        if "himalayas.app" not in link:
            return link
    return ""


# ---------------------------------------------------------------- Djinni
_DJINNI_URL = re.compile(r"^https?://(?:www\.)?djinni\.co/jobs/(\d+)", re.I)


def plain(x):
    """Djinni помечает чужой текст как {"untrusted_recruiter_content": …}: это данные, дальше идут как обычные строки."""
    if isinstance(x, dict):
        return plain(x["untrusted_recruiter_content"]) if "untrusted_recruiter_content" in x else {k: plain(v) for k, v in x.items()}
    return [plain(v) for v in x] if isinstance(x, list) else x


def djinni(tool: str, args: dict) -> dict:
    return plain(json.loads(call("djinni", tool, args)))


def djinni_id(url: str) -> int | None:
    m = _DJINNI_URL.match(url or "")
    return int(m[1]) if m else None


def djinni_form(job_id: int) -> dict:
    """Что нужно для отклика: вопросы работодателя, требования и резюме из профиля."""
    j, p = djinni("get_job", {"job_id": job_id}), djinni("get_profile", {})
    return {"questions": [{"id": q["question_id"], "text": q.get("question") or "", "type": q.get("answer_type") or "text"} for q in j.get("screening_questions") or []],
            "cover_required": bool(j.get("requires_cover_letter")), "applied": bool(j.get("already_applied")),
            "blockers": [b if isinstance(b, str) else b.get("message") or b.get("code") or str(b) for b in j.get("apply_blockers") or []],
            "salary_rule": j.get("salary_rule") or {},
            "cvs": [{"id": c["cv_id"], "name": c.get("file_name") or str(c["cv_id"]), "default": bool(c.get("is_default"))} for c in p.get("cv_list") or []]}


def djinni_apply(job_id: int, letter: str, cv_id: int | None, answers: list[dict], salary: int | None) -> None:
    """Отклик от имени человека. Вызывается только из панели после того, как он увидел письмо и ответы и нажал «Отправить»."""
    args: dict = {"job_id": job_id}
    if letter.strip():
        args["cover_letter"] = letter.strip()[:5000]
    if cv_id:
        args["cv_id"] = int(cv_id)
    if answers:
        args["answers"] = [{"question_id": int(a["id"]), "value": str(a["value"]).strip()[:2000]} for a in answers]
    if salary:
        args["salary_usd_per_month"] = int(salary)
    call("djinni", "apply_to_job", args)
