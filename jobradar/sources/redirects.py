"""Ссылки Google Jobs (google.com/goto) ведут неизвестно куда. Проходим по редиректу: бесплатные хостинги
и накрутчики отсеиваем, страницу знакомой ATS возвращаем в автоотклик, остальным ставим настоящий адрес."""
import logging
import urllib.parse

import requests

from jobradar import db
from jobradar.sources.manual import detect_ats
from jobradar.util import check_public_url, now_iso

log = logging.getLogger(__name__)
JUNK = ("infinityfree", "000webhost", "blogspot.", "hostingfile", "jobleads.", "synergisticit")
AUTO_ATS = ("greenhouse", "lever", "ashby", "recruitee", "breezy", "bamboohr", "personio", "teamtailor", "workable", "smartrecruiters")


def unwrap_google(progress=None, limit: int = 60) -> dict:
    res = {"checked": 0, "junk": 0, "auto": 0}
    with db.db() as con:
        rows = [dict(r) for r in con.execute(
            "SELECT id, apply_url FROM jobs WHERE status IN ('link_only','queued') AND apply_url LIKE '%google.com/goto%' LIMIT ?", (limit,))]
    for i, r in enumerate(rows, 1):
        if progress:
            progress(f"Проверяю ссылки Google: {i} из {len(rows)}")
        try:
            final = requests.get(r["apply_url"], timeout=12, headers={"User-Agent": "Mozilla/5.0"}, stream=True).url
            check_public_url(final)
        except Exception as e:
            log.info("redirect %s: %s", r["id"], e)
            continue
        host = (urllib.parse.urlparse(final).hostname or "").lower()
        if host.endswith("google.com"):
            continue
        res["checked"] += 1
        with db.db() as con:
            if any(x in host for x in JUNK):
                db.set_job_status(con, r["id"], "filtered", f"мусорный сайт: {host}")
                res["junk"] += 1
                continue
            ats = detect_ats(final)
            con.execute("UPDATE jobs SET apply_url=?, updated_at=? WHERE id=?", (final, now_iso(), r["id"]))
            if ats in AUTO_ATS:
                con.execute("UPDATE jobs SET ats=? WHERE id=?", (ats, r["id"]))
                db.set_job_status(con, r["id"], "queued", "нашлась форма работодателя")
                res["auto"] += 1
    return res
