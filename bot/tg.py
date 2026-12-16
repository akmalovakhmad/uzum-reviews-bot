"""Telegram: оформление сообщений и кнопок (Bot API 9.4+).

- цветные кнопки (style: success / primary / danger) и кастомные эмодзи на кнопках
  (icon_custom_emoji_id — работает, если у владельца бота Telegram Premium);
- кнопка «Копировать» (copy_text);
- раскрывающиеся цитаты <blockquote expandable>;
- анимированные эффекты сообщений (message_effect_id) в личном чате.
"""
import html
import json
import os
import re
from pathlib import Path

import httpx

REPLY_MARK = "✍️ Ответ:"
SETTINGS = Path(__file__).resolve().parent.parent / ".settings.json"

# Эффекты сообщений Telegram (анимация при получении)
EFFECT_FIRE = "5104841245755180586"     # 🔥
EFFECT_PARTY = "5046509860389126442"    # 🎉
EFFECT_LIKE = "5107584321108051014"     # 👍

e = html.escape


def api(method, **payload):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    timeout = int(payload.get("timeout", 0)) + 30
    r = httpx.post(f"https://api.telegram.org/bot{token}/{method}", json=payload, timeout=timeout)
    data = r.json()
    if data.get("ok"):
        return data["result"]
    desc = str(data.get("description", ""))
    if "message is not modified" in desc:
        return None   # сообщение уже в нужном виде (повторное нажатие) — это не ошибка
    # если новинка не поддерживается — повторяем без неё, а не падаем
    low = desc.lower()
    if "message_effect_id" in payload and "effect" in low:
        return api(method, **{k: v for k, v in payload.items() if k != "message_effect_id"})
    if "reply_markup" in payload and ("button" in low or "emoji" in low or "style" in low):
        plain = _plain_markup(payload["reply_markup"])
        if plain != payload["reply_markup"]:
            return api(method, **{**payload, "reply_markup": plain})
    raise RuntimeError(f"Telegram {method}: {desc or data}")


def _plain_markup(markup):
    rows = []
    for row in markup.get("inline_keyboard", []):
        rows.append([{k: v for k, v in b.items() if k not in ("style", "icon_custom_emoji_id")} for b in row])
    return {"inline_keyboard": rows}


def icons():
    """Кастомные эмодзи для кнопок, заданные командой /icons (нужен Premium у владельца бота)."""
    try:
        return json.loads(SETTINGS.read_text()).get("icons", {})
    except Exception:
        return {}


FALLBACK = {"send": "✅", "again": "🔄", "skip": "🙈", "copy": "📋"}


def button(text, data=None, style=None, icon=None, copy=None):
    ic = icons().get(icon) if icon else None
    # без своего Premium-эмодзи — обычный эмодзи в подписи кнопки
    b = {"text": text if ic or not icon else f"{FALLBACK.get(icon, '')} {text}".strip()}
    if copy is not None:
        b["copy_text"] = {"text": copy[:256]}
    else:
        b["callback_data"] = data
    if style:
        b["style"] = style
    if ic:
        b["icon_custom_emoji_id"] = ic
    return b


def buttons(review_id, reply=""):
    rows = [[
        button("Отправить", f"send:{review_id}", "success", "send"),
        button("Другой вариант", f"again:{review_id}", "primary", "again"),
    ], [
        button("Пропустить", f"skip:{review_id}", "danger", "skip"),
    ]]
    if reply:
        rows[1].append(button("Копировать", copy=reply, icon="copy"))
    return {"inline_keyboard": rows}


def stars(rating):
    try:
        n = max(0, min(5, int(float(rating or 0))))
    except (TypeError, ValueError):
        n = 0
    return "★" * n + "☆" * (5 - n)


def draft_text(rv, reply):
    head = [f"{stars(rv['rating'])}  <b>{e(str(rv['rating']))}/5</b> · <b>{e(str(rv['product'])[:90])}</b>"]
    if rv.get("characteristics"):
        head.append(f"<i>{e(str(rv['characteristics'])[:60])}</i>")
    if rv.get("customer"):
        head.append(f"👤 {e(str(rv['customer']))}")
    body = []
    if rv.get("pros"):
        body.append(f"➕ {e(str(rv['pros'])[:500])}")
    if rv.get("cons"):
        body.append(f"➖ {e(str(rv['cons'])[:500])}")
    body.append(f"💬 {e(str(rv['content'])[:900])}" if rv.get("content") else "💬 без текста, только оценка")
    quote = "<blockquote expandable>" if sum(len(x) for x in body) > 250 else "<blockquote>"
    return "\n".join(head) + f"\n{quote}" + "\n".join(body) + "</blockquote>" + _reply_block(reply, rv["id"])


def _reply_block(reply, rid):
    return (f"\n<b>{REPLY_MARK}</b>\n<blockquote>{e(reply)}</blockquote>\n"
            f"<code>ID: {rid}</code>\n<i>Свой вариант — ответьте на это сообщение (reply).</i>")


def rebuild(review_plain, reply, rid):
    """Перерисовать черновик из текста сообщения (после «Другой вариант»)."""
    lines = review_plain.strip().splitlines()
    head, body = lines[:1], lines[1:]
    return (f"<b>{e(chr(10).join(head))}</b>\n<blockquote>{e(chr(10).join(body))}</blockquote>"
            + _reply_block(reply, rid))


def done_text(review_plain, reply, status):
    first = review_plain.strip().splitlines()[0] if review_plain.strip() else ""
    return (f"<b>{status}</b> · {e(first)}\n"
            f"<blockquote expandable>{e(review_plain.strip())}\n\n{REPLY_MARK}\n{e(reply)}</blockquote>")


def send(text, markup=None, effect=None, chat_id=None):
    payload = {"chat_id": chat_id or os.environ["TELEGRAM_CHAT_ID"], "text": text[:4096],
               "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}}
    if markup:
        payload["reply_markup"] = markup
    if effect:
        payload["message_effect_id"] = effect
    return api("sendMessage", **payload)


def send_draft(rv, reply):
    return send(draft_text(rv, reply), markup=buttons(rv["id"], reply))


def notify(text, html_mode=False, effect=None):
    if html_mode:
        return send(text, effect=effect)
    return api("sendMessage", chat_id=os.environ["TELEGRAM_CHAT_ID"], text=text[:4000],
               link_preview_options={"is_disabled": True})


def react(chat_id, message_id, emoji="👍"):
    try:
        api("setMessageReaction", chat_id=chat_id, message_id=message_id,
            reaction=[{"type": "emoji", "emoji": emoji}])
    except Exception:
        pass


def parse_draft(message_text):
    """Из текста сообщения-черновика достаёт (review_id, ответ, отзыв_для_ИИ)."""
    m = re.search(r"ID: (\S+)", message_text or "")
    rid = m.group(1) if m else None
    reply, review = "", message_text or ""
    if REPLY_MARK in review:
        review, rest = review.split(REPLY_MARK, 1)
        reply = rest.split("ID:", 1)[0].strip()
    return rid, reply, review.strip()


def send_document(filename, content, caption=None, chat_id=None):
    """Отправить файл (например, PDF с этикетками) в чат владельца."""
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    data = {"chat_id": chat_id or os.environ["TELEGRAM_CHAT_ID"]}
    if caption:
        data.update(caption=caption, parse_mode="HTML")
    r = httpx.post(f"https://api.telegram.org/bot{token}/sendDocument", data=data,
                   files={"document": (filename, content, "application/pdf")}, timeout=60)
    res = r.json()
    if not res.get("ok"):
        raise RuntimeError("Telegram sendDocument: " + str(res.get("description")))
    return res["result"]
