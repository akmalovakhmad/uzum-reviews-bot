"""Мини-приложение Telegram: сбор данных и выполнение действий.

Схема (на сервере не открывается ни одного входящего порта):
  бот (VPS) → снимок данных → Google Apps Script (хранилище) ← Vercel API ← мини-приложение
  мини-приложение → Vercel API → очередь действий в Apps Script → бот забирает и выполняет.
"""
import json
import os
import time
from collections import defaultdict
from datetime import datetime, timedelta

import httpx

from bot import tg

SETTINGS = tg.SETTINGS
LOW_STOCK = int(os.getenv("LOW_STOCK", "3"))
DAYS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
_last = {"snapshot": None, "reviews": None, "reviews_error": "ещё не загружались",
         "chats": None, "chats_error": "ещё не загружались"}


def enabled():
    return bool(os.getenv("MINIAPP_URL") and os.getenv("SHEETS_WEBHOOK_URL"))


def _settings():
    try:
        return json.loads(SETTINGS.read_text())
    except Exception:
        return {}


def _save(**kw):
    s = _settings()
    s.update(kw)
    SETTINGS.write_text(json.dumps(s))


def store(kind, **extra):
    r = httpx.post(os.environ["SHEETS_WEBHOOK_URL"], timeout=60, follow_redirects=True,
                   content=json.dumps({"secret": os.getenv("SHEETS_SECRET", ""), "kind": kind, **extra}),
                   headers={"Content-Type": "text/plain"})
    try:
        return r.json()
    except Exception:
        raise RuntimeError(f"Apps Script: {r.status_code} {r.text[:150]}")


# ---------------------------------------------------------------- сбор данных

def _ts(ms):
    try:
        return datetime.fromtimestamp(int(ms) / 1000)
    except Exception:
        return None


def _sales(api):
    now = datetime.now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    items = api.sales(today - timedelta(days=30), now)
    days = defaultdict(lambda: {"revenue": 0, "profit": 0, "qty": 0, "orders": set(), "canceled": set()})
    from bot.openapi import item_numbers, photo_url
    prod_days = []   # (дата, ключ товара, название, фото, qty, revenue, profit, orderId)
    recent = {}
    for i in items:
        dt = _ts(i.get("date"))
        if not dt:
            continue
        d = days[dt.date()]
        canceled, qty, revenue, profit = item_numbers(i)
        if dt.date() >= (today - timedelta(days=6)).date():
            oid = str(i.get("orderId") or id(i))
            o = recent.setdefault(oid, {"id": oid, "ts": dt.timestamp(), "date": dt.strftime("%d.%m %H:%M"),
                                        "scheme": i.get("scheme") or i.get("orderType") or "",
                                        "status": i.get("status") or "", "revenue": 0, "canceled": True,
                                        "comment": i.get("comment") or "", "items": []})
            o["revenue"] += revenue
            o["canceled"] = o["canceled"] and canceled
            if len(o["items"]) < 6:
                o["items"].append({"title": i.get("productTitle") or i.get("skuTitle") or "Товар",
                                   "qty": qty if not canceled else (int(i.get("amount") or 0) + int(i.get("amountReturns") or 0) or 1),
                                   "image": photo_url(i.get("productImage")), "canceled": canceled})
        if canceled:
            d["canceled"].add(i.get("orderId") or id(i))
            continue
        d["revenue"] += revenue
        d["profit"] += profit
        d["qty"] += qty
        d["orders"].add(i.get("orderId"))
        key = str(i.get("productId") or i.get("productTitle") or i.get("skuTitle") or "?")
        prod_days.append((dt.date(), key, i.get("productTitle") or i.get("skuTitle") or "Товар",
                          photo_url(i.get("productImage")), qty, revenue, profit, i.get("orderId")))
    # заказы, отменённые целиком, не считаем в «Заказы»
    for d in days.values():
        d["orders"] -= d["canceled"]

    def agg(start, end):
        out = {"revenue": 0, "profit": 0, "qty": 0, "orders": 0, "canceled": 0}
        for day, v in days.items():
            if start <= day <= end:
                for k in ("revenue", "profit", "qty"):
                    out[k] += v[k]
                out["orders"] += len(v["orders"])
                out["canceled"] += len(v["canceled"])
        return out

    t = today.date()
    p = {"today": agg(t, t), "yesterday": agg(t - timedelta(1), t - timedelta(1)),
         "d7": agg(t - timedelta(6), t), "d30": agg(t - timedelta(29), t)}
    before = agg(t - timedelta(2), t - timedelta(2))
    prev7 = agg(t - timedelta(13), t - timedelta(7))
    for key, base in (("today", p["yesterday"]), ("yesterday", before), ("d7", prev7)):
        if base["revenue"]:
            p[key]["delta_pct"] = round((p[key]["revenue"] - base["revenue"]) * 100 / base["revenue"])
    def top(start, end, limit=15):
        agg = {}
        for day, key, title, img, qty, rev, prof, oid in prod_days:
            if start <= day <= end:
                a = agg.setdefault(key, {"title": title, "image": img, "qty": 0, "revenue": 0, "profit": 0,
                                         "orders": set()})
                a["qty"] += qty; a["revenue"] += rev; a["profit"] += prof; a["orders"].add(oid)
                a["image"] = a["image"] or img
        total = sum(a["revenue"] for a in agg.values()) or 1
        rows = [{**{k: v for k, v in a.items() if k != "orders"}, "orders": len(a["orders"]),
                 "share": round(a["revenue"] * 100 / total, 1)} for a in agg.values()]
        return sorted(rows, key=lambda r: (-r["revenue"], -r["qty"]))[:limit]

    tops = {"today": top(t, t), "yesterday": top(t - timedelta(1), t - timedelta(1)),
            "d7": top(t - timedelta(6), t), "d30": top(t - timedelta(29), t)}
    for k in p:
        p[k]["top"] = tops[k]
    daily = [{"label": DAYS_RU[(t - timedelta(6 - n)).weekday()],
              "revenue": days[t - timedelta(6 - n)]["revenue"] if (t - timedelta(6 - n)) in days else 0}
             for n in range(7)]
    _last["recent_orders"] = sorted(recent.values(), key=lambda o: -o["ts"])[:60]
    return p, daily


def _first(d, *keys):
    for k in keys:
        cur = d
        for part in k.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
        if cur not in (None, "", [], {}):
            return cur
    return None


def _image(*objs):
    from bot.openapi import photo_url
    for x in objs:
        if not isinstance(x, dict):
            continue
        for k in ("previewImage", "previewImg", "image", "productImage", "photo", "photos", "photoKey"):
            u = photo_url(x.get(k))
            if u:
                return u
    return None


def _orders(api):
    out, counts, nearest = [], {}, None
    _last["orders_error"] = None
    for st in ("CREATED", "PACKING", "PENDING_DELIVERY", "DELIVERING"):
        try:
            lst = api.orders(st)
        except Exception as e:
            print("orders", st, e, flush=True)
            _last["orders_error"] = str(e)[:200]
            lst = []
        counts[st] = len(lst)
        for o in lst[:30]:
            until, left = None, None
            if o.get("acceptUntil"):
                from bot.openapi import to_dt
                dt = to_dt(o["acceptUntil"])
                if dt:
                    until = dt.strftime("%d.%m %H:%M")
                    left = round((dt.timestamp() - time.time()) / 3600, 1)
                    if st in ("CREATED", "PACKING") and (nearest is None or dt.timestamp() < nearest[0]):
                        nearest = (dt.timestamp(), until)
                else:
                    until = str(o["acceptUntil"])
            out.append({"id": o.get("id"), "scheme": o.get("scheme") or "", "status": st, "price": o.get("price") or 0,
                        "accept_until": until, "hours_left": left,
                        "items": [{"title": _first(i, "productTitle", "skuTitle", "title") or "Товар",
                                   "qty": _first(i, "amount", "quantity") or 1, "image": _image(i)}
                                  for i in (o.get("orderItems") or [])[:6]]})
    counts["DELIVERING"] = counts.pop("DELIVERING", 0) + counts.pop("PENDING_DELIVERY", 0)
    return out, counts, nearest[1] if nearest else None


def _stocks(api):
    s = _settings()
    since = s.get("oos_since", {})
    now = datetime.now().strftime("%d.%m.%Y")
    out, low, total = [], [], 0
    for p in api.products():
        for sku in p.get("skuList") or []:
            if sku.get("archived"):
                continue
            total += 1
            sid = str(sku.get("skuId"))
            fbo, fbs = int(sku.get("quantityActive") or 0), int(sku.get("quantityFbs") or 0)
            per_day = float(sku.get("avgdsales") or 0)
            row = {"sku": sid, "title": sku.get("productTitle") or p.get("title") or "",
                   "variant": sku.get("skuTitle") or "", "code": sku.get("sellerItemCode") or sku.get("article") or "",
                   "barcode": str(sku.get("barcode") or ""), "fbo": fbo, "fbs": fbs,
                   "image": _image(sku, p)}
            if fbo + fbs == 0:
                row["since"] = since.setdefault(sid, now)
                out.append(row)
            else:
                since.pop(sid, None)
                if fbo + fbs <= LOW_STOCK:
                    row["days_left"] = round((fbo + fbs) / per_day) if per_day > 0 else None
                    low.append(row)
    _save(oos_since=since)
    return {"out": out, "low": low, "total": total}


def _review_item(rv, drafts):
    d = rv.get("date")
    date = _ts(d).strftime("%d.%m.%Y") if isinstance(d, (int, float)) and _ts(d) else \
        (_last.get("restored_dates") or {}).get(str(rv["id"]), "")
    return {"id": rv["id"], "rating": rv["rating"], "product": rv["product"], "variant": rv["characteristics"],
            "customer": rv["customer"], "date": date, "content": rv["content"], "pros": rv["pros"],
            "cons": rv["cons"], "draft": drafts.get(str(rv["id"]), ""),
            "draft_error": (_settings().get("draft_errors") or {}).get(str(rv["id"]))}


def _draft_review(rv, hint=""):
    """Черновик ответа ИИ; ошибка сохраняется и видна в приложении, а не теряется в логе."""
    from bot.ai import write_reply
    rid = str(rv["id"])
    s = _settings()
    drafts, errs = s.get("drafts", {}), s.get("draft_errors", {})
    try:
        drafts[rid] = write_reply(rv, hint=hint)
        errs.pop(rid, None)
        ok = True
    except Exception as e:
        errs[rid] = str(e)[:200]
        print("draft:", e, flush=True)
        ok = False
    _save(drafts=drafts, draft_errors=errs)
    return ok


def fill_missing_drafts(limit=3):
    """Дописать черновики, которых нет (не ждёт обновления из кабинета)."""
    s = _settings()
    drafts, errs = s.get("drafts", {}), s.get("draft_errors", {})
    made = 0
    for rv in _last.get("reviews") or []:
        rid = str(rv["id"])
        if rid in drafts or rid in errs or made >= limit:
            continue
        _draft_review(rv)
        made += 1
    return made


def load_reviews():
    """Отзывы из кабинета (может быть закрыт защитой Uzum) + черновики ИИ."""
    from bot.ai import write_reply
    from bot.uzum import Uzum
    s = _settings()
    skipped = set(map(str, s.get("skipped", [])))
    drafts = s.get("drafts", {})
    try:
        uz = Uzum()
        ids = [x["id"] for x in uz.shops()]
        allr = uz.recent(ids, max_pages=int(os.getenv("REVIEW_PAGES", "2")))
        reviews = [r for r in allr if not r["has_reply"] and str(r["id"]) not in skipped]
        _last["answered"] = [r for r in allr if r["has_reply"]][:30]
        made = 0
        for rv in reviews:
            if str(rv["id"]) not in drafts and made < 8:
                _draft_review(rv)
                made += 1
        live = {str(r["id"]) for r in reviews}
        s2 = _settings()
        _save(drafts={k: v for k, v in s2.get("drafts", {}).items() if k in live},
              draft_errors={k: v for k, v in (s2.get("draft_errors") or {}).items() if k in live})
        _last["reviews"] = reviews
        _last["reviews_error"] = None
    except Exception as e:
        _last["reviews_error"] = str(e)[:200]
        print("reviews:", e, flush=True)


def load_chats():
    """Чаты без ответа + черновики ИИ (кэш по id сообщения)."""
    from bot import chats
    s = _settings()
    skipped = set(s.get("chat_skipped", []))
    drafts = s.get("chat_drafts", {})
    try:
        items = [c for c in chats.unanswered() if c["msg_id"] not in skipped]
        made = 0
        for c in items:
            if c["msg_id"] not in drafts and made < 8:
                try:
                    drafts[c["msg_id"]] = chats.draft(c)
                    made += 1
                except Exception as e:
                    print("chat draft:", e, flush=True)
        live = {c["msg_id"] for c in items}
        _save(chat_drafts={k: v for k, v in drafts.items() if k in live},
              chat_cache={c["chat_id"]: c for c in items})
        _last["chats"], _last["chats_error"] = items, None
    except Exception as e:
        _last["chats_error"] = str(e)[:200]
        print("chats:", e, flush=True)


def _chats_block():
    s = _settings()
    drafts, skipped = s.get("chat_drafts", {}), set(s.get("chat_skipped", []))
    items = [{"chat_id": c["chat_id"], "msg_id": c["msg_id"], "customer": c["customer"], "name": c["name"],
              "time": c["time"], "history": [{"who": w, "text": t} for w, t in c["history"] if t],
              "draft": drafts.get(c["msg_id"], "")}
             for c in (_last["chats"] or []) if c["msg_id"] not in skipped]
    return {"available": _last["chats"] is not None, "error": _last["chats_error"], "items": items}


def _reviews_block():
    drafts = _settings().get("drafts", {})
    skipped = set(map(str, _settings().get("skipped", [])))
    items = [_review_item(r, drafts) for r in (_last["reviews"] or []) if str(r["id"]) not in skipped]
    answered = []
    for r in _last.get("answered") or []:
        it = _review_item(r, {})
        it.pop("draft", None)
        it["reply_text"], it["reply_status"] = r.get("reply_text", ""), r.get("reply_status", "")
        answered.append(it)
    return {"available": _last["reviews"] is not None, "error": _last["reviews_error"], "items": items,
            "answered": answered}


def build(with_reviews=False):
    from bot.openapi import OpenApi
    api = OpenApi()
    shops = api.shops()
    prev = _last.get("snapshot") or {}
    errors = []
    try:
        periods, daily = _sales(api)
    except Exception as e:
        errors.append(f"продажи: {e}")
        periods, daily = prev.get("periods") or {}, prev.get("daily") or []
    try:
        orders, counts, nearest = _orders(api)
    except Exception as e:
        errors.append(f"заказы: {e}")
        orders, counts, nearest = [], {"CREATED": 0, "PACKING": 0, "DELIVERING": 0}, None
    try:
        from bot import docs
        supplies = [docs.invoice_brief(i) for i in api.invoices(("CREATED", "ACCEPTANCE_IN_PROGRESS", "ACCEPTED"))[:15]]
    except Exception as e:
        errors.append(f"поставки: {e}")
        supplies = prev.get("supplies") or []
    try:
        stocks = _stocks(api)
    except Exception as e:
        errors.append(f"остатки: {e}")
        stocks = prev.get("stocks") or {"out": [], "low": [], "total": 0}
    if with_reviews:
        load_reviews()
        load_chats()
    allowed = [x.strip() for x in (os.environ["TELEGRAM_CHAT_ID"] + "," + os.getenv("MINIAPP_USERS", "")).split(",")
               if x.strip()]
    snap = {
        "config": {"bot_id": os.environ["TELEGRAM_BOT_TOKEN"].split(":")[0], "allowed_ids": allowed},
        "updated_at": datetime.now().strftime("%d.%m %H:%M"),
        "shop": {"name": os.getenv("SHOP_NAME") or (shops[0]["name"] if shops else "Магазин")},
        "sheet_url": os.getenv("SHEET_URL", ""),
        "periods": periods, "daily": daily,
        "orders": orders, "orders_count": counts, "nearest_deadline": nearest,
        "orders_error": _last.get("orders_error"), "recent_orders": _last.get("recent_orders", []),
        "stocks": stocks, "supplies": supplies,
        "reviews": _reviews_block(),
        "chats": _chats_block(),
    }
    _last["snapshot"] = snap
    _last["build_errors"] = errors
    return snap


def push(snap=None):
    snap = snap or _last["snapshot"]
    if snap is None:
        return
    snap["reviews"] = _reviews_block()
    snap["chats"] = _chats_block()
    r = store("put_snapshot", snapshot=snap)
    if not r.get("ok"):
        raise RuntimeError(f"Apps Script: {r}")


def _restore_reviews():
    """После перезапуска бота: взять отзывы из последнего снимка, чтобы кнопки работали сразу."""
    if _last.get("reviews") is not None:
        return
    try:
        snap = _last.get("snapshot") or store("get_snapshot").get("snapshot") or {}
    except Exception:
        return
    items = (snap.get("reviews") or {}).get("items") or []
    if items:
        _last["reviews"] = [{"id": it["id"], "rating": it.get("rating"), "product": it.get("product", ""),
                             "characteristics": it.get("variant", ""), "customer": it.get("customer", ""),
                             "content": it.get("content", ""), "pros": it.get("pros", ""), "cons": it.get("cons", ""),
                             "has_reply": False, "date": None} for it in items]
        _last["reviews_error"] = None
        _last["restored_dates"] = {str(it["id"]): it.get("date", "") for it in items}


def sync(with_reviews=False):
    _restore_reviews()
    try:
        fill_missing_drafts()
    except Exception as e:
        print("drafts:", e, flush=True)
    push(build(with_reviews))


# ---------------------------------------------------------------- действия из приложения

def process_actions(with_reviews_on_refresh=True):
    r = store("get_actions")
    acts = r.get("actions") or []
    if not acts:
        return 0
    from bot.uzum import Uzum
    done, changed, full = [], False, False
    for a in acts:
        act, rid = a["action"], str(a["action"].get("review_id") or "")
        t = act.get("type")
        try:
            if t == "send_review":
                Uzum().reply(rid, act.get("text") or "")
                done_rv = next((x for x in (_last["reviews"] or []) if str(x["id"]) == rid), None)
                if done_rv:
                    _last["answered"] = [{**done_rv, "has_reply": True, "reply_text": act.get("text") or "",
                                          "reply_status": "SENT"}] + (_last.get("answered") or [])
                _last["reviews"] = [x for x in (_last["reviews"] or []) if str(x["id"]) != rid]
                tg.notify(f"✅ Ответ на отзыв #{rid} отправлен из мини-приложения")
                changed = True
            elif t == "skip_review":
                s = _settings()
                _save(skipped=(s.get("skipped", []) + [rid])[-2000:])
                changed = True
            elif t == "regenerate_review":
                _restore_reviews()
                rv = next((x for x in (_last["reviews"] or []) if str(x["id"]) == rid), None)
                if not rv:   # после перезапуска отзывы ещё не загружены — берём из последнего снимка
                    it = next((x for x in ((_last.get("snapshot") or {}).get("reviews", {}).get("items") or [])
                               if str(x["id"]) == rid), None)
                    if it:
                        rv = {"id": it["id"], "rating": it.get("rating"), "product": it.get("product", ""),
                              "characteristics": it.get("variant", ""), "customer": it.get("customer", ""),
                              "content": it.get("content", ""), "pros": it.get("pros", ""), "cons": it.get("cons", ""),
                              "has_reply": False}
                        _last["reviews"] = (_last["reviews"] or []) + [rv]
                if rv:
                    old = _settings().get("drafts", {}).get(rid, "")
                    if not _draft_review(rv, hint=old):
                        tg.notify(f"⚠️ ИИ не смог написать ответ на отзыв #{rid}: "
                                  f"{(_settings().get('draft_errors') or {}).get(rid, '')}")
                else:
                    s = _settings()
                    errs = s.get("draft_errors", {})
                    errs[rid] = "отзыв ещё не загружен — нажмите ↻ и попробуйте снова"
                    _save(draft_errors=errs)
                changed = True
            elif t in ("send_chat", "skip_chat", "regenerate_chat"):
                from bot import chats
                cid = str(act.get("chat_id") or "")
                chat = next((c for c in (_last["chats"] or []) if str(c["chat_id"]) == cid), None)
                if t == "send_chat":
                    chats.send(cid, act.get("text") or "")
                    _last["chats"] = [c for c in (_last["chats"] or []) if str(c["chat_id"]) != cid]
                    tg.notify("✅ Ответ покупателю отправлен из мини-приложения")
                elif t == "skip_chat" and chat:
                    s = _settings()
                    _save(chat_skipped=(s.get("chat_skipped", []) + [chat["msg_id"]])[-3000:])
                elif t == "regenerate_chat" and chat:
                    s = _settings()
                    d = s.get("chat_drafts", {})
                    d[chat["msg_id"]] = chats.draft(chat, hint=d.get(chat["msg_id"], ""))
                    _save(chat_drafts=d)
                changed = True
            elif t == "refresh":
                full = True
            elif t == "doc":
                from bot import docs
                docs.run_safe(str(act.get("kind") or ""), act.get("ref"))
        except Exception as e:
            tg.notify(f"⚠️ Мини-приложение: не получилось ({t} #{rid}): {e}")
        done.append(a["id"])
    store("ack_actions", ids=done)
    if full:
        sync(with_reviews=with_reviews_on_refresh)
    elif changed:
        push()
    return len(done)


def setup_menu_button():
    url = os.getenv("MINIAPP_URL")
    if not url:
        return
    tg.api("setChatMenuButton", chat_id=int(os.environ["TELEGRAM_CHAT_ID"]),
           menu_button={"type": "web_app", "text": "Магазин", "web_app": {"url": url}})


def send_open_button():
    tg.api("sendMessage", chat_id=os.environ["TELEGRAM_CHAT_ID"],
           text="📱 <b>Мини-приложение магазина</b>\nСводка, заказы, остатки и отзывы — в одном окне.",
           parse_mode="HTML",
           reply_markup={"inline_keyboard": [[{"text": "Открыть приложение", "style": "primary",
                                               "web_app": {"url": os.environ["MINIAPP_URL"]}}]]})
