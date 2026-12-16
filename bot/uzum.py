"""Клиент внутреннего API кабинета Uzum Seller.

Пути взяты из кода фронтенда seller.uzum.uz (декабрь 2026):
  POST /api/oauth/token                         — вход (grant_type=password)
  GET  /api/seller/shop/                        — магазины аккаунта
  POST /api/seller/product-reviews              — список отзывов (query: page,size; body: фильтр)
  POST /api/seller/product-reviews/reply/create — ответы на отзывы (createReplies)
Официальной документации нет — API может измениться без предупреждения.
"""
import json
import os
import re
import time
from pathlib import Path

import httpx

API = "https://api-seller.uzum.uz/api"
# Публичный client id фронтенда кабинета (b2b-front), не секрет пользователя.
OAUTH_BASIC = os.getenv("UZUM_OAUTH_BASIC", "YjJiLWZyb250OmNsaWVudFNlY3JldA==")
DELAY = float(os.getenv("UZUM_DELAY", "1.5"))
TOKEN_FILE = Path(__file__).resolve().parent.parent / ".token.json"
_cache = {}   # access, refresh, exp — одна сессия на весь процесс, без лишних входов


def _load_cache():
    if not _cache and TOKEN_FILE.exists():
        try:
            _cache.update(json.loads(TOKEN_FILE.read_text()))
        except Exception:
            pass


def _save_cache(data):
    _cache.update({"access": data["access_token"], "refresh": data.get("refresh_token", ""),
                   "exp": time.time() + int(data.get("expires_in", 3600))})
    old = os.umask(0o077)
    try:
        TOKEN_FILE.write_text(json.dumps(_cache))
    finally:
        os.umask(old)


class UzumError(Exception):
    pass


def _why(r):
    """Короткая понятная причина вместо HTML-страницы."""
    t = r.text or ""
    if "Just a moment" in t or "cf-chl" in t or r.headers.get("cf-mitigated") == "challenge":
        return ("защита Uzum (Cloudflare) временно не пускает сервер. "
                "Это проходит со временем — попробуйте /check через несколько часов, не чаще")
    if r.status_code == 429:
        return "слишком много запросов, Uzum временно ограничил доступ — подождите час"
    if r.status_code in (400, 401):
        return "неверный логин или пароль Uzum (проверьте /opt/uzum-bot/.env)"
    if "<html" in t[:300].lower():
        return "Uzum вернул HTML-страницу вместо данных"
    return t[:200]


def _login_name(login: str) -> str:
    login = login.strip()
    if "@" in login:
        return login
    digits = re.sub(r"\D", "", login)
    return "998" + digits if len(digits) == 9 else digits


SETTINGS_FILE = Path(__file__).resolve().parent.parent / ".settings.json"
PAUSE_HOURS = float(os.getenv("CABINET_PAUSE_HOURS", "3"))


def _settings():
    try:
        return json.loads(SETTINGS_FILE.read_text())
    except Exception:
        return {}


def _set(**kw):
    s = _settings()
    s.update(kw)
    SETTINGS_FILE.write_text(json.dumps(s))


def paused_until():
    t = _settings().get("cabinet_pause_until", 0)
    return t if t > time.time() else 0


def _check_block(r):
    """Защита Uzum ответила проверкой — ставим паузу, чтобы не продлевать блокировку новыми запросами."""
    t = r.text or ""
    if r.status_code in (403, 429) and ("Just a moment" in t or "cf-chl" in t
                                        or r.headers.get("cf-mitigated") == "challenge" or r.status_code == 429):
        until = time.time() + PAUSE_HOURS * 3600
        _set(cabinet_pause_until=until)
        raise UzumError(f"защита Uzum закрыла доступ к кабинету — бот сделает паузу до "
                        f"{time.strftime('%H:%M', time.localtime(until))} и не будет туда обращаться")


class Uzum:
    def __init__(self, login=None, password=None):
        until = paused_until()
        if until:
            raise UzumError(f"кабинет на паузе до {time.strftime('%H:%M', time.localtime(until))} "
                            f"(после блокировки защитой Uzum)")
        self.http = httpx.Client(
            base_url=API, timeout=30,
            headers={"Accept": "application/json", "Accept-Language": "ru-RU",
                     "Origin": "https://seller.uzum.uz", "Referer": "https://seller.uzum.uz/"},
        )
        self._creds = (login or os.environ["UZUM_LOGIN"], password or os.environ["UZUM_PASSWORD"])
        self._auth()

    def _token_request(self, form):
        r = self.http.post("/oauth/token", headers={"Authorization": f"Basic {OAUTH_BASIC}"}, data=form)
        _check_block(r)
        if r.status_code >= 400:
            raise UzumError(f"Вход не удался (HTTP {r.status_code}): {_why(r)}")
        data = r.json()
        if "access_token" not in data:
            raise UzumError(f"Вход: неожиданный ответ, поля {sorted(data)}")
        _save_cache(data)

    def _auth(self, force=False):
        """Берёт сохранённый токен; если истёк — обновляет; пароль — только в крайнем случае."""
        _load_cache()
        if force or not _cache.get("access") or _cache.get("exp", 0) < time.time() + 120:
            refreshed = False
            if _cache.get("refresh") and not force:
                try:
                    self._token_request({"grant_type": "refresh_token", "refresh_token": _cache["refresh"]})
                    refreshed = True
                except UzumError as e:
                    if "429" in str(e):
                        raise
            if not refreshed:
                login, password = self._creds
                self._token_request({"grant_type": "password", "username": _login_name(login),
                                     "password": password, "referer": ""})
        self.http.headers["Authorization"] = f"Bearer {_cache['access']}"

    def call(self, method, path, **kw):
        r = self.http.request(method, path, **kw)
        time.sleep(DELAY)
        if r.status_code == 401:          # токен отозван — один повторный вход
            self._auth(force=True)
            r = self.http.request(method, path, **kw)
            time.sleep(DELAY)
        _check_block(r)
        if r.status_code >= 400:
            raise UzumError(f"{method} {path} → {r.status_code}: {_why(r)}")
        return r.json() if r.content else None

    # ------------------------------------------------------------------ магазины

    def shops(self):
        c = _settings().get("shops_cache")
        if c and c.get("at", 0) > time.time() - 24 * 3600 and c.get("items"):
            return c["items"]
        data = self.call("GET", "/seller/shop/")
        items = data if isinstance(data, list) else extract_items(data)
        out = [{"id": s.get("id"), "title": s.get("shopTitle") or s.get("title") or ""} for s in items]
        _set(shops_cache={"at": time.time(), "items": out})
        return out

    # ------------------------------------------------------------------ отзывы

    def list_reviews(self, shop_ids, page=0, size=20):
        body = review_filter(shop_ids)
        return self.call("POST", "/seller/product-reviews",
                         params={"page": page, "size": size}, json=body)

    def unanswered(self, shop_ids, max_pages=2, size=20):
        out = []
        for page in range(max_pages):
            items = extract_items(self.list_reviews(shop_ids, page, size))
            out += [normalize(x) for x in items]
            if len(items) < size:
                break
        return [r for r in out if r["id"] is not None and not r["has_reply"]]

    def recent(self, shop_ids, max_pages=2, size=20):
        """Последние отзывы — и с ответом, и без."""
        out = []
        for page in range(max_pages):
            items = extract_items(self.list_reviews(shop_ids, page, size))
            out += [normalize(x) for x in items]
            if len(items) < size:
                break
        return [r for r in out if r["id"] is not None]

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
    # replyStatus: null — ответа нет; любой статус (на модерации, опубликован…) — ответ уже есть.
    # Отклонённый модерацией ответ считаем отсутствующим, чтобы можно было ответить заново.
    reply_status = str(r.get("replyStatus") or "").upper()
    status = str(first(r, "status") or "").upper()
    has_reply = bool(first(r, "reply", "replies", "sellerReply", "answer", "replyText", "replyContent")) \
        or status in {"REPLIED", "ANSWERED", "HAS_REPLY"} \
        or (reply_status not in ("", "NONE", "NO_REPLY", "NOT_REPLIED") and "REJECT" not in reply_status
            and "DECLIN" not in reply_status)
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
        "date": first(r, "dateCreated", "date"),
        "reply_status": reply_status,
        "reply_text": _reply_text(r),
        "photos": first(r, "product.photos", "photos"),
    }


def _reply_text(r):
    v = first(r, "reply.content", "reply.text", "reply.comment", "reply.message", "replyText", "replyContent",
              "sellerReply.content", "sellerReply.text", "answer.content", "answer.text", "reply")
    if isinstance(v, list):
        v = v[0] if v else ""
    if isinstance(v, dict):
        v = first(v, "content", "text", "comment", "message") or ""
    return str(v or "")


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
