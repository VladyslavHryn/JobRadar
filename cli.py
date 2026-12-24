"""JobRadar.

python cli.py serve                 панель http://127.0.0.1:8765
python cli.py daily                 один прогон для планировщика (отправляет, только если это включено в профиле)
python cli.py fill ID [--headed] [--test]   заполнить одну анкету без отправки (--test: выдуманный кандидат)
python cli.py telegram-setup        найти chat_id после /start боту и дописать его в .env
python cli.py export                все отклики в xlsx
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys

for _name in ("stdout", "stderr"):
    if getattr(sys, _name) is None:  # pythonw из планировщика: консоли нет, писать некуда
        setattr(sys, _name, open(os.devnull, "w", encoding="utf-8"))
    else:
        getattr(sys, _name).reconfigure(encoding="utf-8")


def daily() -> None:
    """Если панель открыта, прогон делает она: один браузер и одна база без гонок."""
    import urllib.request
    from jobradar.config import DATA, load_settings
    try:  # порт и токен панель пишет в data/serve.lock при старте
        lock = json.loads((DATA / "serve.lock").read_text(encoding="utf-8"))
        urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{int(lock['port'])}/api/daily", data=b"{}",
            headers={"Content-Type": "application/json", "X-JR-Token": lock["token"]}), timeout=5).read()
        print("панель запущена: прогон поставлен в её очередь")
        return
    except (OSError, ValueError, KeyError):
        pass
    from jobradar.pipeline import run
    print(json.dumps(run(print, apply=bool(load_settings().get("autoapply_after_search") or load_settings().get("autopilot")), scheduled=True), ensure_ascii=False, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser(description="JobRadar")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sv = sub.add_parser("serve")
    sv.add_argument("--no-browser", action="store_true")
    sv.add_argument("--port", type=int, default=8765)
    f = sub.add_parser("fill")
    f.add_argument("id", type=int)
    f.add_argument("--headed", action="store_true")
    f.add_argument("--test", action="store_true")
    for name in ("daily", "export", "telegram-setup"):
        sub.add_parser(name)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    from jobradar import db
    from jobradar.config import import_files
    db.init()
    import_files()
    if args.cmd == "serve":
        from jobradar.web import serve
        serve(not args.no_browser, args.port)
    elif args.cmd == "daily":
        daily()
    elif args.cmd == "fill":
        from jobradar.apply import apply_job
        with db.db() as con:
            job = db.get_job(con, args.id)
        print(json.dumps(apply_job(job, mode="fill", headed=args.headed or None, test_profile=args.test),
                         ensure_ascii=False, indent=1))
    elif args.cmd == "telegram-setup":
        # токен читается из .env внутри процесса и никуда не печатается
        import os
        import urllib.request
        from jobradar.config import ENV_PATH, load_env
        from jobradar.telegram import telegram
        load_env()
        token = os.environ.get("TELEGRAM_BOT_TOKEN")
        if not token:
            print("В .env нет TELEGRAM_BOT_TOKEN. Впиши токен от @BotFather и запусти снова.")
            return
        upd = json.load(urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getUpdates", timeout=15))
        chats = [u["message"]["chat"] for u in upd.get("result", []) if "message" in u]
        if not chats:
            print("Бот пока не получил сообщений. Напиши своему боту /start в Telegram и запусти команду снова.")
            return
        chat = chats[-1]
        if os.environ.get("TELEGRAM_CHAT_ID") != str(chat["id"]):
            text = ENV_PATH.read_text(encoding="utf-8") if ENV_PATH.exists() else ""
            lines = [l for l in text.splitlines() if not l.startswith("TELEGRAM_CHAT_ID=")]
            lines.append(f"TELEGRAM_CHAT_ID={chat['id']}")
            ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
            os.environ["TELEGRAM_CHAT_ID"] = str(chat["id"])
        who = chat.get("username") or chat.get("first_name") or "чат"
        ok = telegram("JobRadar подключён. Команды: /go, /stop, /ask, /todo, /status.")
        print(f"chat_id для {who} записан в .env. Тестовое сообщение: {'отправлено' if ok else 'не ушло'}."
              " Теперь включи Telegram в разделе «Профиль».")
    elif args.cmd == "export":
        from jobradar.xlsx import export
        print(export())


if __name__ == "__main__":
    main()
