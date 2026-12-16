"""Постоянно работающий сервис на VPS.

Слушает Telegram (кнопки, ответы, команды) и каждые CHECK_MINUTES проверяет новые отзывы.
"""
import json
import os
import time
import traceback
from datetime import datetime
from pathlib import Path

from bot import tg
from bot.handlers import handle

CHECK_MINUTES = int(os.getenv("CHECK_MINUTES", "30"))
status = {"last_check": None, "last_result": "ещё не проверялось", "errors_in_row": 0}
SETTINGS = Path(__file__).resolve().parent.parent / ".settings.json"


ORDERS_MINUTES = int(os.getenv("ORDERS_MINUTES", "5"))


def settings():
    try:
        return json.loads(SETTINGS.read_text())
    except Exception:
        return {}


def set_setting(**kw):
    s = settings()
    s.update(kw)
    SETTINGS.write_text(json.dumps(s))


def auto_enabled():
    return bool(settings().get("auto", False))   # по умолчанию бот сам в кабинет не заходит


def set_auto(on):
    set_setting(auto=on)


# ---------------------------------------------------------------- Open API: заказы, продажи, остатки

def _openapi(fn):
    def wrapper():
        try:
            from bot.openapi import OpenApi
            fn(OpenApi())
        except Exception as e:
            tg.notify(f"⚠️ Open API: {e}")
    return wrapper


@_openapi
def cmd_orders(api):
    from bot.openapi import fmt_order
    orders = api.orders("CREATED")
    if not orders:
        tg.send("🛒 Новых заказов, ожидающих сборки, <b>нет</b>.")
        return
    tg.send(f"🛒 <b>Ждут сборки: {len(orders)}</b>")
    for o in orders[:10]:
        tg.send(fmt_order(o))


@_openapi
def cmd_labels(api):
    """Этикетки всех FBS-заказов «В сборке» (и новых) — PDF в чат."""
    import html
    orders = api.orders("PACKING") + api.orders("CREATED")
    if not orders:
        tg.send("🏷 Заказов для печати этикеток (новые и в сборке) <b>нет</b>.")
        return
    size = os.getenv("LABEL_SIZE", "LARGE")
    tg.send(f"🏷 Готовлю этикетки: {len(orders)} шт.…")
    ok, fails = 0, []
    for o in orders[:30]:
        oid = o.get("id")
        try:
            pdf = api.label(oid, size)
            items = ", ".join((i.get("skuTitle") or i.get("productTitle") or "")[:40] for i in (o.get("orderItems") or [])[:3])
            tg.send_document(f"label_{oid}.pdf", pdf, caption=f"🏷 Заказ <b>#{oid}</b>\n{html.escape(items)}")
            ok += 1
        except Exception as e:
            fails.append(f"#{oid}: {html.escape(str(e)[:150])}")
    msg = f"✅ Этикеток отправлено: {ok}"
    if fails:
        msg += "\n\n⚠️ Не получилось:\n" + "\n".join(fails[:5])
        msg += "\n\n<pre>" + html.escape(getattr(api, "last_raw", "")[:700]) + "</pre>"
    tg.send(msg)


@_openapi
def cmd_supplies(api):
    """FBS-поставки: акт поставки + этикетки всех заказов поставки, PDF в чат."""
    import html
    invs = api.invoices()
    if not invs:
        tg.send("🚚 Открытых FBS-поставок <b>нет</b>. Создайте поставку в кабинете: FBS заказы → «Создать поставку».")
        return
    size = os.getenv("LABEL_SIZE", "LARGE")
    for inv in invs[:5]:
        iid = inv.get("id")
        st = (inv.get("status") or {}).get("text") or (inv.get("status") or {}).get("value") or ""
        slot = inv.get("timeSlot") or {}
        point = (inv.get("dropOffPoint") or {}).get("address") or (inv.get("stock") or {}).get("address") or ""
        when = ""
        if slot.get("timeFrom"):
            try:
                a = datetime.fromisoformat(slot["timeFrom"].replace("Z", "+00:00")).astimezone()
                when = a.strftime("%d.%m %H:%M")
            except ValueError:
                when = slot["timeFrom"]
        head = (f"🚚 <b>Поставка №{inv.get('number') or iid}</b> · {html.escape(st)}\n"
                f"Заказов: {inv.get('numberOrders') or 0}" + (f" · сдать {when}" if when else "") +
                (f"\n📍 {html.escape(point)}" if point else ""))
        fails = []
        try:
            tg.send_document(f"akt_postavki_{inv.get('number') or iid}.pdf", api.invoice_act(iid), caption=head + "\n\n📄 Акт поставки")
        except Exception as e:
            tg.send(head)
            fails.append("акт: " + html.escape(str(e)[:150]))
        try:
            ids = api.invoice_orders(iid)
        except Exception as e:
            ids = []
            fails.append("заказы поставки: " + html.escape(str(e)[:150]))
        sent = 0
        for oid in ids[:40]:
            try:
                tg.send_document(f"label_{oid}.pdf", api.label(oid, size), caption=f"🏷 Заказ <b>#{oid}</b> · поставка №{inv.get('number') or iid}")
                sent += 1
            except Exception as e:
                fails.append(f"#{oid}: " + html.escape(str(e)[:120]))
        msg = f"✅ Поставка №{inv.get('number') or iid}: этикеток {sent} из {len(ids)}"
        if fails:
            msg += "\n⚠️ " + "\n⚠️ ".join(fails[:5]) + "\n<pre>" + html.escape(getattr(api, "last_raw", "")[:500]) + "</pre>"
        tg.send(msg)


@_openapi
def cmd_raworders(api):
    """Диагностика: сколько заказов FBS в каждом статусе и сколько заказов за 7 дней по финансам (все схемы)."""
    import html
    from datetime import datetime, timedelta
    lines = ["🔎 <b>Заказы — диагностика</b>", "", "<b>FBS/DBS (Open API):</b>"]
    for st in ("CREATED", "PACKING", "PENDING_DELIVERY", "DELIVERING", "DELIVERED", "COMPLETED", "CANCELED"):
        try:
            lines.append(f"<code>{st:<17}</code> {len(api.orders(st))}")
        except Exception as e:
            lines.append(f"<code>{st:<17}</code> ошибка: {html.escape(str(e)[:120])}")
    try:
        api.orders("PACKING")
        lines += ["", "<b>Ответ Uzum на «В сборке» (PACKING):</b>",
                  "<pre>" + html.escape(getattr(api, "last_raw", "")[:1200]) + "</pre>"]
        lines.append("Магазины: " + html.escape(str(api.shop_ids())))
    except Exception as e:
        lines.append("PACKING: " + html.escape(str(e)[:200]))
    try:
        now = datetime.now()
        items = api.sales(now - timedelta(days=7), now)
        ids = {i.get("orderId") for i in items}
        schemes = {}
        for i in items:
            k = str(i.get("scheme") or i.get("orderType") or "?")
            schemes[k] = schemes.get(k, 0) + 1
        lines += ["", f"<b>Все заказы за 7 дней (финансы):</b> {len(ids)}",
                  "Позиции по схемам: " + (", ".join(f"{k}: {v}" for k, v in schemes.items()) or "нет")]
        if items:
            lines += ["", "<b>Пример позиции:</b>",
                      "<pre>" + html.escape(json.dumps(items[0], ensure_ascii=False)[:600]) + "</pre>"]
    except Exception as e:
        lines.append("Финансы: ошибка " + html.escape(str(e)[:200]))
    tg.send("\n".join(lines))


def _sales(api, days_back):
    from bot.openapi import sales_report
    text, revenue = sales_report(api, days_back)
    tg.send(text, effect=tg.EFFECT_FIRE if revenue > 0 else None)


@_openapi
def cmd_sales(api):
    _sales(api, 0)


@_openapi
def cmd_yesterday(api):
    _sales(api, 1)


@_openapi
def cmd_stocks(api):
    from bot.openapi import stocks_report
    tg.send(stocks_report(api))


def cmd_sheet():
    if not os.getenv("SHEETS_WEBHOOK_URL"):
        tg.send("📗 <b>Google Таблица ещё не подключена</b>\n"
                "Нужна строка <code>SHEETS_WEBHOOK_URL</code> в .env — инструкцию пришлёт Claude.")
        return
    tg.send("📗 Обновляю таблицу закончившихся товаров…")
    try:
        from bot import stocksheet
        n = stocksheet.push()
        tg.send(f"📗 <b>Таблица обновлена</b>: закончилось <b>{n}</b> SKU."
                + (f"\n<a href=\"{os.getenv('SHEET_URL')}\">Открыть таблицу</a>" if os.getenv("SHEET_URL") else ""))
    except Exception as ex:
        tg.notify(f"⚠️ Google Таблица: {ex}")


def sheet_auto():
    if not os.getenv("SHEETS_WEBHOOK_URL"):
        return
    try:
        from bot import stocksheet
        stocksheet.push()
    except Exception as ex:
        print("sheet push:", ex, flush=True)


@_openapi
def cmd_rawsales(api):
    import json as _j
    from bot.openapi import today_range
    start, end = today_range(1)
    items = api.sales(start, today_range(0)[1])
    if not items:
        tg.notify("За сегодня и вчера позиций продаж нет.")
        return
    for i in items[:3]:
        clean = {k: v for k, v in i.items() if k not in ("productImage",)}
        tg.notify("🔎 Позиция продажи (как её отдаёт Uzum):\n" + _j.dumps(clean, ensure_ascii=False, indent=1)[:3500])


@_openapi
def cmd_rawphoto(api):
    import json as _j
    prods = api.products()[:1]
    if not prods:
        tg.notify("Товаров не найдено.")
        return
    p = prods[0]
    keys = ("image", "previewImg", "productImage", "photo")
    out = {k: p.get(k) for k in keys if k in p}
    sku = (p.get("skuList") or [{}])[0]
    out["skuList[0]"] = {k: sku.get(k) for k in ("previewImage", "image", "photo", "photoKey") if k in sku}
    from bot.openapi import photo_url
    from bot.miniapp import _image
    out["итоговая ссылка"] = _image(sku, p)
    tg.notify("🖼 Фото в карточке товара (как отдаёт Uzum):\n" + _j.dumps(out, ensure_ascii=False, indent=1)[:3500])


def cmd_chats():
    tg.send("💬 Проверяю чаты…")
    try:
        from bot import chats
        chats.check_new(notify_empty=True)
    except Exception as ex:
        tg.notify(f"⚠️ Чаты: {ex}")


def chats_auto():
    try:
        from bot import chats
        chats.check_new()
    except Exception as ex:
        print("chats:", ex, flush=True)


def cmd_rawchat():
    import json as _j
    try:
        from bot import chats
        tg.notify("🔎 Формат чатов (без текста переписки):\n" + _j.dumps(chats.raw_report(), ensure_ascii=False, indent=1)[:3800])
        tg.notify("Сейчас без ответа (как видит бот): " + str(len(chats.unanswered())))
    except Exception as ex:
        tg.notify(f"⚠️ Чаты: {ex}")


@_openapi
def cmd_top(api):
    import html as _h
    from bot import miniapp
    from bot.openapi import money
    periods, _ = miniapp._sales(api)
    rows = periods["d7"].get("top") or []
    if not rows:
        tg.send("🏆 За 7 дней продаж не было.")
        return
    medals = ["🥇", "🥈", "🥉"] + [f"{n}." for n in range(4, 16)]
    lines = [f"{medals[n]} <b>{_h.escape(r['title'][:50])}</b>\n    {r['qty']} шт. · {money(r['revenue'])} · {r['share']}%"
             for n, r in enumerate(rows[:10])]
    tg.send("🏆 <b>Топ товаров за 7 дней</b>\n\n" + "\n".join(lines), effect=tg.EFFECT_FIRE)


def cmd_app():
    from bot import miniapp
    if not os.getenv("MINIAPP_URL"):
        tg.send("📱 Мини-приложение ещё не подключено (нет MINIAPP_URL в .env).")
        return
    miniapp.send_open_button()


def miniapp_sync():
    from bot import miniapp
    if not miniapp.enabled():
        return
    try:
        # Open API — каждые MINIAPP_MINUTES; кабинет (отзывы, чаты) — не чаще раза в CABINET_MINUTES
        due = time.time() - status.get("cabinet_at", 0) >= int(os.getenv("CABINET_MINUTES", "30")) * 60
        use_cabinet = os.getenv("MINIAPP_CABINET", "1") == "1" and due
        miniapp.sync(with_reviews=use_cabinet)
        if use_cabinet:
            status["cabinet_at"] = time.time()
        errs = miniapp._last.get("build_errors") or []
        status["app_sync"] = datetime.now().strftime("%d.%m %H:%M") + (" (частично: " + "; ".join(errs)[:200] + ")" if errs else " — ок")
    except Exception as ex:
        print("miniapp sync:", ex, flush=True)
        status["app_sync"] = datetime.now().strftime("%d.%m %H:%M") + " — ошибка: " + str(ex)[:200]


def miniapp_actions():
    from bot import miniapp
    if not miniapp.enabled():
        return
    try:
        miniapp.process_actions()
    except Exception as ex:
        print("miniapp actions:", ex, flush=True)


def notify_on():
    set_setting(notify=True)
    tg.notify(f"🔔 Уведомления о новых заказах включены (проверка каждые {ORDERS_MINUTES} мин, "
              "через официальный Open API). Выключить: /notify_off")
    check_new_orders(silent_first=True)


def notify_off():
    set_setting(notify=False)
    tg.notify("🔕 Уведомления о новых заказах выключены. Включить: /notify_on")


def check_new_orders(silent_first=False):
    """Новые заказы (CREATED), которых ещё не видели — сообщением в Telegram."""
    try:
        from bot.openapi import OpenApi, fmt_order
        orders = OpenApi().orders("CREATED")
    except Exception as e:
        print("orders error:", e, flush=True)
        return
    seen = set(map(str, settings().get("seen_orders", [])))
    new = [o for o in orders if str(o.get("id")) not in seen]
    if new and not (silent_first and not seen):
        for o in new[:10]:
            tg.send("🆕 <b>Новый заказ!</b>\n" + fmt_order(o), effect=tg.EFFECT_PARTY)
    elif new and silent_first and not seen:
        tg.notify(f"Сейчас ожидают сборки: {len(orders)}. О новых заказах сообщу.")
    set_setting(seen_orders=(list(seen | {str(o.get('id')) for o in orders}))[-500:])


def check():
    import run
    try:
        result = run.run()
        status["last_result"] = result
        status["errors_in_row"] = 0
    except Exception as e:
        status["errors_in_row"] += 1
        status["last_result"] = f"ошибка: {e}"
        print("check error:", e, flush=True)
        traceback.print_exc()
        if status["errors_in_row"] in (1, 5, 20):   # не спамим одной и той же ошибкой
            tg.notify(f"⚠️ Проверка отзывов не удалась: {e}")
    status["last_check"] = datetime.now().strftime("%d.%m %H:%M")


def show_status():
    mode = (f"автопроверка ВКЛ, каждые {CHECK_MINUTES} мин." if auto_enabled()
            else "автопроверка ВЫКЛ — захожу в Uzum только по /check")
    tg.notify(f"Последняя проверка: {status['last_check'] or '—'}\n"
              f"Результат: {status['last_result']}\nРежим: {mode}\n"
              f"Мини-приложение: {status.get('app_sync') or 'ещё не обновлялось'}")


def auto_on():
    set_auto(True)
    tg.notify(f"▶️ Автопроверка включена: каждые {CHECK_MINUTES} мин. Выключить: /auto_off")


def auto_off():
    set_auto(False)
    tg.notify("⏸ Автопроверка выключена. В Uzum захожу только по команде /check. Включить: /auto_on")


def manual_check():
    tg.notify("Проверяю отзывы…")
    check()
    show_status()


def chat_probe():
    tg.notify("Ищу адреса чатов (только чтение, ~30 сек)…")
    try:
        from bot.chatprobe import run_probe
        run_probe()
    except Exception as e:
        tg.notify(f"⚠️ Поиск чатов: {e}")


def _code_version():
    """Версия кода = коммит git (меняется только при обновлении бота)."""
    root = Path(__file__).resolve().parent.parent / ".git"
    try:
        head = (root / "HEAD").read_text().strip()
        if head.startswith("ref:"):
            ref = root / head.split(" ", 1)[1]
            return ref.read_text().strip() if ref.exists() else head
        return head
    except Exception:
        return "unknown"


def _startup_message():
    """Приветствие — только после обновления кода. Частые перезапуски — одно предупреждение."""
    st = settings()
    now = time.time()
    starts = [t for t in st.get("starts", []) if now - t < 15 * 60] + [now]
    set_setting(starts=starts[-10:])
    version = _code_version()
    try:
        if version != st.get("started_version"):
            set_setting(started_version=version)
            mode = "автопроверка ВКЛ" if auto_enabled() else "автопроверка ВЫКЛ, в Uzum захожу только по /check"
            tg.send(f"🟢 <b>Бот Uzum обновлён и запущен</b>\n<i>{mode}</i>\n\n"
                    "Все команды — в меню слева от поля ввода, приложение — кнопка «Магазин».")
        elif len(starts) >= 3 and not st.get("restart_warned_at", 0) > now - 3600:
            set_setting(restart_warned_at=now)
            tg.send(f"⚠️ Бот перезапустился {len(starts)} раз за 15 минут — похоже, он падает. "
                    "Пришлите Claude вывод команды на сервере:\n<code>journalctl -u uzum-bot -n 40 --no-pager</code>")
    except Exception as e:
        print("startup message:", e, flush=True)


def _safe(fn, *a):
    try:
        fn(*a)
    except Exception as e:   # одна сломанная задача не роняет весь бот
        print(f"{getattr(fn, '__name__', fn)} error:", e, flush=True)
        traceback.print_exc()


def main():
    commands = {"/check": manual_check, "/status": show_status, "/chatprobe": chat_probe,
                "/auto_on": auto_on, "/auto_off": auto_off,
                "/orders": cmd_orders, "/sales": cmd_sales, "/yesterday": cmd_yesterday,
                "/stocks": cmd_stocks, "/notify_on": notify_on, "/notify_off": notify_off,
                "/sheet": cmd_sheet, "/app": cmd_app, "/rawsales": cmd_rawsales, "/raworders": cmd_raworders, "/labels": cmd_labels, "/supplies": cmd_supplies, "/rawphoto": cmd_rawphoto,
                "/chats": cmd_chats, "/rawchat": cmd_rawchat,
                "/top": cmd_top}
    try:   # меню команд у кнопки «/» в Telegram
        tg.api("setMyCommands", commands=[
            {"command": "app", "description": "Открыть мини-приложение магазина"},
            {"command": "orders", "description": "Новые заказы, ожидающие сборки"},
            {"command": "supplies", "description": "FBS-поставки: акт + этикетки (PDF)"},
            {"command": "labels", "description": "Этикетки FBS-заказов (PDF)"},
            {"command": "raworders", "description": "Диагностика заказов"},
            {"command": "sales", "description": "Продажи за сегодня"},
            {"command": "yesterday", "description": "Продажи за вчера"},
            {"command": "top", "description": "Топ товаров по продажам за 7 дней"},
            {"command": "stocks", "description": "Остатки: что закончилось и заканчивается"},
            {"command": "sheet", "description": "Обновить таблицу закончившихся товаров"},
            {"command": "notify_on", "description": "Уведомлять о новых заказах"},
            {"command": "notify_off", "description": "Не уведомлять о новых заказах"},
            {"command": "chats", "description": "Сообщения покупателей без ответа"},
            {"command": "check", "description": "Проверить отзывы сейчас"},
            {"command": "status", "description": "Последняя проверка и режим"},
            {"command": "auto_on", "description": "Включить автопроверку (каждые 30 мин)"},
            {"command": "auto_off", "description": "Выключить автопроверку"},
            {"command": "chatprobe", "description": "Поиск адресов чатов (только чтение)"},
            {"command": "icons", "description": "Свои Premium-эмодзи на кнопках"},
        ])
    except Exception as e:
        print("setMyCommands:", e, flush=True)
    try:
        tg.api("deleteWebhook")          # используем опрос, а не webhook
    except Exception as e:
        print("deleteWebhook:", e, flush=True)
    _startup_message()
    offset = None
    next_check = time.time() + CHECK_MINUTES * 60   # при запуске сам не заходит
    next_orders = time.time() + 30
    next_sheet = time.time() + 120
    next_app = time.time() + 15
    next_chats = time.time() + 60
    next_actions = time.time() + 40
    try:
        from bot import miniapp
        miniapp.setup_menu_button()
    except Exception as ex:
        print("menu button:", ex, flush=True)
    while True:
        if time.time() >= next_app:
            _safe(miniapp_sync)   # данные для мини-приложения
            next_app = time.time() + int(os.getenv("MINIAPP_MINUTES", "10")) * 60
        if time.time() >= next_chats:
            if auto_enabled():
                _safe(chats_auto)   # новые сообщения покупателей — вместе с автопроверкой отзывов
            next_chats = time.time() + int(os.getenv("CHAT_MINUTES", "15")) * 60
        if time.time() >= next_actions:
            _safe(miniapp_actions)   # нажатия кнопок в мини-приложении
            next_actions = time.time() + 30
        if time.time() >= next_sheet:
            _safe(sheet_auto)   # таблица закончившихся товаров — раз в 2 часа
            next_sheet = time.time() + 2 * 3600
        if time.time() >= next_orders:
            if settings().get("notify"):
                _safe(check_new_orders)
            next_orders = time.time() + ORDERS_MINUTES * 60
        if time.time() >= next_check:
            if auto_enabled():
                _safe(check)
            next_check = time.time() + CHECK_MINUTES * 60
        try:
            wait = max(1, min(50, int(min(next_check, next_orders, next_sheet, next_app, next_actions, next_chats) - time.time())))
            params = {"timeout": wait, "allowed_updates": ["message", "callback_query"]}
            if offset:
                params["offset"] = offset
            for upd in tg.api("getUpdates", **params):
                offset = upd["update_id"] + 1
                try:
                    handle(upd, commands)
                except Exception as e:
                    print("handle error:", e, flush=True)
        except Exception as e:
            print("poll error:", e, flush=True)
            time.sleep(10)


if __name__ == "__main__":
    main()
