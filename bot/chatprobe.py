"""Поиск адресов API чатов кабинета: только GET-запросы, ничего не отправляет покупателям.
Результат (коды ответов и названия полей, без текста переписки) приходит в Telegram."""
import json
import time

import httpx

from bot import tg
from bot.uzum import Uzum

CANDIDATES = [
    ("https://api-seller.uzum.uz/api", p) for p in (
        "/seller/chat", "/seller/chats", "/seller/chat/list", "/seller/chat/rooms",
        "/seller/chats/list", "/seller/chat/dialogs", "/seller/communication/chats",
        "/seller/chat/v1/chats", "/seller/shop/{shop}/chats", "/seller/shop/{shop}/chat",
    )
] + [
    ("https://api.uzum.uz/api", p) for p in (
        "/chat", "/chat/chats", "/chat/rooms", "/chat/list", "/chat/dialogs",
        "/chat/seller/chats", "/chat/seller/rooms", "/chat/v1/chats", "/chat/v2/chats",
        "/chats",
    )
]


def _shape(data, depth=0):
    if isinstance(data, dict):
        inner = {k: _shape(v, depth + 1) for k, v in list(data.items())[:12]} if depth < 2 else "{…}"
        return inner
    if isinstance(data, list):
        return [f"{len(data)} шт.", _shape(data[0], depth + 1)] if data and depth < 2 else f"{len(data)} шт."
    return type(data).__name__


def run_probe():
    uz = Uzum()
    auth = uz.http.headers["Authorization"]
    shop = uz.shops()[0]["id"]
    lines, found = [], []
    with httpx.Client(timeout=20, headers={"Authorization": auth, "Accept": "application/json",
                                           "Origin": "https://seller.uzum.uz",
                                           "Referer": "https://seller.uzum.uz/"}) as h:
        for host, path in CANDIDATES:
            url = host + path.replace("{shop}", str(shop))
            try:
                r = h.get(url, params={"page": 0, "size": 5})
                code = r.status_code
                ctype = r.headers.get("content-type", "")
                lines.append(f"{code} {url.replace('https://', '')}")
                if code < 400 and "json" in ctype:
                    found.append(f"{url}\n{json.dumps(_shape(r.json()), ensure_ascii=False)[:700]}")
                elif code in (400, 405, 415):
                    found.append(f"{url} → {code}: {r.text[:200]}")
            except Exception as e:
                lines.append(f"ERR {url.replace('https://', '')}: {type(e).__name__}")
            time.sleep(1.2)
    tg.notify("🔎 Поиск API чатов:\n" + "\n".join(lines))
    tg.notify("Найдено:\n\n" + ("\n\n".join(found) if found else "ничего подходящего"))
