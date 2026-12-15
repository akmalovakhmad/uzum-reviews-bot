"""Telegram: отправка черновиков с кнопками и разбор сообщений."""
import html
import os
import re

import httpx

REPLY_MARK = "✍️ Ответ:"


def api(method, **payload):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    timeout = int(payload.get("timeout", 0)) + 30
    r = httpx.post(f"https://api.telegram.org/bot{token}/{method}", json=payload, timeout=timeout)
    data = r.json()
    if not data.get("ok") and "message is not modified" in str(data.get("description", "")):
        return None   # сообщение уже в нужном виде (повторное нажатие) — это не ошибка
    if not data.get("ok"):
        raise RuntimeError(f"Telegram {method}: {data}")
    return data["result"]


def buttons(review_id):
    return {"inline_keyboard": [[
        {"text": "✅ Отправить", "callback_data": f"send:{review_id}"},
        {"text": "🔄 Другой", "callback_data": f"again:{review_id}"},
        {"text": "🙈 Пропустить", "callback_data": f"skip:{review_id}"},
    ]]}


def draft_text(rv, reply):
    e = html.escape
    stars = "⭐" * max(0, min(5, int(float(rv["rating"] or 0))))
    lines = [f"{stars} <b>{rv['rating']}/5</b> · {e(str(rv['product'])[:80])}"]
    if rv["customer"]:
        lines.append(f"👤 {e(str(rv['customer']))}")
    if rv["pros"]:
        lines.append(f"➕ {e(str(rv['pros'])[:400])}")
    if rv["cons"]:
        lines.append(f"➖ {e(str(rv['cons'])[:400])}")
    lines.append(f"💬 {e(str(rv['content'])[:800])}" if rv["content"] else "💬 <i>без текста</i>")
    lines += ["", REPLY_MARK, e(reply), "", f"<code>ID: {rv['id']}</code>",
              "<i>Свой вариант: ответьте (reply) на это сообщение текстом.</i>"]
    return "\n".join(lines)


def send_draft(rv, reply):
    return api("sendMessage", chat_id=os.environ["TELEGRAM_CHAT_ID"], text=draft_text(rv, reply),
               parse_mode="HTML", reply_markup=buttons(rv["id"]))


def notify(text):
    return api("sendMessage", chat_id=os.environ["TELEGRAM_CHAT_ID"], text=text[:4000])


def parse_draft(message_text):
    """Из текста сообщения-черновика достаёт (review_id, ответ, отзыв_для_ИИ)."""
    m = re.search(r"ID: (\S+)", message_text or "")
    rid = m.group(1) if m else None
    reply, review = "", message_text or ""
    if REPLY_MARK in review:
        review, rest = review.split(REPLY_MARK, 1)
        reply = rest.split("ID:", 1)[0].strip()
    return rid, reply, review.strip()
