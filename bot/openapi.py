"""Официальный Uzum Seller Open API (ключ из кабинета: «Настройки → API-ключи»).

Только чтение: заказы, продажи, остатки. Ничего в магазине не меняет.
Документация: https://api-seller.uzum.uz/api/seller-openapi/swagger/swagger-ui/webjars/swagger-ui/index.html
"""
import os
import time
from datetime import datetime, timedelta, timezone

import httpx

BASE = "https://api-seller.uzum.uz/api/seller-openapi"
TZ = timezone(timedelta(hours=5))  # Ташкент
STATUS_RU = {
    "CREATED": "новый", "PACKING": "сборка", "PENDING_DELIVERY": "ждёт доставки",
    "DELIVERING": "в доставке", "DELIVERED": "доставлен", "ACCEPTED_AT_DP": "принят в ПВЗ",
    "DELIVERED_TO_CUSTOMER_DELIVERY_POINT": "в пункте выдачи", "COMPLETED": "выполнен",
    "CANCELED": "отменён", "PENDING_CANCELLATION": "отменяется", "RETURNED": "возврат",
}


class OpenApiError(Exception):
    pass


def money(v):
    return f"{int(v or 0):,}".replace(",", " ") + " сум"


class OpenApi:
    def __init__(self):
        key = os.getenv("UZUM_API_KEY", "").strip()
        if not key:
            raise OpenApiError("нет ключа Open API. Добавьте UZUM_API_KEY в /opt/uzum-bot/.env "
                               "(кабинет Uzum → Настройки → API-ключи)")
        self.http = httpx.Client(base_url=BASE, timeout=30,
                                 headers={"Authorization": key, "Accept": "application/json"})
        self._shops = None

    def get(self, path, **params):
        params = {k: (",".join(map(str, v)) if isinstance(v, (list, tuple)) else v)
                  for k, v in params.items() if v is not None}
        r = self.http.get(path, params=params)
        time.sleep(0.5)
        if r.status_code in (401, 403):
            raise OpenApiError("ключ Open API не подходит или отозван (HTTP %s)" % r.status_code)
        if r.status_code >= 400:
            raise OpenApiError(f"{path} → HTTP {r.status_code}: {r.text[:200]}")
        return r.json()

    # ------------------------------------------------------------------ магазины

    def shops(self):
        if self._shops is None:
            data = self.get("/v1/shops")
            items = data if isinstance(data, list) else data.get("payload", [])
            self._shops = [{"id": s.get("id"), "name": s.get("name") or s.get("shopTitle") or ""}
                           for s in items]
        return self._shops

    def shop_ids(self):
        env = os.getenv("UZUM_SHOP_IDS", "").strip()
        return [int(x) for x in env.split(",") if x.strip()] or [s["id"] for s in self.shops()]

    # ------------------------------------------------------------------ заказы FBS/DBS

    def orders(self, status="CREATED", size=50):
        data = self.get("/v2/fbs/orders", shopIds=self.shop_ids(), status=status, page=0, size=size)
        return (data.get("payload") or {}).get("orders") or []

    def orders_count(self, status="CREATED"):
        data = self.get("/v2/fbs/orders/count", shopIds=self.shop_ids(), status=status)
        return int(data.get("payload") or 0)

    # ------------------------------------------------------------------ продажи

    def sales(self, day_from, day_to):
        """Позиции заказов (финансы) за период, все страницы."""
        out, page = [], 0
        while page < 20:
            data = self.get("/v1/finance/orders", shopIds=self.shop_ids(), page=page, size=100,
                            dateFrom=int(day_from.timestamp() * 1000),
                            dateTo=int(day_to.timestamp() * 1000))
            items = data.get("orderItems") or (data.get("payload") or {}).get("orderItems") or []
            out += items
            if len(items) < 100:
                break
            page += 1
        lo, hi = day_from.timestamp() * 1000, day_to.timestamp() * 1000
        return [i for i in out if not i.get("date") or lo <= i["date"] <= hi]

    # ------------------------------------------------------------------ остатки FBS

    def stocks(self):
        out, cursor = [], 0
        for _ in range(50):
            data = self.get("/v3/fbs/sku/stocks", skuIdFrom=cursor, size=100)
            items = (data.get("payload") or {}).get("skuAmountList") or []
            out += items
            if len(items) < 100:
                break
            cursor = max(i.get("skuId", 0) for i in items)
        return out


# ---------------------------------------------------------------------- тексты для Telegram

def fmt_order(o):
    items = o.get("orderItems") or []
    names = "; ".join(f"{i.get('productTitle') or i.get('skuTitle') or 'товар'} × {i.get('amount', 1)}"
                      for i in items[:5])
    until = o.get("acceptUntil")
    until_txt = ""
    if until:
        try:
            until_txt = "\n⏰ Принять до: " + datetime.fromisoformat(until.replace("Z", "+00:00")) \
                .astimezone(TZ).strftime("%d.%m %H:%M")
        except ValueError:
            until_txt = f"\n⏰ Принять до: {until}"
    return (f"🛒 Заказ #{o.get('id')} · {o.get('scheme', '')} · {STATUS_RU.get(o.get('status'), o.get('status'))}\n"
            f"{names}\n💰 {money(o.get('price'))}{until_txt}")


def today_range(days_back=0):
    now = datetime.now(TZ)
    start = (now - timedelta(days=days_back)).replace(hour=0, minute=0, second=0, microsecond=0)
    end = now if days_back == 0 else start + timedelta(days=1) - timedelta(milliseconds=1)
    return start, end


def sales_report(api, days_back=0):
    start, end = today_range(days_back)
    items = api.sales(start, end)
    active = [i for i in items if i.get("status") != "CANCELED"]
    qty = sum(int(i.get("amount") or 0) for i in active)
    revenue = sum(int(i.get("sellerPrice") or 0) * int(i.get("amount") or 1) for i in active)
    profit = sum(int(i.get("sellerProfit") or 0) for i in active)
    canceled = len(items) - len(active)
    top = {}
    for i in active:
        t = i.get("productTitle") or i.get("skuTitle") or "товар"
        top[t] = top.get(t, 0) + int(i.get("amount") or 0)
    top_txt = "\n".join(f"• {t[:50]} — {n} шт." for t, n in sorted(top.items(), key=lambda x: -x[1])[:5])
    day = "Сегодня" if days_back == 0 else start.strftime("%d.%m")
    return (f"📊 {day}: продано {qty} шт. на {money(revenue)}\n"
            f"Ваша прибыль после комиссии: {money(profit)}\nОтмен: {canceled}"
            + (f"\n\nТоп товаров:\n{top_txt}" if top_txt else ""))


def stocks_report(api, low=3):
    items = api.stocks()
    fbs = [i for i in items if i.get("fbsLinked") or i.get("dbsLinked") or i.get("fbsAllowed")]
    items = fbs or items
    empty = [i for i in items if int(i.get("amount") or 0) == 0]
    few = [i for i in items if 0 < int(i.get("amount") or 0) <= low]
    line = lambda i: f"• {(i.get('productTitle') or i.get('skuTitle') or '')[:45]} ({i.get('sellerSkuCode') or i.get('skuId')}) — {i.get('amount')} шт."
    parts = [f"📦 Остатки FBS: {len(items)} SKU"]
    if empty:
        parts.append(f"\n❌ Закончились ({len(empty)}):\n" + "\n".join(map(line, empty[:15])))
    if few:
        parts.append(f"\n⚠️ Мало, ≤{low} шт. ({len(few)}):\n" + "\n".join(map(line, few[:15])))
    if not empty and not few:
        parts.append("Всё в наличии, критичных остатков нет.")
    return "\n".join(parts)
