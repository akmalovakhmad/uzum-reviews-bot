"""Закончившиеся товары (все данные карточки) для Google Таблицы.

Бот сам отправляет данные в таблицу через веб-приложение Google Apps Script (исходящий запрос,
входящих портов на сервере не открывает). Данные — из официального Open API (только чтение).
"""
import csv
import io
import json
import os
from datetime import datetime
from pathlib import Path

SETTINGS = Path(__file__).resolve().parent.parent / ".settings.json"


def _settings():
    try:
        return json.loads(SETTINGS.read_text())
    except Exception:
        return {}


def _save(**kw):
    s = _settings()
    s.update(kw)
    SETTINGS.write_text(json.dumps(s))


COLUMNS = ["Фото (ссылка)", "Товар", "Вариант (SKU)", "Полное название SKU", "Категория",
           "Артикул продавца", "Артикул", "SKU ID", "Product ID", "Магазин ID", "Штрихкод", "ИКПУ",
           "Цена продажи", "Закупочная цена", "Остаток на складе Uzum (FBO)", "Остаток FBS",
           "Создано", "В ожидании", "Брак", "На фотостудии", "Продано всего", "Возвращено",
           "% возвратов", "Продаж в день (сред.)", "Оборачиваемость", "Ранг ABC", "Комиссия, %",
           "Статус товара", "Модерация", "Рейтинг", "Заблокирован", "Причина блокировки",
           "Характеристики", "Ссылка на Uzum", "Закончился с", "Обновлено"]


def _photo(sku, p):
    from bot.openapi import photo_url
    for x in (sku, p):
        for k in ("previewImage", "previewImg", "image", "photo", "photoKey"):
            u = photo_url(x.get(k), "t_product_540_high")
            if u:
                return u
    return ""


def _val(x):
    if isinstance(x, dict):
        return x.get("value") or x.get("rank") or x.get("title") or ""
    return "" if x is None else x


def _commission(p, sku):
    c = p.get("commissionDto") or {}
    lo, hi = c.get("minCommission"), c.get("maxCommission")
    if lo is not None and hi is not None:
        return f"{lo:g}" if lo == hi else f"{lo:g}–{hi:g}"
    return sku.get("commission") if sku.get("commission") is not None else (p.get("commission") or "")


def build_csv():
    """CSV закончившихся SKU с полной информацией о товаре и датой, когда бот впервые увидел 0."""
    from bot.openapi import OpenApi, TZ
    products = OpenApi().products()
    now = datetime.now(TZ).strftime("%d.%m.%Y %H:%M")
    since = _settings().get("oos_since", {})
    rows, in_stock = [], set()
    for p in products:
        for sku in p.get("skuList") or []:
            if sku.get("archived"):
                continue
            sid = str(sku.get("skuId"))
            left = int(sku.get("quantityActive") or 0) + int(sku.get("quantityFbs") or 0)
            if left > 0:
                in_stock.add(sid)
                continue
            since.setdefault(sid, now)
            pid = p.get("productId") or ""
            rows.append([
                _photo(sku, p),
                sku.get("productTitle") or p.get("title") or "",
                sku.get("skuTitle") or "", sku.get("skuFullTitle") or "", p.get("category") or "",
                sku.get("sellerItemCode") or "", sku.get("article") or "", sid, pid, p.get("_shopId") or "",
                sku.get("barcode") or "", sku.get("ikpu") or "",
                sku.get("price") or "", sku.get("purchasePrice") or "",
                sku.get("quantityActive") or 0, sku.get("quantityFbs") or 0,
                sku.get("quantityCreated") or 0, sku.get("quantityPending") or 0,
                sku.get("quantityDefected") or 0, sku.get("quantityOnPhotoStudio") or 0,
                sku.get("quantitySold") or 0, sku.get("quantityReturned") or 0,
                sku.get("returnedPercentage") or 0, sku.get("avgdsales") or 0, sku.get("turnover") or 0,
                _val(sku.get("rankInfo")), _commission(p, sku),
                _val(p.get("status")), _val(p.get("moderationStatus")), p.get("rating") or "",
                "да" if sku.get("blocked") else "нет", sku.get("blockingReason") or _val(sku.get("skuBlockReason")),
                sku.get("characteristics") or "",
                f"https://uzum.uz/ru/product/{pid}" if pid else "",
                since[sid], now,
            ])
    for sid in list(since):
        if sid in in_stock:
            since.pop(sid)
    _save(oos_since=since)
    rows.sort(key=lambda r: r[COLUMNS.index("Закончился с")])
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(COLUMNS)
    w.writerows(rows)
    if not rows:
        w.writerow(["", "Все товары в наличии"] + [""] * (len(COLUMNS) - 3) + [now])
    return buf.getvalue().encode("utf-8")


def build_rows():
    data = build_csv().decode("utf-8")
    rows = list(csv.reader(io.StringIO(data)))
    return rows[0], rows[1:]


def push():
    """Отправляет таблицу в Google Таблицу через веб-приложение Apps Script (SHEETS_WEBHOOK_URL).
    Только исходящий запрос: на сервере не открывается ни одного порта."""
    import httpx
    url = os.getenv("SHEETS_WEBHOOK_URL", "").strip()
    if not url:
        raise RuntimeError("не задан SHEETS_WEBHOOK_URL в /opt/uzum-bot/.env (см. /sheet)")
    columns, rows = build_rows()
    r = httpx.post(url, json={"secret": os.getenv("SHEETS_SECRET", ""), "columns": columns, "rows": rows},
                   timeout=60, follow_redirects=True)
    if r.status_code >= 400 or "ok" not in r.text[:200]:
        raise RuntimeError(f"Google ответил {r.status_code}: {r.text[:200]}")
    real = [x for x in rows if x and x[COLUMNS.index("SKU ID")]]
    return len(real)
