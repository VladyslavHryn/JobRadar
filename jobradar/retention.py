"""Срок хранения файлов с ПДн: старые скриншоты форм и логи откликов удаляются, ссылки на них в БД обнуляются.
Строки заявок и остальные данные не трогаются."""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path

from jobradar import config
from jobradar import db

log = logging.getLogger("jobradar.retention")

# колонка applications -> какой каталог хранит её файлы
_COLUMNS = (("shot_before", "SHOTS"), ("shot_after", "SHOTS"), ("log_path", "LOGS"))


def _old_files(root: Path, days: int, now: float) -> list[tuple[Path, int]]:
    """Файлы старше days дней строго внутри root. Симлинки не разыменовываем и не удаляем."""
    if days <= 0 or not root.is_dir():
        return []
    root_r = root.resolve()
    limit = now - days * 86400
    out: list[tuple[Path, int]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        # симлинки на каталоги в обход не берём
        dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))]
        for name in filenames:
            p = Path(dirpath) / name
            try:
                if p.is_symlink():
                    continue
                if not p.resolve().is_relative_to(root_r):
                    continue
                st = p.lstat()
                if st.st_mtime < limit:
                    out.append((p, st.st_size))
            except OSError:
                continue
    return out


def _norm(p: str | Path, root: Path) -> str:
    q = Path(p)
    if not q.is_absolute():
        q = root / q
    return os.path.normcase(os.path.abspath(q))


def cleanup(days_shots: int = 30, days_logs: int = 30, now: float | None = None, dry_run: bool = False) -> dict:
    """Удалить файлы старше N дней из config.SHOTS и config.LOGS, обнулить ссылки в applications.
    0 = эту папку не чистить. Возвращает {"files": N, "bytes": N}."""
    now = time.time() if now is None else now
    roots = {"SHOTS": (Path(config.SHOTS), days_shots), "LOGS": (Path(config.LOGS), days_logs)}
    files = size = 0
    removed: dict[str, set[str]] = {"SHOTS": set(), "LOGS": set()}
    for key, (root, days) in roots.items():
        for p, sz in _old_files(root, days, now):
            if not dry_run:
                try:
                    p.unlink()
                except OSError as e:
                    log.warning("не удалён %s: %s", p.name, e)
                    continue
            removed[key].add(_norm(p, root))
            files += 1
            size += sz
    if not dry_run and (removed["SHOTS"] or removed["LOGS"]):
        with db.db() as con:
            rows = con.execute("SELECT id, shot_before, shot_after, log_path FROM applications").fetchall()
            for r in rows:
                clear = [col for col, key in _COLUMNS
                         if r[col] and _norm(r[col], roots[key][0]) in removed[key]]
                if clear:
                    con.execute("UPDATE applications SET " + ", ".join(f"{c}=NULL" for c in clear) + " WHERE id=?", (r["id"],))
    return {"files": files, "bytes": size}


def cleanup_from_settings(dry_run: bool = False) -> dict:
    s = config.load_settings()
    return cleanup(int(s.get("retention_days_shots", 30) or 0), int(s.get("retention_days_logs", 30) or 0), dry_run=dry_run)
