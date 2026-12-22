"""HN «Who is hiring» через Algolia API."""
from __future__ import annotations

import re

from jobradar.util import get_json, html_to_text, parse_date
from jobradar.sources.common import detect_ats, job

_LINK = re.compile(r'href="([^"]+)"')
_JUNIOR = re.compile(r"\b(junior|jr\.?|intern|internship|new grad|graduate|entry[- ]level|trainee)\b", re.I)


ALL_LINKS: list[str] = []  # все ссылки треда: из них resolver добавляет новые компании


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
        if not text or "remote" not in text.lower() or not _JUNIOR.search(text):
            continue
        first = text.split("\n", 1)[0]
        parts = [p.strip() for p in first.split("|")]
        company = parts[0][:80] if parts else "?"
        title = next((p for p in parts[1:] if _JUNIOR.search(p) or re.search(r"engineer|developer|qa|support", p, re.I)),
                     parts[1] if len(parts) > 1 else first[:80])
        if not want(title) and not _JUNIOR.search(title):
            continue
        location = next((p for p in parts[1:] if re.search(r"remote|onsite|hybrid", p, re.I)), "Remote")
        links = [l.replace("&#x2F;", "/").replace("&amp;", "&") for l in _LINK.findall(raw)]
        apply = next((l for l in links if detect_ats(l) not in ("other", None)), links[0] if links else None)
        out.append(job(url=f"https://news.ycombinator.com/item?id={c['id']}", apply_url=apply, company=company,
                       title=title[:120], source="hn", location=location, description=text,
                       posted_at=parse_date(c.get("created_at")), ats=detect_ats(apply) if apply else "hn"))
    return out
