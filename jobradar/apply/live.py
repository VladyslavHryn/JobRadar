"""Окна браузера, которые открыты прямо сейчас: на каком шаге форма и чьё сейчас управление.
пользователь может забрать окно кнопкой в самом окне или в панели: программа сразу перестаёт трогать страницу и только ждёт отправку."""
from __future__ import annotations

import logging
import threading

log = logging.getLogger("jobradar.live")
LIVE: dict[int, "Window"] = {}

_BANNER = """([text, mine]) => {
  const root = document.documentElement;
  let host = document.getElementById('jr-banner');
  if (!host) {
    host = document.createElement('div');
    host.id = 'jr-banner';
    host.style.cssText = 'position:fixed;left:16px;bottom:16px;z-index:2147483647';
    const sh = host.attachShadow({mode: 'closed'});
    sh.innerHTML = `<div style="font:14px/1.4 'Segoe UI',sans-serif;background:#111315;color:#e9eaeb;border:1px solid #4f7cff;border-radius:8px;padding:12px 14px;max-width:340px;box-shadow:0 6px 24px #0006">
      <div id="t"></div><button id="b" style="font:inherit;margin-top:8px;padding:6px 12px;border:0;border-radius:6px;background:#4f7cff;color:#fff;cursor:pointer">Взять управление</button></div>`;
    sh.getElementById('b').onclick = e => { e.preventDefault(); e.stopPropagation(); root.dataset.jrTaken = '1'; host.jrSet('Секунду, отпускаю окно…', true); };
    host.jrSet = (t, m) => { sh.getElementById('t').textContent = t; sh.getElementById('b').style.display = m ? 'none' : ''; };
    root.appendChild(host);
  }
  host.jrSet(text, mine);
}"""


class Window:
    def __init__(self, job: dict):
        self.id, self.company, self.title = job["id"], job.get("company") or "", job.get("title") or ""
        self.stage, self.visible, self.mine = "Открываю анкету", False, False  # mine: сейчас действует пользователь
        self.take, self.front = threading.Event(), threading.Event()
        self.page = None

    def attach(self, page, visible: bool) -> None:
        self.page, self.visible = page, visible

    def show(self, stage: str, mine: bool = False) -> None:
        self.stage, self.mine = stage, mine
        if self.visible and self.page:
            try:
                self.page.evaluate(_BANNER, [stage, mine])
            except Exception:
                pass  # страница перезагружается: подпись вернётся на следующем шаге

    def taken(self) -> bool:
        """Забрал ли пользователь окно. Вызывать перед каждым действием на странице, только из потока этого браузера."""
        if self.visible and self.page:
            try:
                if not self.take.is_set() and self.page.evaluate("() => document.documentElement.dataset.jrTaken === '1'"):
                    self.take.set()
            except Exception:
                pass
            if self.front.is_set():
                self.front.clear()
                self.raise_window()
        return self.take.is_set()

    def raise_window(self) -> None:
        """Вынести окно поверх остальных: свернуть и развернуть."""
        try:
            cdp = self.page.context.new_cdp_session(self.page)
            wid = cdp.send("Browser.getWindowForTarget")["windowId"]
            cdp.send("Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": "minimized"}})
            cdp.send("Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": "normal"}})
            self.page.bring_to_front()
            cdp.detach()
        except Exception as e:
            log.info("окно не поднялось: %s", str(e)[:120])


def snapshot() -> list[dict]:
    return [{"id": w.id, "company": w.company, "title": w.title, "stage": w.stage, "visible": w.visible, "mine": w.mine} for w in list(LIVE.values())]


def request(job_id: int, action: str) -> bool:
    """Кнопки панели: take забрать управление, front показать окно."""
    w = LIVE.get(int(job_id))
    if not w or not w.visible:
        return False
    w.front.set()
    if action == "take":
        w.take.set()
    return True
