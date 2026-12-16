"""Официальный Uzum Seller Open API (ключ из кабинета: «Настройки → API-ключи»).

Только чтение: заказы, продажи, остатки. Ничего в магазине не меняет.
Документация: https://api-seller.uzum.uz/api/seller-openapi/swagger/swagger-ui/webjars/swagger-ui/index.html
"""
import html
import re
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


def to_dt(v):
    """Дата из ответа Uzum в любом виде: миллисекунды, секунды или ISO-строка → datetime (Ташкент) или None."""
    if v in (None, "", 0):
        return None
    try:
        if isinstance(v, (int, float)) or (isinstance(v, str) and v.strip().lstrip("-").isdigit()):
            n = float(v)
            return datetime.fromtimestamp(n / 1000 if n > 1e11 else n, TZ)
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).astimezone(TZ)
    except (ValueError, OSError, OverflowError):
        return None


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

    def get(self, path, _repeat=False, **params):
        if _repeat:   # shopIds=1&shopIds=2 вместо shopIds=1,2
            params = {k: ([str(x) for x in v] if isinstance(v, (list, tuple)) else v)
                      for k, v in params.items() if v is not None}
        else:
            params = {k: (",".join(map(str, v)) if isinstance(v, (list, tuple)) else v)
                      for k, v in params.items() if v is not None}
        r = self.http.get(path, params=params)
        self.last_raw = f"{r.request.url}\nHTTP {r.status_code}\n{r.text[:1500]}"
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

    @staticmethod
    def _order_list(data):
        """Список заказов из ответа любой формы."""
        if isinstance(data, list):
            return data
        if not isinstance(data, dict):
            return []
        for key in ("payload", "data", "result"):
            v = data.get(key)
            if isinstance(v, list):
                return v
            if isinstance(v, dict):
                for k2 in ("orders", "content", "items", "orderList", "list"):
                    if isinstance(v.get(k2), list):
                        return v[k2]
        for k2 in ("orders", "content", "items", "orderList"):
            if isinstance(data.get(k2), list):
                return data[k2]
        return []

    def orders(self, status="CREATED", size=50):
        ids = self.shop_ids()
        data = self.get("/v2/fbs/orders", shopIds=ids, status=status, page=0, size=size)
        out = self._order_list(data)
        if not out and len(ids) > 1:
            out = self._order_list(self.get("/v2/fbs/orders", _repeat=True, shopIds=ids, status=status,
                                            page=0, size=size))
        if not out and len(ids) > 1:   # по одному магазину
            for sid in ids:
                out += self._order_list(self.get("/v2/fbs/orders", shopIds=[sid], status=status, page=0, size=size))
        return out

    def label(self, order_id, size="LARGE"):
        """PDF-этикетка FBS-заказа. Возвращает bytes PDF.
        Uzum отдаёт либо сам PDF, либо JSON с PDF в base64 (payload.document и т.п.)."""
        import base64
        r = self.http.get(f"/v1/fbs/order/{order_id}/labels/print", params={"size": size})  # size: LARGE | BIG
        time.sleep(0.5)
        self.last_raw = f"{r.request.url}\nHTTP {r.status_code}\n{r.text[:600] if 'pdf' not in r.headers.get('content-type','') else '[PDF]'}"
        if r.status_code >= 400:
            raise OpenApiError(f"этикетка #{order_id} → HTTP {r.status_code}: {r.text[:200]}")
        if r.content[:4] == b"%PDF":
            return r.content
        data = r.json()
        def find(v):
            if isinstance(v, str) and len(v) > 100:
                try:
                    b = base64.b64decode(v.split(",")[-1])
                    if b[:4] == b"%PDF":
                        return b
                except Exception:
                    return None
            if isinstance(v, dict):
                for x in v.values():
                    f = find(x)
                    if f:
                        return f
            if isinstance(v, list):
                for x in v:
                    f = find(x)
                    if f:
                        return f
            return None
        pdf = find(data)
        if not pdf:
            raise OpenApiError(f"в ответе Uzum нет PDF: {str(data)[:300]}")
        return pdf

    # ------------------------------------------------------------------ FBS-поставки (накладные)

    def _pdf(self, path, **params):
        """GET, который возвращает {payload:{document: base64 PDF}} → bytes."""
        import base64
        r = self.http.get(path, params=params)
        time.sleep(0.5)
        self.last_raw = f"{r.request.url}\nHTTP {r.status_code}\n{r.text[:600]}"
        if r.status_code >= 400:
            raise OpenApiError(f"{path} → HTTP {r.status_code}: {r.text[:200]}")
        doc = (r.json().get("payload") or {}).get("document")
        if isinstance(doc, list):
            doc = doc[0] if doc else None
        if not doc:
            raise OpenApiError("Uzum не прислал PDF: " + r.text[:200])
        return base64.b64decode(doc.split(",")[-1])

    def invoices(self, statuses=("CREATED", "ACCEPTANCE_IN_PROGRESS"), size=20):
        data = self.get("/v1/fbs/invoice", _repeat=True, statuses=list(statuses), page=0, size=size)
        return data.get("payload") or []

    def invoice_orders(self, invoice_id):
        return [o.get("orderId") or o.get("id") for o in self.invoice_orders_full(invoice_id)]

    def invoice_orders_full(self, invoice_id):
        data = self.get(f"/v1/fbs/invoice/{invoice_id}/orders")
        return data.get("payload") or []

    def invoice_act(self, invoice_id):
        """Акт поставки (PDF)."""
        return self._pdf(f"/v1/fbs/invoice/{invoice_id}/print")

    def invoice_acceptance(self, invoice_id):
        """Акт приёмки (PDF) — после приёмки Uzum."""
        return self._pdf(f"/v1/fbs/invoice/{invoice_id}/closing-documents")

    def barcode_type(self):
        """id размера этикетки товара: BARCODE_TYPE_ID из .env, иначе первый из справочника Uzum."""
        env = os.getenv("BARCODE_TYPE_ID", "").strip()
        if env:
            return int(env)
        types = self.get("/v1/product/barcodes/types").get("barcodeLabelTypes") or []
        if not types:
            raise OpenApiError("Uzum не вернул размеры этикеток товара")
        self.barcode_types = types
        # нужен размер 48,5×25,4 мм — ищем ближайший (в справочнике мм или см — сравниваем оба варианта)
        def dist(t):
            a, b = float(t.get("length") or 0), float(t.get("width") or 0)
            best = 1e9
            for k in (1, 10):
                x, y = sorted((a * k, b * k), reverse=True)
                best = min(best, abs(x - 48.5) + abs(y - 25.4))
            return best
        return int(min(types, key=dist)["id"])

    def sku_labels(self, shop_id, items):
        """PDF этикеток товара (штрихкоды SKU). items: [(skuId, штук)]. Не более 100 SKU и 100 шт. каждого."""
        t = self.barcode_type()
        body = {"data": [{"skuId": s, "amount": min(int(q), 100), "barcodeTypeId": t} for s, q in items[:100]]}
        r = self.http.post(f"/v1/product/shop/{shop_id}/barcodes/print", json=body,
                           headers={"Accept": "application/pdf, application/json"})
        time.sleep(0.5)
        self.last_raw = f"{r.request.url}\nHTTP {r.status_code}\n" + ("[PDF]" if r.content[:4] == b"%PDF" else r.text[:600])
        if r.status_code >= 400:
            raise OpenApiError(f"этикетки товара → HTTP {r.status_code}: {r.text[:200]}")
        if r.content[:4] != b"%PDF":
            raise OpenApiError("Uzum не прислал PDF: " + r.text[:200])
        return r.content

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

    # ------------------------------------------------------------------ карточки товаров

    def products(self):
        """Все карточки товаров всех магазинов (со списком SKU и полной информацией)."""
        out = []
        for shop in self.shop_ids():
            for page in range(100):
                data = self.get(f"/v1/product/shop/{shop}", page=page, size=100, filter="ALL")
                payload = data.get("payload", data) if isinstance(data, dict) else {}
                items = payload.get("productList") or []
                for p in items:
                    p["_shopId"] = shop
                out += items
                if len(items) < 100:
                    break
        return out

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


# ---------------------------------------------------------------------- фото товара

def photo_url(v, size="t_product_240_high"):
    """Ссылка на фото из того, что отдаёт Uzum: полный URL, путь без домена, код фото (photoKey)
    или объект вида {"photo": {"240": {"high": url}}} / {"photoKey": "..."}."""
    if not v:
        return None
    if isinstance(v, list):
        return next((u for u in (photo_url(x, size) for x in v) if u), None)
    if isinstance(v, dict):
        for k in ("photoKey", "key"):
            if v.get(k):
                return photo_url(v[k], size)
        ph = v.get("photo") if isinstance(v.get("photo"), dict) else v
        for res in ("240", "480", "540", "720", "800", "120", "80"):
            if isinstance(ph.get(res), dict):
                u = ph[res].get("high") or ph[res].get("low")
                if u:
                    return photo_url(u, size)
        for k in ("url", "high", "link", "image", "previewImage"):
            if v.get(k):
                return photo_url(v[k], size)
        return None
    v = str(v).strip().rstrip("/")
    m = re.match(r"^(?:https?:)?//images\.uzum\.uz/([A-Za-z0-9_-]{8,64})$", v)
    if m:   # адрес папки фото без файла: images.uzum.uz/<код>
        return f"https://images.uzum.uz/{m.group(1)}/{size}.jpg"
    if v.startswith("//"):
        return "https:" + v
    if v.startswith("http://"):
        return "https://" + v[7:]
    if v.startswith("https://"):
        return v
    if v.startswith("/"):
        return "https://images.uzum.uz" + v
    if "/" not in v and "." not in v and 8 <= len(v) <= 64:   # код фото, напр. d9bpglq1146g73ht3otg
        return f"https://images.uzum.uz/{v}/{size}.jpg"
    if v.startswith("images.uzum.uz"):
        return "https://" + v
    return None


# ---------------------------------------------------------------------- разбор позиции продажи

PRICE_FIELDS = ("sellPrice", "sellerPrice", "price", "priceWithDiscount", "fullPrice", "skuPrice")


def item_numbers(i):
    """(отменено?, продано штук, выручка, прибыль) по позиции из /v1/finance/orders.
    По данным Uzum: amount — уже итоговое количество (возвраты из него вычтены, см. amountReturns),
    цена за штуку — sellPrice; отмена — status CANCELED (comment/returnCause поясняют причину)."""
    amount = int(i.get("amount") or 0)
    cancelled = int(i.get("cancelled") or 0)
    returned = int(i.get("amountReturns") or 0)
    qty = max(0, amount - cancelled)
    canceled = i.get("status") == "CANCELED" or (qty == 0 and (returned > 0 or cancelled > 0))
    if canceled or qty == 0:
        return canceled, 0, 0, 0
    price = next((int(i[f]) for f in PRICE_FIELDS if i.get(f)), 0)
    profit = int(i.get("sellerProfit") or 0)
    if cancelled and amount:            # частичная отмена — прибыль пропорционально
        profit = round(profit * qty / amount)
    return False, qty, price * qty, profit


# ---------------------------------------------------------------------- тексты для Telegram

def fmt_order(o):
    e = html.escape
    items = o.get("orderItems") or []
    lines = "\n".join(f"• {e(str(i.get('productTitle') or i.get('skuTitle') or 'товар')[:60])} × {i.get('amount', 1)}"
                      for i in items[:6])
    until_txt = ""
    if o.get("acceptUntil"):
        dt = to_dt(o["acceptUntil"])
        until_txt = (f"\n⏰ Принять до <b>{dt.strftime('%d.%m %H:%M')}</b>" if dt
                     else f"\n⏰ Принять до {e(str(o['acceptUntil']))}")
    status = STATUS_RU.get(o.get("status"), o.get("status"))
    return (f"🛒 <b>Заказ #{o.get('id')}</b> · {e(str(o.get('scheme', '')))} · {e(str(status))}\n"
            f"<blockquote>{lines}</blockquote>\n💰 <b>{money(o.get('price'))}</b>{until_txt}")


def today_range(days_back=0):
    now = datetime.now(TZ)
    start = (now - timedelta(days=days_back)).replace(hour=0, minute=0, second=0, microsecond=0)
    end = now if days_back == 0 else start + timedelta(days=1) - timedelta(milliseconds=1)
    return start, end


def sales_report(api, days_back=0):
    e = html.escape
    start, end = today_range(days_back)
    items = api.sales(start, end)
    qty = revenue = profit = 0
    canceled_orders, top = set(), {}
    for i in items:
        c, q, rv, pr = item_numbers(i)
        if c:
            canceled_orders.add(i.get("orderId") or id(i))
            continue
        qty += q; revenue += rv; profit += pr
        t = i.get("productTitle") or i.get("skuTitle") or "товар"
        top[t] = top.get(t, 0) + q
    canceled = len(canceled_orders)
    medals = ["🥇", "🥈", "🥉", "4.", "5."]
    top_txt = "\n".join(f"{medals[n]} {e(t[:48])} — <b>{q} шт.</b>"
                         for n, (t, q) in enumerate(sorted(top.items(), key=lambda x: -x[1])[:5]) if q)
    day = "сегодня" if days_back == 0 else start.strftime("%d.%m")
    text = (f"📊 <b>Продажи за {day}</b>\n\n"
            f"<code>Продано  </code> <b>{qty} шт.</b>\n"
            f"<code>Выручка  </code> <b>{money(revenue)}</b>\n"
            f"<code>Прибыль  </code> <b>{money(profit)}</b>\n"
            f"<code>Отмены   </code> {canceled}")
    if top_txt:
        text += f"\n\n<b>Топ товаров</b>\n<blockquote expandable>{top_txt}</blockquote>"
    return text, revenue


def stocks_report(api, low=3):
    e = html.escape
    items = api.stocks()
    fbs = [i for i in items if i.get("fbsLinked") or i.get("dbsLinked") or i.get("fbsAllowed")]
    items = fbs or items
    empty = [i for i in items if int(i.get("amount") or 0) == 0]
    few = [i for i in items if 0 < int(i.get("amount") or 0) <= low]
    line = lambda i: (f"• {e((i.get('productTitle') or i.get('skuTitle') or '')[:42])} "
                      f"<code>{e(str(i.get('sellerSkuCode') or i.get('skuId')))}</code> — <b>{i.get('amount')}</b>")
    parts = [f"📦 <b>Остатки FBS</b> · {len(items)} SKU"]
    if empty:
        parts.append(f"\n❌ <b>Закончились: {len(empty)}</b>\n<blockquote expandable>"
                     + "\n".join(map(line, empty[:25])) + "</blockquote>")
    if few:
        parts.append(f"⚠️ <b>Осталось ≤{low} шт.: {len(few)}</b>\n<blockquote expandable>"
                     + "\n".join(map(line, few[:25])) + "</blockquote>")
    if not empty and not few:
        parts.append("\n✅ Всё в наличии, критичных остатков нет.")
    return "\n".join(parts)
