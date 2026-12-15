"""Чаты с покупателями (раздел «Общение → Чаты» кабинета seller.uzum.uz).

API найдено в модуле кабинета uz-chats.js:
  GET  https://api.uzum.uz/api/chat/v1/chats/getUserSellersChats?page&size&shopId&onlyUnanswered=true
  GET  https://api.uzum.uz/api/chat/v1/chats/{id}
  WebSocket STOMP wss://api.uzum.uz/api/chat/ws?access_token=…  → SEND /app/private/sendMsg
       {"command":"SEND_MSG","identifier":<uuid>,"chat":{"id":<chatId>,"messages":[{"content":[{"type":"TEXT","data":<текст>}]}]}}
Ответы покупателям уходят ТОЛЬКО после нажатия «Отправить» в Telegram.
"""
import html
import json
import os
import time
import uuid
from datetime import datetime

import httpx

from bot import tg

BASE = "https://api.uzum.uz/api/chat/v1/chats"
WS_URL = os.getenv("CHAT_WS_URL", "wss://api.uzum.uz/api/chat/ws")
CHAT_MARK = "CHAT:"
SYSTEM_HINTS = ("SUPPORT", "SYSTEM", "ADMIN", "NOTIF", "BROADCAST", "UZUM", "MODERATOR")


def _settings():
    try:
        return json.loads(tg.SETTINGS.read_text())
    except Exception:
        return {}


def _save(**kw):
    s = _settings()
    s.update(kw)
    tg.SETTINGS.write_text(json.dumps(s))


def _session():
    from bot.uzum import Uzum
    uz = Uzum()
    token = uz.http.headers["Authorization"].split(" ", 1)[1]
    shops = [x["id"] for x in uz.shops()]
    return token, shops


def _get(token, path, **params):
    r = httpx.get(BASE + path, params=params, timeout=20,
                  headers={"Authorization": f"Bearer {token}", "Accept": "application/json",
                           "Origin": "https://seller.uzum.uz", "Referer": "https://seller.uzum.uz/"})
    if r.status_code >= 400:
        raise RuntimeError(f"чаты: HTTP {r.status_code} {r.text[:150]}")
    return r.json()


def _str(v):
    if isinstance(v, str):
        return v
    if isinstance(v, dict):
        for k in ("text", "value", "data", "message", "body", "caption"):
            if v.get(k):
                return _str(v[k])
    return ""


def _text(msg):
    content = msg.get("content")
    if isinstance(content, str):
        return content.strip()
    parts = []
    for c in content or []:
        if isinstance(c, str):
            parts.append(c)
        elif isinstance(c, dict):
            t = str(c.get("type") or "TEXT").upper()
            txt = _str(c.get("data")) or _str(c)
            if txt and t in ("TEXT", "MARKDOWN", "HTML", "PLAIN"):
                parts.append(txt)
            elif t in ("IMAGE", "PHOTO", "PICTURE"):
                parts.append("[фото]")
            elif t in ("FILE", "DOCUMENT", "VIDEO", "AUDIO", "VOICE"):
                parts.append(f"[{t.lower()}]")
            elif txt:
                parts.append(txt)
            elif t in ("PRODUCT", "SKU", "ORDER"):
                parts.append(f"[{t.lower()}]")
    if not parts:
        parts.append(_str(msg.get("text")) or _str(msg.get("message")))
    return "\n".join(p for p in parts if p).strip()


def _member(chat, account_id):
    return next((m for m in chat.get("members") or [] if m.get("accountId") == account_id), {})


def _is_system(chat):
    kind = str(chat.get("type") or "").upper()
    roles = " ".join(str(m.get("role") or "").upper() for m in chat.get("members") or [])
    return any(h in kind for h in SYSTEM_HINTS) or any(h in roles for h in ("SUPPORT", "SYSTEM", "ADMIN", "MODERATOR"))


def unanswered():
    """Чаты без ответа, где последнее сообщение — от покупателя."""
    token, shops = _session()
    out = []
    for shop in shops:
        j = _get(token, "/getUserSellersChats", page=0, size=50, shopId=shop, onlyUnanswered="true")
        for chat in j.get("data") or []:
            if _is_system(chat):
                continue
            msgs = chat.get("messages") or []
            if not msgs:
                continue
            last = max(msgs, key=lambda m: m.get("createdAt") or 0)
            sender_id = (last.get("sender") or {}).get("accountId")
            if sender_id is not None and sender_id == chat.get("actorId"):
                continue   # последнее сообщение наше
            customer = _member(chat, sender_id) if sender_id is not None else {}
            text = _text(last) or "[сообщение без текста]"
            out.append({"chat_id": chat.get("id"), "msg_id": last.get("msgId"), "name": chat.get("name") or "",
                        "customer": customer.get("name") or "Покупатель", "text": text,
                        "time": datetime.fromtimestamp(last.get("createdAt") or time.time()).strftime("%d.%m %H:%M"),
                        "history": [(("Покупатель" if (m.get("sender") or {}).get("accountId") != chat.get("actorId")
                                      else "Магазин"), _text(m)) for m in sorted(msgs, key=lambda m: m.get("createdAt") or 0)][-6:]})
    return out


CHAT_SYSTEM = """Ты — менеджер магазина «{shop}» на Uzum Market. Отвечаешь покупателю в чате магазина.
- Язык ответа = язык покупателя (узбекский латиницей/кириллицей или русский). Вежливо, на «вы», коротко: 1–3 предложения.
- Отвечай только по существу вопроса. НЕ выдумывай факты: наличие, сроки, состав, цены, акции. Если для ответа нужны данные,
  которых нет в переписке, честно скажи, что уточнишь и вернёшься с ответом, или задай уточняющий вопрос.
- Не обещай возврат, обмен, скидки, компенсации. Не давай контакты вне Uzum.
{extra}
Выведи только текст ответа."""


def draft(chat, hint=""):
    import anthropic
    shop = os.getenv("SHOP_NAME", "наш магазин")
    extra = os.getenv("CHAT_EXTRA_RULES") or os.getenv("AI_EXTRA_RULES", "")
    convo = "\n".join(f"{who}: {txt}" for who, txt in chat["history"] if txt)
    prompt = f"Чат: {chat['name']}\nПокупатель: {chat['customer']}\n\nПереписка:\n{convo}"
    if hint:
        prompt += f"\n\nНапиши другой вариант, не похожий на этот: {hint}"
    msg = anthropic.Anthropic().messages.create(
        model=os.getenv("AI_MODEL", "claude-haiku-5-5"), max_tokens=500,
        system=CHAT_SYSTEM.format(shop=shop, extra=("Дополнительно:\n" + extra) if extra else ""),
        messages=[{"role": "user", "content": prompt}])
    return "".join(b.text for b in msg.content if b.type == "text").strip().strip('"«»')[:900]


# ---------------------------------------------------------------- Telegram

def card(chat, reply):
    e = html.escape
    hist = "\n".join(f"{'👤' if who == 'Покупатель' else '🏪'} {e(txt[:400])}" for who, txt in chat["history"][-4:] if txt)
    return (f"💬 <b>{e(chat['customer'])}</b> · {e(chat['time'])}\n"
            + (f"<i>{e(chat['name'][:80])}</i>\n" if chat["name"] else "")
            + f"<blockquote expandable>{hist}</blockquote>\n"
            f"<b>{tg.REPLY_MARK}</b>\n<blockquote>{e(reply)}</blockquote>\n"
            f"<code>{CHAT_MARK} {chat['chat_id']}</code>\n<i>Свой вариант — ответьте на это сообщение (reply).</i>")


def buttons(chat_id, reply):
    return {"inline_keyboard": [
        [tg.button("Отправить", f"csend:{chat_id}", "success", "send"),
         tg.button("Другой вариант", f"cagain:{chat_id}", "primary", "again")],
        [tg.button("Пропустить", f"cskip:{chat_id}", "danger", "skip"),
         tg.button("Копировать", copy=reply, icon="copy")],
    ]}


def check_new(notify_empty=False):
    s = _settings()
    seen = set(s.get("chat_seen", []))
    chats = unanswered()
    new = [c for c in chats if c["msg_id"] and c["msg_id"] not in seen]
    for c in new[:10]:
        try:
            reply = draft(c)
            tg.send(card(c, reply), markup=buttons(c["chat_id"], reply))
            seen.add(c["msg_id"])
        except Exception as ex:
            print("chat draft:", ex, flush=True)
    _save(chat_seen=list(seen)[-3000:], chat_cache={c["chat_id"]: c for c in chats})
    if notify_empty and not new:
        tg.send(f"💬 Новых сообщений без ответа нет. Всего неотвеченных чатов: <b>{len(chats)}</b>.")
    return len(new)


def parse(message_text):
    rid = None
    for line in (message_text or "").splitlines():
        if line.startswith(CHAT_MARK):
            rid = line[len(CHAT_MARK):].strip()
    reply = ""
    if tg.REPLY_MARK in (message_text or ""):
        reply = message_text.split(tg.REPLY_MARK, 1)[1].split(CHAT_MARK, 1)[0].strip()
    return rid, reply


# ---------------------------------------------------------------- отправка через STOMP

def send(chat_id, text):
    import websocket
    token, _ = _session()
    ws = websocket.create_connection(f"{WS_URL}?access_token={token}", timeout=20,
                                     header=["Origin: https://seller.uzum.uz"])
    try:
        ws.send("CONNECT\naccept-version:1.2,1.1\nheart-beat:0,0\n\n\x00")
        if not ws.recv().startswith("CONNECTED"):
            raise RuntimeError("чат: Uzum не принял подключение")
        ws.send("SUBSCRIBE\nid:sub-0\ndestination:/user/queue/notifications\n\n\x00")
        body = json.dumps({"command": "SEND_MSG", "identifier": str(uuid.uuid4()),
                           "chat": {"messages": [{"content": [{"type": "TEXT", "data": text}]}], "id": chat_id}},
                          ensure_ascii=False)
        ws.send(f"SEND\ndestination:/app/private/sendMsg\ncontent-type:application/json\n"
                f"content-length:{len(body.encode())}\n\n{body}\x00")
        ws.settimeout(6)
        try:   # ждём подтверждения или ошибки от сервера
            frame = ws.recv()
            if frame.startswith("ERROR"):
                raise RuntimeError("чат: " + frame[:200])
        except websocket.WebSocketTimeoutException:
            pass
        ws.send("DISCONNECT\n\n\x00")
    finally:
        ws.close()


def raw_report():
    """Формат первых чатов без ответа: поля и типы, длина текста — без самой переписки."""
    token, shops = _session()
    j = _get(token, "/getUserSellersChats", page=0, size=5, shopId=shops[0], onlyUnanswered="true")
    out = []
    for chat in (j.get("data") or [])[:3]:
        msgs = chat.get("messages") or []
        m = msgs[-1] if msgs else {}
        out.append({
            "type": chat.get("type"), "roles": [x.get("role") for x in chat.get("members") or []],
            "actorId": chat.get("actorId"), "sender": m.get("sender"),
            "members_ids": [x.get("accountId") for x in chat.get("members") or []],
            "content_shape": [{k: (type(v).__name__ if k not in ("type",) else v) for k, v in c.items()}
                              if isinstance(c, dict) else type(c).__name__ for c in (m.get("content") or [])]
            if isinstance(m.get("content"), list) else type(m.get("content")).__name__,
            "parsed_len": len(_text(m)), "system": _is_system(chat),
        })
    return out
