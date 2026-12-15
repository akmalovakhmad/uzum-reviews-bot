"""Поиск API чатов кабинета: только GET-запросы, ничего не отправляет покупателям.
В отчёт идут коды ответов, количество элементов и названия полей — без текста переписки."""
import json
import time

import httpx

from bot import tg
from bot.uzum import Uzum

BASE = "https://api.uzum.uz/api/chat/v1"


def _shape(data, depth=0):
    if isinstance(data, dict):
        return {k: _shape(v, depth + 1) for k, v in list(data.items())[:15]} if depth < 3 else "{…}"
    if isinstance(data, list):
        return [f"{len(data)} шт.", _shape(data[0], depth + 1)] if data and depth < 3 else f"{len(data)} шт."
    return type(data).__name__


def _count(data):
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        for k in ("data", "payload", "content", "items", "chats", "list"):
            if k in data:
                c = _count(data[k])
                if c is not None:
                    return c
    return None


def run_probe():
    uz = Uzum()
    auth = uz.http.headers["Authorization"]
    shop = uz.shops()[0]["id"]
    q = [
        ("", {}), ("", {"shopId": shop}), ("", {"shopIds": shop}), ("", {"sellerId": shop}),
        ("", {"type": "SELLER"}), ("", {"role": "SELLER"}), ("", {"status": "OPEN"}),
        ("", {"page": 0, "size": 20, "shopId": shop}), ("", {"limit": 20, "offset": 0}),
        ("/seller", {}), ("/seller", {"shopId": shop}), (f"/shops/{shop}", {}), (f"/shop/{shop}", {}),
        ("/unread", {}), ("/count", {}), ("/unread/count", {}),
    ]
    lines, found = [], []
    with httpx.Client(timeout=20, headers={"Authorization": auth, "Accept": "application/json",
                                           "Origin": "https://seller.uzum.uz",
                                           "Referer": "https://seller.uzum.uz/"}) as h:
        for sub, params in q:
            url = BASE + "/chats" + sub
            try:
                r = h.get(url, params=params)
                n, shape = None, ""
                if "json" in r.headers.get("content-type", ""):
                    j = r.json()
                    n = _count(j)
                    if n:
                        shape = json.dumps(_shape(j), ensure_ascii=False)[:900]
                label = ("/chats" + sub) + ("?" + "&".join(f"{k}={v}" for k, v in params.items()) if params else "")
                lines.append(f"{r.status_code} {label} → {n if n is not None else '-'}")
                if n:
                    found.append(f"{label}\n{shape}")
                elif r.status_code in (400, 405):
                    found.append(f"{label} → {r.status_code}: {r.text[:200]}")
            except Exception as e:
                lines.append(f"ERR /chats{sub}: {type(e).__name__}")
            time.sleep(1.2)
    tg.notify("🔎 Чаты, шаг 2 (код · запрос → сколько чатов):\n" + "\n".join(lines))
    tg.notify("Найдено:\n\n" + ("\n\n".join(found) if found else "все списки пустые"))
