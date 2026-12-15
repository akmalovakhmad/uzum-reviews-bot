"""Обработка нажатий кнопок и сообщений в Telegram."""
import html
import os

from bot import tg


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
    parent = m.get("reply_to_message")
    if parent and text:
        rid, _, review = tg.parse_draft(parent.get("text", ""))
        if not rid:
            return
        try:
            from bot.uzum import Uzum
            Uzum().reply(rid, text)
            _done(parent, review, text, "✅ Отправлен ваш вариант")
        except Exception as e:
            tg.notify(f"⚠️ Не получилось отправить #{rid}: {e}")
        return
    cmd = text.split()[0].split("@")[0] if text.startswith("/") else ""
    if commands and cmd in commands:
        commands[cmd]()
    elif cmd == "/start":
        tg.notify("Бот отзывов Uzum работает.\n/check — проверить отзывы сейчас\n/status — состояние\n"
                  "/auto_on, /auto_off — автопроверка каждые 30 мин")


def _callback(cq):
    msg = cq.get("message") or {}
    if not _chat_ok(msg.get("chat", {})):
        return
    action, _, rid = (cq.get("data") or "").partition(":")
    text = msg.get("text", "")
    if any(mark in text for mark in ("✅ Отправлено", "🙈 Пропущено", "✅ Отправлен ваш вариант")):
        tg.api("answerCallbackQuery", callback_query_id=cq["id"], text="Уже обработано")
        return
    _, reply, review = tg.parse_draft(text)
    try:
        if action == "send":
            from bot.uzum import Uzum
            Uzum().reply(rid, reply)
            _done(msg, review, reply, "✅ Отправлено")
            tg.api("answerCallbackQuery", callback_query_id=cq["id"], text="Отправлено")
        elif action == "again":
            from bot.ai import write_reply
            new = write_reply(review, hint=reply)
            tg.api("editMessageText", chat_id=msg["chat"]["id"], message_id=msg["message_id"],
                   text=_rebuild(review, new, rid), parse_mode="HTML", reply_markup=tg.buttons(rid))
            tg.api("answerCallbackQuery", callback_query_id=cq["id"], text="Новый вариант")
        elif action == "skip":
            _done(msg, review, reply, "🙈 Пропущено")
            tg.api("answerCallbackQuery", callback_query_id=cq["id"], text="Пропущено")
    except Exception as e:
        tg.api("answerCallbackQuery", callback_query_id=cq["id"], text="Ошибка")
        tg.notify(f"⚠️ Не получилось ({action} #{rid}): {e}")


def _rebuild(review, reply, rid):
    return "\n".join([html.escape(review), "", tg.REPLY_MARK, html.escape(reply), "",
                      f"<code>ID: {rid}</code>",
                      "<i>Свой вариант: ответьте (reply) на это сообщение текстом.</i>"])


def _done(msg, review, reply, status):
    tg.api("editMessageText", chat_id=msg["chat"]["id"], message_id=msg["message_id"],
           text=f"{html.escape(review)}\n\n{tg.REPLY_MARK}\n{html.escape(reply)}\n\n<b>{status}</b>",
           parse_mode="HTML", reply_markup={"inline_keyboard": []})
