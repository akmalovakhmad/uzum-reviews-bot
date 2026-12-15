"""Постоянно работающий сервис на VPS.

Слушает Telegram (кнопки, ответы, команды) и каждые CHECK_MINUTES проверяет новые отзывы.
"""
import os
import time
import traceback
from datetime import datetime

from bot import tg
from bot.handlers import handle

CHECK_MINUTES = int(os.getenv("CHECK_MINUTES", "30"))
status = {"last_check": None, "last_result": "ещё не проверялось", "errors_in_row": 0}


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
    tg.notify(f"Последняя проверка: {status['last_check'] or '—'}\n"
              f"Результат: {status['last_result']}\nПроверяю каждые {CHECK_MINUTES} мин.")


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
    commands = {"/check": manual_check, "/status": show_status, "/chatprobe": chat_probe}
    try:
        tg.api("deleteWebhook")          # используем опрос, а не webhook
    except Exception as e:
        print("deleteWebhook:", e, flush=True)
    tg.notify(f"🟢 Бот отзывов Uzum запущен. Проверяю отзывы каждые {CHECK_MINUTES} мин.\n"
              "/check — проверить сейчас, /status — состояние")
    offset, next_check = None, 0.0
    while True:
        if time.time() >= next_check:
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
