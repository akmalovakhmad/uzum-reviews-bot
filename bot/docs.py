"""Документы FBS: этикетки заказов, этикетки товара (штрихкоды SKU), акт поставки, акт приёмки.

Всё только читается из Uzum Open API и присылается PDF-файлами в чат владельца.
Кнопки в боте: callback_data «doc:<вид>:<id>»; из мини-приложения — действие type=doc.
"""
import html
import os

from bot import tg
from bot.openapi import OpenApi, to_dt

KINDS = {
    "olabel": "Этикетка заказа",
    "sku": "Этикетки товара",
    "act": "Акт поставки",
    "ilabels": "Этикетки заказов поставки",
    "accept": "Акт приёмки",
    "pack": "Комплект документов A4",
}


def order_buttons(order_id):
    return {"inline_keyboard": [[
        tg.button("Этикетка заказа", f"doc:olabel:{order_id}", "primary"),
        tg.button("Этикетки товара", f"doc:sku:{order_id}"),
    ]]}


def invoice_buttons(inv):
    iid = inv.get("id")
    status = ((inv.get("status") or {}).get("value") or "")
    rows = [[tg.button("📥 Всё одним файлом A4", f"doc:pack:{iid}", "success")],
            [tg.button("Акт поставки", f"doc:act:{iid}", "primary"),
             tg.button("Этикетки заказов", f"doc:ilabels:{iid}")]]
    if status in ("ACCEPTED", "ACCEPTANCE_IN_PROGRESS"):
        rows.append([tg.button("Акт приёмки", f"doc:accept:{iid}")])
    return {"inline_keyboard": rows}


def invoice_text(inv):
    st = (inv.get("status") or {})
    slot = inv.get("timeSlot") or {}
    when = to_dt(slot.get("timeFrom"))
    point = (inv.get("dropOffPoint") or {}).get("address") or (inv.get("stock") or {}).get("address") or ""
    return (f"🚚 <b>Поставка №{inv.get('number') or inv.get('id')}</b> · {html.escape(str(st.get('text') or st.get('value') or ''))}\n"
            f"Заказов: <b>{inv.get('numberOrders') or 0}</b>"
            + (f" · сдать <b>{when.strftime('%d.%m %H:%M')}</b>" if when else "")
            + (f"\n📍 {html.escape(point)}" if point else ""))


def invoice_brief(inv):
    """Поставка для мини-приложения."""
    st = (inv.get("status") or {})
    slot = inv.get("timeSlot") or {}
    when = to_dt(slot.get("timeFrom"))
    return {"id": inv.get("id"), "number": inv.get("number") or inv.get("id"),
            "status": st.get("value") or "", "status_text": st.get("text") or st.get("value") or "",
            "orders": inv.get("numberOrders") or 0, "price": inv.get("fullPrice") or 0,
            "when": when.strftime("%d.%m %H:%M") if when else None,
            "point": (inv.get("dropOffPoint") or {}).get("address") or (inv.get("stock") or {}).get("address") or ""}


# ---------------------------------------------------------------- отправка файлов

def _label_size():
    return os.getenv("LABEL_SIZE", "LARGE")


def _find_order(api, order_id):
    for st in ("CREATED", "PACKING", "PENDING_DELIVERY", "DELIVERING"):
        try:
            for o in api.orders(st):
                if str(o.get("id")) == str(order_id):
                    return o
        except Exception:
            pass
    return None


def send_order_label(api, order_id):
    tg.send_document(f"etiketka_{order_id}.pdf", api.label(order_id, _label_size()),
                     caption=f"🏷 Этикетка заказа <b>#{order_id}</b>")


def send_sku_labels(api, order_id):
    """Этикетки товара (штрихкоды SKU) для товаров заказа — столько штук, сколько в заказе."""
    o = _find_order(api, order_id)
    if not o:
        raise RuntimeError(f"заказ #{order_id} не найден среди активных FBS-заказов")
    items = []
    for i in o.get("orderItems") or []:
        sku = i.get("skuId") or (i["sku"].get("id") if isinstance(i.get("sku"), dict) else i.get("sku"))
        if sku:
            items.append((int(sku), int(i.get("amount") or i.get("quantity") or 1)))
    if not items:
        raise RuntimeError("в заказе нет skuId товаров")
    shop = o.get("shopId") or api.shop_ids()[0]
    pdf = api.sku_labels(shop, items)
    tg.send_document(f"etiketki_tovara_{order_id}.pdf", pdf,
                     caption=f"📦 Этикетки товара для заказа <b>#{order_id}</b> · {sum(q for _, q in items)} шт.")


def send_invoice_act(api, iid):
    tg.send_document(f"akt_postavki_{iid}.pdf", api.invoice_act(iid), caption=f"📄 Акт поставки #{iid}")


def send_invoice_acceptance(api, iid):
    tg.send_document(f"akt_priemki_{iid}.pdf", api.invoice_acceptance(iid), caption=f"✅ Акт приёмки #{iid}")


def send_invoice_labels(api, iid):
    ids = api.invoice_orders(iid)
    if not ids:
        raise RuntimeError("в поставке нет заказов")
    fails = []
    for oid in ids[:60]:
        try:
            send_order_label(api, oid)
        except Exception as e:
            fails.append(f"#{oid}: {e}")
    if fails:
        raise RuntimeError(f"этикеток {len(ids) - len(fails)} из {len(ids)}; " + "; ".join(fails[:3]))


def _sku_items(o):
    out = []
    for i in o.get("orderItems") or o.get("items") or []:
        if not isinstance(i, dict):
            continue
        sku = i.get("skuId") or (i["sku"].get("id") if isinstance(i.get("sku"), dict) else i.get("sku"))
        if sku:
            out.append((int(sku), int(i.get("amount") or i.get("quantity") or 1)))
    return out


def pack_invoice(api, iid):
    """Комплект поставки одним PDF A4: этикетки товаров, этикетки заказов, акт поставки (+ акт приёмки)."""
    from bot import pack
    rows = api.invoice_orders_full(iid)
    ids = [r.get("orderId") or r.get("id") for r in rows]
    if not ids:
        raise RuntimeError("в поставке нет заказов")
    notes = []
    # товары поставки: из ответа поставки, иначе из активных заказов
    skus, shop = {}, None
    active = {}
    for st in ("PACKING", "CREATED", "PENDING_DELIVERY", "DELIVERING"):
        try:
            for o in api.orders(st):
                active[str(o.get("id"))] = o
        except Exception:
            pass
    for r in rows:
        oid = str(r.get("orderId") or r.get("id"))
        items = _sku_items(r) or _sku_items(active.get(oid, {}))
        shop = shop or active.get(oid, {}).get("shopId")
        if not items:
            notes.append(f"нет товаров у #{oid}")
        for sku, q in items:
            skus[sku] = skus.get(sku, 0) + q
    sku_pdf = None
    if skus:
        try:
            sku_pdf = api.sku_labels(shop or api.shop_ids()[0], list(skus.items()))
        except Exception as e:
            notes.append(f"этикетки товаров: {e}")
    order_pdfs = []
    for oid in ids[:100]:
        try:
            order_pdfs.append(api.label(oid, _label_size()))
        except Exception as e:
            notes.append(f"этикетка #{oid}: {e}")
    acts = []
    try:
        acts.append(api.invoice_act(iid))
    except Exception as e:
        notes.append(f"акт поставки: {e}")
    try:
        acts.append(api.invoice_acceptance(iid))
    except Exception:
        pass   # акт приёмки появляется только после приёмки Uzum
    if not (sku_pdf or order_pdfs or acts):
        raise RuntimeError("Uzum не отдал ни одного документа: " + "; ".join(notes[:3]))
    pdf = pack.build(sku_pdf, order_pdfs, acts, title=f"Поставка {iid}")
    cap = (f"📥 <b>Поставка #{iid}</b> — всё на A4\n"
           f"📦 Этикетки товаров: {sum(skus.values()) if sku_pdf else 0} шт.\n"
           f"🏷 Этикетки заказов: {len(order_pdfs)}\n📄 Актов: {len(acts)}")
    if notes:
        cap += "\n\n⚠️ " + html.escape("; ".join(notes)[:500])
    tg.send_document(f"postavka_{iid}_A4.pdf", pdf, caption=cap[:1024])
    return pdf


def run(kind, ref, api=None):
    """Выполнить «скачать документ»: kind из KINDS, ref — id заказа или поставки."""
    api = api or OpenApi()
    fn = {"olabel": send_order_label, "sku": send_sku_labels, "act": send_invoice_act,
          "ilabels": send_invoice_labels, "accept": send_invoice_acceptance, "pack": pack_invoice}.get(kind)
    if not fn:
        raise RuntimeError("неизвестный документ: " + str(kind))
    fn(api, int(ref))


def run_safe(kind, ref):
    try:
        run(kind, ref)
        return True
    except Exception as e:
        tg.send(f"⚠️ {KINDS.get(kind, kind)} #{html.escape(str(ref))}: {html.escape(str(e)[:300])}")
        return False
