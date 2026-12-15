"""Проверка API чатов кабинета (найдено в модуле uz-chats.js кабинета seller.uzum.uz).
Только чтение: список и один чат + пробное подключение к WebSocket без отправки сообщений.
В отчёт идут коды, количества и названия полей — без текста переписки."""
import json
import os
import time

import httpx

from bot import tg
from bot.uzum import Uzum

BASE = "https://api.uzum.uz/api/chat/v1/chats"
WS_URL = os.getenv("CHAT_WS_URL", "wss://api.uzum.uz/api/chat/ws")


def _shape(data, depth=0):
    if isinstance(data, dict):
        return {k: _shape(v, depth + 1) for k, v in list(data.items())[:25]} if depth < 4 else "{…}"
    if isinstance(data, list):
        return [f"{len(data)} шт.", _shape(data[0], depth + 1)] if data and depth < 4 else f"{len(data)} шт."
    if isinstance(data, (int, float, bool)) or data is None:
        return data if not isinstance(data, str) else "str"
    return "str"


def _ws_check(token):
    try:
        import websocket
    except ImportError:
        return "нет библиотеки websocket-client (обновите бота: install.sh)"
    try:
        ws = websocket.create_connection(f"{WS_URL}?access_token={token}", timeout=15,
                                         header=["Origin: https://seller.uzum.uz"])
        ws.send("CONNECT\naccept-version:1.2,1.1\nheart-beat:0,0\n\n\x00")
        frame = ws.recv()
        ws.send("DISCONNECT\n\n\x00")
        ws.close()
        return "подключено ✅ (" + frame.split("\n", 1)[0] + ")"
    except Exception as e:
        return f"ошибка: {type(e).__name__}: {str(e)[:150]}"


def run_probe():
    uz = Uzum()
    token = uz.http.headers["Authorization"].split(" ", 1)[1]
    shop = uz.shops()[0]["id"]
    rep, first_id = [], None
    with httpx.Client(timeout=20, headers={"Authorization": f"Bearer {token}", "Accept": "application/json",
                                           "Origin": "https://seller.uzum.uz",
                                           "Referer": "https://seller.uzum.uz/"}) as h:
        for name, params in [("без ответа", {"onlyUnanswered": "true"}), ("все открытые", {"allNotResolved": "true"}),
                             ("непрочитанные", {"onlyUnread": "true"})]:
            r = h.get(f"{BASE}/getUserSellersChats", params={"page": 0, "size": 20, "shopId": shop, **params})
            try:
                j = r.json()
                items = j.get("data") if isinstance(j, dict) else None
                n = len(items) if isinstance(items, list) else "?"
                rep.append(f"{r.status_code} {name}: {n} чатов")
                if isinstance(items, list) and items and first_id is None:
                    first_id = items[0].get("id") or items[0].get("chatId")
                    rep.append("Поля списка:\n" + json.dumps(_shape(j), ensure_ascii=False)[:1500])
            except Exception:
                rep.append(f"{r.status_code} {name}: {r.text[:150]}")
            time.sleep(1.2)
        r = h.get(f"{BASE}/getSellerChatsCounter")
        rep.append(f"{r.status_code} счётчики: {r.text[:200]}")
        if first_id:
            time.sleep(1.2)
            r = h.get(f"{BASE}/{first_id}")
            try:
                rep.append(f"{r.status_code} один чат, поля:\n" + json.dumps(_shape(r.json()), ensure_ascii=False)[:1800])
            except Exception:
                rep.append(f"{r.status_code} один чат: {r.text[:150]}")
    rep.append(f"WebSocket {WS_URL}: {_ws_check(token)}")
    for chunk in ["\n\n".join(rep)[i:i + 3900] for i in range(0, len("\n\n".join(rep)), 3900)]:
        tg.notify("🔎 Чаты, шаг 3\n\n" + chunk)
