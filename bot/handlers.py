"""Обработка нажатий кнопок и сообщений в Telegram."""
import json
import os

from bot import tg

DONE_MARKS = ("✅ Отправлено", "🙈 Пропущено", "✅ Отправлен ваш вариант")
ICON_KEYS = ["send", "again", "skip", "copy"]
_waiting_icons = {"on": False}


def _chat_ok(chat):
    return str(chat.get("id")) == str(os.environ["TELEGRAM_CHAT_ID"])


def handle(update, commands=None):
    """commands: dict {"/check": fn, ...} — команды, которые обрабатывает сервис."""
    cq = update.get("callback_query")
    if cq:
        return _callback(cq)

    m = update.get("message") or {}
    if not _chat_ok(m.get("chat", {})):
        return
    text = (m.get("text") or "").strip()

    if _waiting_icons["on"] and not text.startswith("/"):
        return _save_icons(m)

    parent = m.get("reply_to_message")
    if parent and text and "CHAT:" in (parent.get("text") or ""):
        from bot import chats
        cid, _ = chats.parse(parent.get("text", ""))
        if any(mark in parent.get("text", "") for mark in DONE_MARKS):
            return
        try:
            chats.send(cid, text)
            _done_chat(parent, text, "✅ Отправлен ваш вариант")
            tg.react(m["chat"]["id"], m["message_id"], "👍")
        except Exception as ex:
            tg.notify(f"⚠️ Не получилось отправить в чат: {ex}")
        return
    if parent and text:
        rid, _, review = tg.parse_draft(parent.get("text", ""))
        if not rid:
            return
        try:
            from bot.uzum import Uzum
            Uzum().reply(rid, text)
            _done(parent, review, text, "✅ Отправлен ваш вариант")
            tg.react(m["chat"]["id"], m["message_id"], "👍")
        except Exception as ex:
            tg.notify(f"⚠️ Не получилось отправить #{rid}: {ex}")
        return

    cmd = text.split()[0].split("@")[0] if text.startswith("/") else ""
    if cmd == "/icons":
        _waiting_icons["on"] = True
        tg.send("🎨 <b>Свои эмодзи на кнопках</b> (нужен Telegram Premium)\n\n"
                "Пришлите одним сообщением 4 кастомных эмодзи по порядку:\n"
                "<blockquote>1 — «Отправить»\n2 — «Другой вариант»\n3 — «Пропустить»\n4 — «Копировать»</blockquote>"
                "Сбросить: /icons_reset")
    elif cmd == "/icons_reset":
        _set_icons({})
        tg.send("Эмодзи на кнопках сброшены — используются стандартные.")
    elif commands and cmd in commands:
        commands[cmd]()
    elif cmd == "/start":
        tg.send("👋 <b>Бот магазина на Uzum</b>\nВсе команды — в меню слева от поля ввода.")
    elif cmd:
        tg.send(f"🤔 Не знаю команду <code>{cmd}</code>. Если она новая — обновите бота на сервере:\n"
                "<code>cd /opt/uzum-bot &amp;&amp; git pull -q &amp;&amp; systemctl restart uzum-bot</code>")


def _save_icons(m):
    ids = [en["custom_emoji_id"] for en in (m.get("entities") or []) if en.get("type") == "custom_emoji"]
    _waiting_icons["on"] = False
    if not ids:
        tg.send("Не вижу кастомных эмодзи. Нужны именно эмодзи из Premium-наборов, а не обычные. "
                "Попробуйте снова: /icons")
        return
    _set_icons(dict(zip(ICON_KEYS, ids)))
    tg.send(f"✅ Сохранил {min(len(ids), 4)} эмодзи. Они появятся на кнопках у новых отзывов.")


def _set_icons(icons):
    try:
        s = json.loads(tg.SETTINGS.read_text())
    except Exception:
        s = {}
    s["icons"] = icons
    tg.SETTINGS.write_text(json.dumps(s))


def _callback(cq):
    msg = cq.get("message") or {}
    if not _chat_ok(msg.get("chat", {})):
        return
    action, _, rid = (cq.get("data") or "").partition(":")
    if action == "doc":
        from bot import docs
        kind, _, ref = rid.partition(":")
        tg.api("answerCallbackQuery", callback_query_id=cq["id"], text=f"⏳ {docs.KINDS.get(kind, 'Файл')}: готовлю PDF…")
        docs.run_safe(kind, ref)
        return
    text = msg.get("text", "")
    if any(mark in text for mark in DONE_MARKS):
        tg.api("answerCallbackQuery", callback_query_id=cq["id"], text="Уже обработано")
        return
    if action in ("csend", "cagain", "cskip"):
        return _chat_callback(cq, msg, action, rid, text)
    _, reply, review = tg.parse_draft(text)
    try:
        if action == "send":
            from bot.uzum import Uzum
            Uzum().reply(rid, reply)
            _done(msg, review, reply, "✅ Отправлено")
            tg.react(msg["chat"]["id"], msg["message_id"], "👍")
            tg.api("answerCallbackQuery", callback_query_id=cq["id"], text="✅ Ответ опубликован")
        elif action == "again":
            tg.api("answerCallbackQuery", callback_query_id=cq["id"], text="✍️ Пишу другой вариант…")
            from bot.ai import write_reply
            new = write_reply(review, hint=reply)
            tg.api("editMessageText", chat_id=msg["chat"]["id"], message_id=msg["message_id"],
                   text=tg.rebuild(review, new, rid), parse_mode="HTML",
                   reply_markup=tg.buttons(rid, new))
        elif action == "skip":
            _done(msg, review, reply, "🙈 Пропущено")
            tg.api("answerCallbackQuery", callback_query_id=cq["id"], text="Пропущено")
    except Exception as ex:
        try:
            tg.api("answerCallbackQuery", callback_query_id=cq["id"], text="Ошибка")
        except Exception:
            pass
        tg.notify(f"⚠️ Не получилось ({action} #{rid}): {ex}")


def _done(msg, review, reply, status):
    tg.api("editMessageText", chat_id=msg["chat"]["id"], message_id=msg["message_id"],
           text=tg.done_text(review, reply, status), parse_mode="HTML",
           reply_markup={"inline_keyboard": []})


def _done_chat(msg, reply, status):
    import html as _h
    head = (msg.get("text") or "").split("\n", 1)[0]
    tg.api("editMessageText", chat_id=msg["chat"]["id"], message_id=msg["message_id"],
           text=f"<b>{status}</b> · {_h.escape(head)}\n<blockquote expandable>{_h.escape(reply)}</blockquote>",
           parse_mode="HTML", reply_markup={"inline_keyboard": []})


def _chat_callback(cq, msg, action, chat_id, text):
    from bot import chats
    _, reply = chats.parse(text)
    try:
        if action == "csend":
            chats.send(chat_id, reply)
            _done_chat(msg, reply, "✅ Отправлено")
            tg.react(msg["chat"]["id"], msg["message_id"], "👍")
            tg.api("answerCallbackQuery", callback_query_id=cq["id"], text="✅ Ответ отправлен покупателю")
        elif action == "cskip":
            _done_chat(msg, reply, "🙈 Пропущено")
            tg.api("answerCallbackQuery", callback_query_id=cq["id"], text="Пропущено")
        elif action == "cagain":
            tg.api("answerCallbackQuery", callback_query_id=cq["id"], text="✍️ Пишу другой вариант…")
            chat = chats._settings().get("chat_cache", {}).get(chat_id)
            if not chat:
                tg.notify("Этот чат уже не в списке неотвеченных.")
                return
            new = chats.draft(chat, hint=reply)
            tg.api("editMessageText", chat_id=msg["chat"]["id"], message_id=msg["message_id"],
                   text=chats.card(chat, new), parse_mode="HTML", reply_markup=chats.buttons(chat_id, new))
    except Exception as ex:
        try:
            tg.api("answerCallbackQuery", callback_query_id=cq["id"], text="Ошибка")
        except Exception:
            pass
        tg.notify(f"⚠️ Чат: не получилось ({action}): {ex}")
