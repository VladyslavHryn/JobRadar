"""HN «Who is hiring» через Algolia API."""
from __future__ import annotations

import re

from jobradar.util import get_json, html_to_text, parse_date
from jobradar.sources.common import detect_ats, job
from jobradar.sources.community import NO_PAY, open_place

_LINK = re.compile(r'href="([^"]+)"')
_JUNIOR = re.compile(r"\b(junior|jr\.?|intern|internship|new grads?|graduates?|interns|entry[- ]level|trainee)\b", re.I)


_CLOSED = re.compile(r"\b(?:applications?|roles?|positions?|hiring)\b[^.|]{0,60}\bclosed\b|^\W*closed\b|\bno longer (?:accepting|hiring)\b", re.I)
_ROLE = re.compile(r"engineer|developer|\bqa\b|support|programmer|automation", re.I)

ALL_LINKS: list[str] = []  # все ссылки треда: из них resolver добавляет новые компании


def pick_title(parts: list[str], want) -> str:
    """Роль из первой строки. В посте часто несколько ролей через запятую: берём первую, которая подходит."""
    roles = [p for p in parts[1:] if _JUNIOR.search(p) or _ROLE.search(p)]
    single = [r.strip(" .") for p in roles for r in re.split(r"[,;/&+]| and ", re.sub(r"\([^)]*\)", "", p)) if _JUNIOR.search(r) or _ROLE.search(r)]
    return next((r for r in single if _JUNIOR.search(r)), "") or next((r for r in roles + single if want(r)), "") or (roles[0] if roles else "")


def hn(want) -> list[dict]:
    hits = get_json("https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=10").get("hits", [])
    story = next((h for h in hits if "who is hiring" in (h.get("title") or "").lower()), None)
    if not story:
        return []
    tree = get_json(f"https://hn.algolia.com/api/v1/items/{story['objectID']}")
    out = []
    ALL_LINKS.clear()
    for c in tree.get("children") or []:
        raw = c.get("text") or ""
        ALL_LINKS.extend(l.replace("&#x2F;", "/").replace("&amp;", "&") for l in _LINK.findall(raw))
        text = html_to_text(raw)
        first = html_to_text(raw.split("<p>", 1)[0]).split("\n", 1)[0][:400]  # шапка поста: компания | роль | место
        # без слова junior берём тоже, если удалёнка названа в первой строке: уровень и страну проверят общие правила
        if not text or "remote" not in (text if _JUNIOR.search(text) else first).lower() or NO_PAY.search(first) or _CLOSED.search(text[:250]):
            continue
        parts = [p.strip() for p in first.split("|")]
        company = parts[0][:80] if parts else "?"
        title = pick_title(parts, want) or (parts[1] if len(parts) > 1 else first[:80])
        if not want(title) and not _JUNIOR.search(title):
            continue
        location = next((p for p in parts[1:] if re.search(r"remote|onsite|hybrid", p, re.I)), "Remote")
        links = [l.replace("&#x2F;", "/").replace("&amp;", "&") for l in _LINK.findall(raw)]
        apply = next((l for l in links if detect_ats(l) not in ("other", None)), links[0] if links else None)
        ats = detect_ats(apply) if apply else None
        if ats in (None, "other", "linkedin"):  # ссылка на сайт компании, а не на анкету: откликаются по контактам из поста
            ats, apply = "hn", None
        out.append(job(url=f"https://news.ycombinator.com/item?id={c['id']}", apply_url=apply, company=company,
                       title=title[:120], source="hn", location=open_place(location), description=text,
                       posted_at=parse_date(c.get("created_at")), ats=ats))
    return out
