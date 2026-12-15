"""Клиент внутреннего API кабинета Uzum Seller.

Пути взяты из кода фронтенда seller.uzum.uz (декабрь 2026):
  POST /api/oauth/token                         — вход (grant_type=password)
  GET  /api/seller/shop/                        — магазины аккаунта
  POST /api/seller/product-reviews              — список отзывов (query: page,size; body: фильтр)
  POST /api/seller/product-reviews/reply/create — ответы на отзывы (createReplies)
Официальной документации нет — API может измениться без предупреждения.
"""
import os
import re
import time

import httpx

API = "https://api-seller.uzum.uz/api"
# Публичный client id фронтенда кабинета (b2b-front), не секрет пользователя.
OAUTH_BASIC = os.getenv("UZUM_OAUTH_BASIC", "YjJiLWZyb250OmNsaWVudFNlY3JldA==")
DELAY = float(os.getenv("UZUM_DELAY", "1.5"))


class UzumError(Exception):
    pass


def _login_name(login: str) -> str:
    login = login.strip()
    if "@" in login:
        return login
    digits = re.sub(r"\D", "", login)
    return "998" + digits if len(digits) == 9 else digits


class Uzum:
    def __init__(self, login=None, password=None):
        self.http = httpx.Client(
            base_url=API, timeout=30,
            headers={"Accept": "application/json", "Accept-Language": "ru-RU",
                     "Origin": "https://seller.uzum.uz", "Referer": "https://seller.uzum.uz/"},
        )
        self._login(login or os.environ["UZUM_LOGIN"], password or os.environ["UZUM_PASSWORD"])

    def _login(self, login, password):
        r = self.http.post("/oauth/token", headers={"Authorization": f"Basic {OAUTH_BASIC}"},
                           data={"grant_type": "password", "username": _login_name(login),
                                 "password": password, "referer": ""})
        if r.status_code >= 400:
            raise UzumError(f"Вход не удался: HTTP {r.status_code} {r.text[:300]}")
        data = r.json()
        if "access_token" not in data:
            raise UzumError(f"Вход: неожиданный ответ, поля {sorted(data)}")
        self.http.headers["Authorization"] = f"Bearer {data['access_token']}"

    def call(self, method, path, **kw):
        r = self.http.request(method, path, **kw)
        time.sleep(DELAY)
        if r.status_code == 429:
            raise UzumError("429: Uzum временно ограничил запросы")
        if r.status_code >= 400:
            raise UzumError(f"{method} {path} → {r.status_code}: {r.text[:600]}")
        return r.json() if r.content else None

    # ------------------------------------------------------------------ магазины

    def shops(self):
        data = self.call("GET", "/seller/shop/")
        items = data if isinstance(data, list) else extract_items(data)
        return [{"id": s.get("id"), "title": s.get("shopTitle") or s.get("title") or ""} for s in items]

    # ------------------------------------------------------------------ отзывы

    def list_reviews(self, shop_ids, page=0, size=20):
        body = review_filter(shop_ids)
        return self.call("POST", "/seller/product-reviews",
                         params={"page": page, "size": size}, json=body)

    def unanswered(self, shop_ids, max_pages=5, size=20):
        out = []
        for page in range(max_pages):
            items = extract_items(self.list_reviews(shop_ids, page, size))
            out += [normalize(x) for x in items]
            if len(items) < size:
                break
        return [r for r in out if r["id"] is not None and not r["has_reply"]]

    def reply(self, review_id, text):
        rid = int(review_id) if str(review_id).isdigit() else review_id
        return self.call("POST", "/seller/product-reviews/reply/create",
                         json=reply_body(rid, text))


# Формат тел запросов. Меняется здесь, если Uzum ответит 400 с другим полем.
def review_filter(shop_ids):
    return {"shopIds": shop_ids}


def reply_body(review_id, text):
    return [{"reviewId": review_id, "content": text}]


# ---------------------------------------------------------------------- разбор

LIST_KEYS = ("payload", "content", "items", "reviews", "data", "list", "result")


def extract_items(data, depth=0):
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and depth < 4:
        for k in LIST_KEYS:
            if k in data:
                found = extract_items(data[k], depth + 1)
                if found:
                    return found
    return []


def first(d, *keys):
    for key in keys:
        cur = d
        for part in key.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
            if cur is None:
                break
        if cur not in (None, "", [], {}):
            return cur
    return None


def normalize(r):
    status = str(first(r, "status", "replyStatus") or "").upper()
    has_reply = bool(first(r, "reply", "replies", "sellerReply", "answer")) \
        or status in {"REPLIED", "ANSWERED", "HAS_REPLY"}
    return {
        "id": first(r, "reviewId", "id"),
        "rating": first(r, "rating", "productRating", "grade", "stars"),
        "content": first(r, "content", "comment", "text") or "",
        "pros": first(r, "pros", "advantages") or "",
        "cons": first(r, "cons", "disadvantages") or "",
        "product": first(r, "product.productTitle", "product.title", "productTitle",
                         "product.name", "skuTitle") or "",
        "characteristics": _chars(first(r, "characteristics", "sku.characteristics")),
        "customer": first(r, "customerName", "customer.name", "authorName", "author") or "",
        "has_reply": has_reply,
    }


def _chars(c):
    if isinstance(c, list):
        return ", ".join(str(x.get("characteristicValue") or x.get("characteristic") or "")
                         if isinstance(x, dict) else str(x) for x in c).strip(", ")
    return c or ""


def rating_int(x):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return 0
