#!/usr/bin/env python3
"""Проверка отзывов (вызывается сервисом bot/service.py).

  python run.py          — обычный прогон: новые отзывы → ответ ИИ → отправка или Telegram
  python run.py probe    — проверка доступа и формата API (ничего не отправляет покупателям)
"""
import json
import os
import sys
from pathlib import Path

from bot import tg
from bot.ai import write_reply
from bot.uzum import Uzum, extract_items, normalize, rating_int

STATE = Path(__file__).with_name("state.json")
AUTO_SEND = os.getenv("AUTO_SEND", "false").lower() == "true"   # пока false — всё идёт в Telegram
AUTO_MIN = int(os.getenv("AUTO_SEND_MIN_RATING", "4"))
MAX_PER_RUN = int(os.getenv("MAX_PER_RUN", "20"))


def load_state():
    return json.loads(STATE.read_text()) if STATE.exists() else {"handled": []}


def save_state(s):
    s["handled"] = s["handled"][-5000:]
    STATE.write_text(json.dumps(s, ensure_ascii=False, indent=0))


def shop_ids(uz):
    env = os.getenv("UZUM_SHOP_IDS", "").strip()
    shops = uz.shops()
    ids = [int(x) for x in env.split(",") if x.strip()] or [s["id"] for s in shops]
    title = next((s["title"] for s in shops if s["id"] in ids and s["title"]), "наш магазин")
    return ids, title, shops


def probe():
    uz = Uzum()
    print("✓ Вход в Uzum выполнен")
    ids, title, shops = shop_ids(uz)
    print(f"✓ Магазины: {shops}")
    data = uz.list_reviews(ids, 0, 5)
    items = extract_items(data)
    print(f"✓ Отзывы: ответ получен, ключи верхнего уровня: "
          f"{list(data) if isinstance(data, dict) else type(data).__name__}, отзывов на странице: {len(items)}")
    if items:
        print("Первый отзыв (сырой):", json.dumps(items[0], ensure_ascii=False)[:2500])
        print("Первый отзыв (разобранный):", normalize(items[0]))
    else:
        print("Сырой ответ:", json.dumps(data, ensure_ascii=False)[:2500])
    tg.notify(f"✅ Проверка пройдена: вход в Uzum работает, магазинов {len(shops)}, "
              f"отзывов на первой странице {len(items)}.")
    print("✓ Telegram: тестовое сообщение отправлено")


def run():
    state = load_state()
    handled = set(map(str, state["handled"]))
    uz = Uzum()
    ids, title, _ = shop_ids(uz)
    reviews = [r for r in uz.unanswered(ids) if str(r["id"]) not in handled][:MAX_PER_RUN]
    print(f"Новых неотвеченных отзывов: {len(reviews)}")
    sent = drafted = 0
    for rv in reviews:
        try:
            text = write_reply(rv, shop=title)
            if AUTO_SEND and rating_int(rv["rating"]) >= AUTO_MIN:
                uz.reply(rv["id"], text)
                sent += 1
            else:
                tg.send_draft(rv, text)
                drafted += 1
        except Exception as e:
            print(f"#{rv['id']}: ошибка — {e}")
            if "429" in str(e):
                break
            continue
        state["handled"].append(str(rv["id"]))
        save_state(state)
    result = f"новых отзывов {len(reviews)}, отправлено автоматически {sent}, в Telegram {drafted}"
    print(result)
    return result


if __name__ == "__main__":
    try:
        probe() if sys.argv[1:] == ["probe"] else run()
    except Exception as e:
        print(f"ОШИБКА: {e}")
        try:
            tg.notify(f"⚠️ Бот отзывов Uzum: {e}")
        except Exception:
            pass
        sys.exit(1)
