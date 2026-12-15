"""Vercel: webhook Telegram-бота. Кнопки под черновиком и ответы своим текстом."""
import html
import json
import os
import sys
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot import tg  # noqa: E402


def handle(update):
    chat_ok = str(os.environ["TELEGRAM_CHAT_ID"])

    # --- нажата кнопка
    cq = update.get("callback_query")
    if cq:
        msg = cq.get("message") or {}
        if str(msg.get("chat", {}).get("id")) != chat_ok:
            return
        action, _, rid = (cq.get("data") or "").partition(":")
        _, reply, review = tg.parse_draft(msg.get("text", ""))
        try:
            if action == "send":
                from bot.uzum import Uzum
                Uzum().reply(rid, reply)
                done(msg, review, reply, "✅ Отправлено")
                tg.api("answerCallbackQuery", callback_query_id=cq["id"], text="Отправлено")
            elif action == "again":
                from bot.ai import write_reply
                new = write_reply(review, hint=reply)
                tg.api("editMessageText", chat_id=msg["chat"]["id"], message_id=msg["message_id"],
                       text=rebuild(review, new, rid), parse_mode="HTML", reply_markup=tg.buttons(rid))
                tg.api("answerCallbackQuery", callback_query_id=cq["id"], text="Новый вариант")
            elif action == "skip":
                done(msg, review, reply, "🙈 Пропущено")
                tg.api("answerCallbackQuery", callback_query_id=cq["id"], text="Пропущено")
        except Exception as e:
            tg.api("answerCallbackQuery", callback_query_id=cq["id"], text="Ошибка", show_alert=False)
            tg.notify(f"⚠️ Не получилось ({action} #{rid}): {e}")
        return

    # --- ответ своим текстом на сообщение-черновик
    m = update.get("message") or {}
    if str(m.get("chat", {}).get("id")) != chat_ok:
        return
    parent = m.get("reply_to_message")
    text = (m.get("text") or "").strip()
    if parent and text:
        rid, _, review = tg.parse_draft(parent.get("text", ""))
        if not rid:
            return
        try:
            from bot.uzum import Uzum
            Uzum().reply(rid, text)
            done(parent, review, text, "✅ Отправлен ваш вариант")
        except Exception as e:
            tg.notify(f"⚠️ Не получилось отправить #{rid}: {e}")
    elif text in ("/start", "/id"):
        tg.notify(f"Бот работает. Chat ID: {m['chat']['id']}")


def rebuild(review, reply, rid):
    return "\n".join([html.escape(review), "", tg.REPLY_MARK, html.escape(reply), "",
                      f"<code>ID: {rid}</code>",
                      "<i>Свой вариант: ответьте (reply) на это сообщение текстом.</i>"])


def done(msg, review, reply, status):
    tg.api("editMessageText", chat_id=msg["chat"]["id"], message_id=msg["message_id"],
           text=f"{html.escape(review)}\n\n{tg.REPLY_MARK}\n{html.escape(reply)}\n\n<b>{status}</b>",
           parse_mode="HTML")


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")
        if secret and self.headers.get("X-Telegram-Bot-Api-Secret-Token") != secret:
            self.send_response(403)
            self.end_headers()
            return
        length = int(self.headers.get("Content-Length", 0))
        try:
            handle(json.loads(self.rfile.read(length) or b"{}"))
        except Exception as e:  # Telegram не должен повторять запрос бесконечно
            print("webhook error:", e)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def do_GET(self):
        # Открыть /api/telegram?setup один раз: бот сам подключит webhook к этому адресу.
        msg = "Бот отзывов Uzum работает"
        if "setup" in self.path:
            url = f"https://{self.headers.get('Host')}/api/telegram"
            try:
                tg.api("setWebhook", url=url, allowed_updates=["message", "callback_query"],
                       secret_token=os.environ.get("TELEGRAM_WEBHOOK_SECRET", ""))
                msg = f"Webhook подключён: {url}"
            except Exception as e:
                msg = f"Ошибка: {e}"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(msg.encode())
