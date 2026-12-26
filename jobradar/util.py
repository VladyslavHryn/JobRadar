"""HTTP, нормализация текста, даты."""
from __future__ import annotations

import gzip
import html
import http.client
import ipaddress
import json
import os
import re
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"

# ключи в URL (query и путь вида /api/<key> у Jooble) не должны попадать в логи и тексты ошибок
_SECRET_QS = re.compile(r"(?i)([?&](?:app_key|app_id|key|token|api_key|apikey|access_token|secret|password)=)[^&\s#]+")
_SECRET_PATH = re.compile(r"(?i)(/api/)[A-Za-z0-9_-]{12,}")


def mask_url(url: str) -> str:
    return _SECRET_PATH.sub(r"\1***", _SECRET_QS.sub(r"\1***", str(url)))


class HttpError(Exception):
    def __init__(self, status: int, url: str):
        super().__init__(f"HTTP {status} {mask_url(url)}")
        self.status = status
        self.url = url  # настоящий URL: для кода, не для логов (str() его маскирует)


class Cancelled(Exception):
    """Прогон отменён по дедлайну (см. fetchers.fetch_all): поток должен быстро закончиться."""


# ---------------------------------------------------------------- кнопка «Стоп»
# ошибки, при которых до сайта не дошли вовсе: нет связи, а не отказ сайта
NO_NETWORK = re.compile(r"getaddrinfo|name resolution|timed out|unreachable|WinError 100(?:5[0134]|6[05])|не ответил за", re.I)
STOP = threading.Event()  # общий на процесс: ставит панель или бот, проверяют сбор, ИИ-проверка и отклики


# ---------------------------------------------------------------- отмена прогона (на поток)
_tls = threading.local()


def bind_cancel(ev: threading.Event | None) -> None:
    _tls.cancel = ev


def current_cancel() -> threading.Event | None:
    return getattr(_tls, "cancel", None)


def cancelled() -> bool:
    ev = getattr(_tls, "cancel", None)
    return bool(ev is not None and ev.is_set())


def check_cancel() -> None:
    if cancelled():
        raise Cancelled("прогон отменён по дедлайну")


# ---------------------------------------------------------------- лимит на хост
_host_lock = threading.Lock()
_host_sem: dict[str, threading.Semaphore] = {}
_host_last: dict[str, float] = {}
_host_cool: dict[str, float] = {}  # общий «отдых» хоста после 429/5xx
COOL_WAIT_CAP = 20.0  # дольше этого поток не ждёт: сразу ошибка, хост остынет сам
# хосты публичных API ATS: общий лимит на процесс (concurrency, пауза между запросами)
HOST_LIMITS = {
    "boards-api.greenhouse.io": (12, 0.02), "api.ashbyhq.com": (12, 0.02), "api.lever.co": (8, 0.05),
    "api.eu.lever.co": (8, 0.05), "api.smartrecruiters.com": (8, 0.05), "apply.workable.com": (4, 0.15),
    "himalayas.app": (4, 0.1),
}


def _sem(host: str, n: int) -> threading.Semaphore:
    with _host_lock:
        return _host_sem.setdefault(host, threading.Semaphore(n))


@contextmanager
def polite(host: str, *, concurrency: int = 2, gap: float = 0.25):
    """with polite('x.wd5.myworkdayjobs.com'): запрос. Не больше N одновременных запросов на хост и пауза gap."""
    sem = _sem(host, concurrency)
    with sem:
        with _host_lock:
            wait = _host_last.get(host, 0) + gap - time.time()
            _host_last[host] = max(time.time(), _host_last.get(host, 0) + gap)
        if wait > 0:
            time.sleep(wait)
        yield


def _host_ctx(host: str):
    lim = HOST_LIMITS.get(host)
    return polite(host, concurrency=lim[0], gap=lim[1]) if lim else nullcontext()


def set_cooldown(host: str, seconds: float) -> None:
    with _host_lock:
        _host_cool[host] = max(_host_cool.get(host, 0.0), time.time() + min(seconds, 600))


def _wait_cooldown(host: str, url: str) -> None:
    """Хост просил подождать: ждём остаток общего отдыха (один раз на всех), а если он длинный, не ждём, а падаем."""
    while True:
        check_cancel()
        with _host_lock:
            rem = _host_cool.get(host, 0.0) - time.time()
        if rem <= 0:
            return
        if rem > COOL_WAIT_CAP:
            raise HttpError(429, url)
        time.sleep(min(rem, 1.0))


def atomic_write_text(path, text: str) -> None:
    """tmp в той же папке + os.replace: читатель никогда не видит половину файла."""
    path = os.fspath(path)
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        for i in range(5):  # на Windows replace может упасть, пока файл кто-то читает
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if i == 4:
                    raise
                time.sleep(0.05 * (i + 1))
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def check_public_url(url: str) -> str:
    """SSRF: только http/https и только публичные адреса (без localhost, приватных сетей, file:)."""
    url = (url or "").strip()
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("нужна ссылка http:// или https://")
    if u.username or u.password:
        raise ValueError("ссылка с логином не подходит")
    host = u.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        raise ValueError("локальные адреса запрещены")
    try:
        infos = socket.getaddrinfo(host, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise ValueError("адрес не находится")
    for info in infos:
        if not ipaddress.ip_address(info[4][0].split("%")[0]).is_global:
            raise ValueError("адрес во внутренней сети, такие запрещены")
    return url


class _PublicRedirect(urllib.request.HTTPRedirectHandler):
    """Каждый редирект проходит ту же проверку публичного адреса; не больше 5 переходов."""
    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_public_url(urllib.parse.urljoin(req.full_url, newurl))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_PUBLIC_OPENER = urllib.request.build_opener(_PublicRedirect)


class Resp:
    __slots__ = ("status", "body", "headers")

    def __init__(self, status: int, body: bytes, headers: dict):
        self.status, self.body, self.headers = status, body, headers


_NET_ERRORS = (urllib.error.URLError, OSError, http.client.HTTPException, zlib.error, EOFError)


def http_fetch(url: str, *, timeout: float = 20, headers: dict | None = None, retries: int = 2,
               data: bytes | None = None, method: str | None = None, public_only: bool = False) -> Resp:
    """Как http_get, но отдаёт статус и заголовки. public_only: пользовательские ссылки, каждый редирект проверяется на публичный адрес. 304 (при If-None-Match) не ошибка: Resp(304, b'')."""
    h = {"User-Agent": UA, "Accept": "application/json, text/html, application/xml;q=0.9, */*;q=0.8",
         "Accept-Encoding": "gzip"}
    if headers:
        h.update(headers)
    host = urllib.parse.urlsplit(url).netloc.lower()
    last: Exception | None = None
    for attempt in range(retries + 1):
        check_cancel()
        _wait_cooldown(host, url)
        try:
            with _host_ctx(host):
                req = urllib.request.Request(url, headers=h, data=data, method=method)
                opener = _PUBLIC_OPENER.open if public_only else urllib.request.urlopen
                with opener(req, timeout=timeout) as r:
                    body = r.read()  # ssl.SSLError / IncompleteRead / обрыв тела ловятся ниже: это ретрай
                    if r.headers.get("Content-Encoding") == "gzip":
                        body = gzip.decompress(body)
                    return Resp(r.status, body, {k.lower(): v for k, v in r.headers.items()})
        except urllib.error.HTTPError as e:
            if e.code == 304:
                return Resp(304, b"", {k.lower(): v for k, v in e.headers.items()})
            if e.code in (429, 500, 502, 503, 504):
                ra = e.headers.get("Retry-After")
                try:
                    wait = float(ra) if ra else 2.0 * (attempt + 1)
                except ValueError:
                    wait = 2.0 * (attempt + 1)
                set_cooldown(host, wait)  # общий на хост: остальные потоки не спят каждый свои 20 с
                last = e
                if attempt < retries and wait <= COOL_WAIT_CAP:
                    continue
            raise HttpError(e.code, url) from None
        except ValueError as e:  # редирект на непубличный адрес: не ретраим
            if public_only:
                raise
            last = e
        except _NET_ERRORS as e:
            last = e
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
    if isinstance(last, urllib.error.HTTPError):
        raise HttpError(last.code, url) from None
    raise last if last else RuntimeError(mask_url(url))


def http_get(url: str, *, timeout: float = 20, headers: dict | None = None, retries: int = 2,
             data: bytes | None = None, method: str | None = None, public_only: bool = False) -> bytes:
    return http_fetch(url, timeout=timeout, headers=headers, retries=retries, data=data, method=method,
                      public_only=public_only).body


def get_json_cond(url: str, etag: str | None = None, **kw):
    """GET с If-None-Match. Возвращает (data | None, etag, status, nbytes); 304 -> (None, etag, 304, 0)."""
    hdrs = dict(kw.pop("headers", None) or {})
    if etag:
        hdrs["If-None-Match"] = etag
    r = http_fetch(url, headers=hdrs, **kw)
    if r.status == 304:
        return None, etag, 304, 0
    return json.loads(r.body.decode("utf-8", errors="replace")), r.headers.get("etag"), r.status, len(r.body)


def get_json(url: str, **kw):
    return json.loads(http_get(url, **kw).decode("utf-8", errors="replace"))


def post_json(url: str, payload: dict, **kw):
    kw.setdefault("headers", {})["Content-Type"] = "application/json"
    return json.loads(http_get(url, data=json.dumps(payload).encode(), method="POST", **kw).decode("utf-8"))


_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def html_to_text(s: str | None) -> str:
    if not s:
        return ""
    s = html.unescape(s)  # Greenhouse отдаёт экранированный HTML
    s = re.sub(r"(?is)<(style|script)\b.*?</\1>", " ", s)  # CSS и JS не текст вакансии
    s = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>", "\n", s)
    s = _TAG.sub(" ", s)
    s = html.unescape(s)
    lines = [_WS.sub(" ", ln).strip() for ln in s.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def norm_title(t: str) -> str:
    t = t.lower()
    t = re.sub(r"\(.*?\)|\[.*?\]", " ", t)
    t = re.sub(r"[^a-z0-9а-яіїєґ+#]+", " ", t)
    return _WS.sub(" ", t).strip()


_LEVEL_ALIAS = {"sr": "senior", "jr": "junior", "internship": "intern", "trainee": "intern", "principal": "staff"}
_LEVELS = {"senior", "junior", "intern", "lead", "staff"}


def _levels(words) -> set[str]:
    return {_LEVEL_ALIAS.get(w, w) for w in words if _LEVEL_ALIAS.get(w, w) in _LEVELS}


def title_similarity(a: str, b: str) -> float:
    """Схожесть заголовков 0..1 по max(len) слов (не по min: подмножество слов не считается совпадением).
    Уровни (senior/junior/intern/lead/staff) должны совпадать, иначе 0."""
    wa, wb = set(norm_title(a).split()), set(norm_title(b).split())
    if not wa or not wb or _levels(wa) != _levels(wb):
        return 0.0
    return len(wa & wb) / max(len(wa), len(wb))


def norm_company(c: str) -> str:
    """«All Cares (Scaleo)» и «AllCares» → «allcares»."""
    c = re.sub(r"\(.*?\)", " ", (c or "").lower())
    c = re.sub(r"\b(inc|llc|ltd|limited|gmbh|corp|co|sa|bv|s\.?r\.?o|oy|ab|operations|technologies|labs?|hq)\b\.?", " ", c)
    return re.sub(r"[^a-z0-9а-яіїєґ]+", "", c)


_TZ_SUFFIX = re.compile(r"\s*(UTC|GMT|Z)$", re.I)
_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d", "%d.%m.%Y %H:%M:%S", "%d.%m.%Y",
            "%Y%m%d", "%Y%m%dT%H%M%S", "%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y")


def parse_date(v) -> str | None:
    """Любая дата -> ISO (UTC). ms/sec timestamps, ISO, RFC 2822, '2026-12-18 08:27:43 UTC', 'YYYYMMDD'."""
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        if isinstance(v, str):
            v = v.strip()
            if re.fullmatch(r"\d{8}", v):  # 20261218: дата, а не unix-время
                return datetime.strptime(v, "%Y%m%d").replace(tzinfo=timezone.utc).isoformat()
            if re.fullmatch(r"\d+(\.\d+)?", v):
                v = float(v)
        if isinstance(v, (int, float)):
            x = float(v)
            if x > 1e11:
                x /= 1000
            if not 1e8 < x < 5e9:  # не дата (1973..2128): мусор вроде 0, 123, 99999999999999
                return None
            return datetime.fromtimestamp(x, tz=timezone.utc).isoformat()
        s = _TZ_SUFFIX.sub("+00:00" if _TZ_SUFFIX.search(v) else "", v)
        d = None
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            pass
        if d is None:
            try:
                d = parsedate_to_datetime(v)
            except (TypeError, ValueError):
                d = None
        if d is None:
            base = _TZ_SUFFIX.sub("", v)
            for fmt in _FORMATS:
                try:
                    d = datetime.strptime(base, fmt)
                    break
                except ValueError:
                    continue
        if d is None:
            return None
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc).isoformat()
    except Exception:
        return None


def age_days(iso: str | None) -> float | None:
    if not iso:
        return None
    try:
        d = datetime.fromisoformat(iso)
        return (datetime.now(timezone.utc) - d).total_seconds() / 86400
    except ValueError:
        return None


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


APP_TZ = "Europe/Kyiv"  # «сутки» для лимитов и отчётов; в базе всегда UTC


def _app_tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(APP_TZ)
    except Exception:  # нет tzdata (pip install tzdata): берём часовой пояс системы
        return datetime.now().astimezone().tzinfo


def today() -> str:
    return datetime.now(_app_tz()).strftime("%Y-%m-%d")


def day_start_utc(days_back: int = 0) -> str:
    """Начало суток по Киеву (полночь, с учётом перехода на летнее время) в UTC, ISO. days_back=1: вчера."""
    tz = _app_tz()
    d = datetime.now(tz).date() - timedelta(days=days_back)
    return datetime(d.year, d.month, d.day, tzinfo=tz).astimezone(timezone.utc).isoformat()
