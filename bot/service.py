"""Постоянно работающий сервис на VPS.

Слушает Telegram (кнопки, ответы, команды) и каждые CHECK_MINUTES проверяет новые отзывы.
"""
import json
import os
import time
import traceback
from datetime import datetime
from pathlib import Path

from bot import tg
from bot.handlers import handle

CHECK_MINUTES = int(os.getenv("CHECK_MINUTES", "30"))
status = {"last_check": None, "last_result": "ещё не проверялось", "errors_in_row": 0}
SETTINGS = Path(__file__).resolve().parent.parent / ".settings.json"


def auto_enabled():
    try:
        return bool(json.loads(SETTINGS.read_text()).get("auto", False))
    except Exception:
        return False   # по умолчанию бот сам в Uzum не заходит


def set_auto(on):
    SETTINGS.write_text(json.dumps({"auto": on}))


def check():
    import run
    try:
        result = run.run()
        status["last_result"] = result
        status["errors_in_row"] = 0
    except Exception as e:
        status["errors_in_row"] += 1
        status["last_result"] = f"ошибка: {e}"
        print("check error:", e, flush=True)
        traceback.print_exc()
        if status["errors_in_row"] in (1, 5, 20):   # не спамим одной и той же ошибкой
            tg.notify(f"⚠️ Проверка отзывов не удалась: {e}")
    status["last_check"] = datetime.now().strftime("%d.%m %H:%M")


def show_status():
    mode = (f"автопроверка ВКЛ, каждые {CHECK_MINUTES} мин." if auto_enabled()
            else "автопроверка ВЫКЛ — захожу в Uzum только по /check")
    tg.notify(f"Последняя проверка: {status['last_check'] or '—'}\n"
              f"Результат: {status['last_result']}\nРежим: {mode}")


def auto_on():
    set_auto(True)
    tg.notify(f"▶️ Автопроверка включена: каждые {CHECK_MINUTES} мин. Выключить: /auto_off")


def auto_off():
    set_auto(False)
    tg.notify("⏸ Автопроверка выключена. В Uzum захожу только по команде /check. Включить: /auto_on")


def manual_check():
    tg.notify("Проверяю отзывы…")
    check()
    show_status()


def chat_probe():
    tg.notify("Ищу адреса чатов (только чтение, ~30 сек)…")
    try:
        from bot.chatprobe import run_probe
        run_probe()
    except Exception as e:
        tg.notify(f"⚠️ Поиск чатов: {e}")


def main():
    commands = {"/check": manual_check, "/status": show_status, "/chatprobe": chat_probe,
                "/auto_on": auto_on, "/auto_off": auto_off}
    try:   # меню команд у кнопки «/» в Telegram
        tg.api("setMyCommands", commands=[
            {"command": "check", "description": "Проверить отзывы сейчас"},
            {"command": "status", "description": "Последняя проверка и режим"},
            {"command": "auto_on", "description": "Включить автопроверку (каждые 30 мин)"},
            {"command": "auto_off", "description": "Выключить автопроверку"},
            {"command": "chatprobe", "description": "Поиск адресов чатов (только чтение)"},
        ])
    except Exception as e:
        print("setMyCommands:", e, flush=True)
    try:
        tg.api("deleteWebhook")          # используем опрос, а не webhook
    except Exception as e:
        print("deleteWebhook:", e, flush=True)
    mode = "автопроверка ВКЛ" if auto_enabled() else "автопроверка ВЫКЛ, в Uzum захожу только по /check"
    tg.notify(f"🟢 Бот отзывов Uzum запущен ({mode}).\n"
              "/check — проверить сейчас\n/status — состояние\n/auto_on, /auto_off — автопроверка")
    offset = None
    next_check = time.time() + CHECK_MINUTES * 60   # при запуске сам не заходит
    while True:
        if time.time() >= next_check:
            if auto_enabled():
                check()
            next_check = time.time() + CHECK_MINUTES * 60
        try:
            wait = max(1, min(50, int(next_check - time.time())))
            params = {"timeout": wait, "allowed_updates": ["message", "callback_query"]}
            if offset:
                params["offset"] = offset
            for upd in tg.api("getUpdates", **params):
                offset = upd["update_id"] + 1
                try:
                    handle(upd, commands)
                except Exception as e:
                    print("handle error:", e, flush=True)
        except Exception as e:
            print("poll error:", e, flush=True)
            time.sleep(10)


if __name__ == "__main__":
    main()
