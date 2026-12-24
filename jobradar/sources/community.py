"""Объявления там, где собираются люди, строящие продукты с ИИ: форум n8n и лента Vibehackers.
Компании пишут туда сами, часто нанимают из любой страны и смотрят на сделанное, а не на годы опыта."""
from __future__ import annotations

import html
import json
import re

from jobradar.config import DATA
from jobradar.db import known_urls
from jobradar.sources.common import job
from jobradar.util import atomic_write_text, cancelled, get_json, html_to_text, http_get, parse_date, polite

N8N = "https://community.n8n.io"
N8N_NEW = 12  # новых тем за один заход: форум маленький, за день появляется две-три
_HIRING = re.compile(r"\bhiring\b|\blooking (?:for|to hire)\b|\bwe need\b|\bwanted\b", re.I)
_OFFER = re.compile(r"\bfor hire\b|\bavailable\b|\bmy services\b|\bhire me\b|\blooking for (?:a |new )?(?:work|jobs?|clients?|opportunit\w+)\b|\blooking for (?:\w+ ){0,4}projects\b", re.I)
NO_PAY = re.compile(r"\brevenue[- ]shar\w+|\bcommission[- ]only\b|\bunpaid\b|\bequity[- ]only\b|\bno (?:salary|fixed pay)\b|\bprofit[- ]shar\w+ only\b", re.I)


def _field(text: str, *names: str) -> str:
    m = re.search(rf"^\W*(?:{'|'.join(names)})\W*:\W*(.+)$", text, re.I | re.M)
    return re.sub(r"\s+", " ", m.group(1)).strip(" *_|")[:100] if m else ""


_FILLER = re.compile(r"\b(?:fully|100%|all|or|and|remote(?:-first|ly)?|on-?site|in[- ]office|(?:full|part)[- ]time|freelance|contract(?:or)?|ongoing|long[- ]term|async|ok|first)\b", re.I)


def open_place(raw: str) -> str:
    """Место словами человека -> место для правил. «remote, part-time» это просто Remote, «REMOTE (AMER or EMEA)» открыто и для Европы.
    Названные страны и города не трогаем: решают общие правила."""
    if not re.search("remote", raw, re.I):
        return raw
    if re.search(r"\b(?:only|based|must)\b", raw, re.I):
        return raw
    if re.search(r"world ?wide|\banywhere\b(?! in)|\bglobal(?:ly)?\b|\bany (?:country|location|time ?zone)", raw, re.I):
        return "Remote, Worldwide"
    if re.search(r"\bEMEA\b|\bEurope\b|\bCET\b", raw, re.I):
        return "Remote, Europe"
    rest = re.sub(r"\bwith (?:some )?(?:working )?hours? .*", "", raw, flags=re.I)
    return raw if re.search(r"[^\W\d_]{2,}", _FILLER.sub("", rest)) else "Remote"


def clean_title(raw: str) -> str:
    """«[HIRING] AI Specialist — n8n (remote, Poland)» -> «AI Specialist — n8n (remote, Poland)»."""
    return re.sub(r"^\W*(?:now |we(?:'|’)?re |we are )?hiring\b\W*", "", raw, flags=re.I).strip() or raw


def n8n_jobs(want) -> list[dict]:
    topics = get_json(f"{N8N}/c/jobs/13.json").get("topic_list", {}).get("topics", [])
    fits = {}
    for t in topics:
        title = t.get("title") or ""
        if not t.get("pinned") and _HIRING.search(title) and not _OFFER.search(title) and want(clean_title(title)):
            fits[f"{N8N}/t/{t['id']}"] = t
    cache_p = DATA / "n8n_seen.json"  # темы без оплаты: чтобы не открывать их каждый час
    try:
        skipped = set(json.loads(cache_p.read_text(encoding="utf-8")))
    except Exception:
        skipped = set()
    known, out, before = known_urls(fits), [], len(skipped)
    for url in [u for u in fits if u not in known and u not in skipped][:N8N_NEW]:
        if cancelled():
            break
        t = fits[url]
        with polite("community.n8n.io", concurrency=1, gap=1.0):
            posts = get_json(f"{url}.json").get("post_stream", {}).get("posts", [])
        text = html_to_text(posts[0].get("cooked")) if posts else ""
        if not text or NO_PAY.search(text):
            skipped.add(url)
            continue
        title = clean_title(t["title"])
        place = _field(text, "location") or next(iter(re.findall(r"[(\[]([^)\]]*remote[^)\]]*)[)\]]", title, re.I)), "") or "Remote"
        out.append(job(url=url, company=_field(text, "company", "about us") or f"n8n: {(posts[0].get('username') or '?')}", title=title[:120], source="n8n_jobs",
                       ats="forum", location=open_place(place), description=text, posted_at=parse_date(t.get("created_at")), remote=bool(re.search("remote", place + title, re.I))))
    if len(skipped) != before:
        atomic_write_text(cache_p, json.dumps(sorted(skipped)[-500:]))
    return out


def vibehackers(want) -> list[dict]:
    raw = http_get("https://www.vibehackers.io/jobs-feed.xml")
    raw = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
    out = []
    for block in re.findall(r"<item>.*?</item>", raw, re.S):
        def tag(name, block=block):
            m = re.search(rf"<{name}[^>]*>(.*?)</{name}>", block, re.S)
            return re.sub(r"^<!\[CDATA\[|\]\]>$", "", m.group(1).strip()) if m else ""
        title, _, company = html.unescape(tag("title")).rpartition(" at ")
        text = html_to_text(tag("description"))
        if not title or not want(title) or NO_PAY.search(text):
            continue
        place = _field(text, "location") or "Remote"
        out.append(job(url=html.unescape(tag("link")).split("?")[0], company=company, title=title, source="vibehackers", location=place,
                       salary=_field(text, "salary") or None, description=text, posted_at=parse_date(tag("pubDate")), remote=bool(re.search("remote", place, re.I))))
    return out
