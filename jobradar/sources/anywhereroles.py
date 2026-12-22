"""AnywhereRoles (открытый MCP без ключа): отсюда берём только компании.

Описаний вакансий сервер не отдаёт, а откликаться вслепую нельзя. Поэтому из ссылок на сайты работодателей
добавляем их доски ATS, и дальше обычный обход читает вакансии целиком."""
from __future__ import annotations

import json
import logging
import re
import time
import urllib.request

from jobradar import db

log = logging.getLogger("jobradar")
URL = "https://anywhereroles.com/mcp"
QUERIES = ("junior developer", "junior", "intern", "trainee", "support", "qa")


def _search(args: dict) -> str:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "search_jobs", "arguments": args}}
    req = urllib.request.Request(URL, json.dumps(body).encode(), {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "User-Agent": "JobRadar"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read().decode("utf-8")
    data = [line[5:] for line in raw.splitlines() if line.startswith("data:")]
    return json.loads(data[-1] if data else raw)["result"]["content"][0]["text"]


def employer_links(text: str) -> list[str]:
    """Ссылки на вакансии прямо у работодателя; копии с других досок у нас уже есть."""
    return [m.group(1) for block in text.split("\n---\n") if "Source: Employer ATS" in block
            for m in [re.search(r"^URL: (\S+)", block, re.M)] if m]


def harvest(search=_search, pages: int = 3) -> int:
    """Раз в сутки. Возвращает, сколько новых компаний добавлено."""
    if time.time() - db.kv_get("anywhereroles_at", 0) < 86400:
        return 0
    from jobradar.sources import resolver
    links: list[str] = []
    for q in QUERIES:
        for page in range(1, pages + 1):
            try:
                text = search({"eligibleFrom": "UA", "query": q, "size": 50, "page": page, "includeAggregatorReposts": False})
            except Exception as e:
                log.info("anywhereroles: %s", str(e)[:120])
                break
            links += employer_links(text)
            if "\n---\n" not in text:
                break
    db.kv_set("anywhereroles_at", time.time())
    return resolver.harvest_links(links)
