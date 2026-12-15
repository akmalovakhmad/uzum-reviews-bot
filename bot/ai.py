"""Генерация ответа продавца через Claude."""
import os

import anthropic

MODEL = os.getenv("AI_MODEL", "claude-haiku-5-5")
MAX_CHARS = int(os.getenv("MAX_REPLY_CHARS", "450"))

SYSTEM = """Ты — менеджер магазина «{shop}» на маркетплейсе Uzum Market. Пишешь публичный ответ продавца на отзыв покупателя.

Правила:
- Язык ответа = язык отзыва. Узбекский латиницей — латиницей, кириллицей — кириллицей, русский — по-русски. Если текста нет — отвечай по-русски.
- Обращайся по имени, если оно есть. Тон тёплый, вежливый, на «вы».
- 2–4 коротких предложения, не больше {max_chars} символов. Без канцелярита и хэштегов, максимум один эмодзи.
- Положительный отзыв: поблагодари и упомяни конкретную деталь из отзыва.
- Отрицательный или средний: извинись без оправданий и без обвинения покупателя, скажи, что учтёте, и предложи написать магазину в чат Uzum, чтобы решить вопрос.
- Никогда не обещай возврат денег, замену, компенсацию или скидку. Не выдумывай факты о товаре, сроках или причинах проблемы.
- Не проси изменить оценку. Не упоминай другие площадки и контакты вне Uzum.
{extra}
Выведи только текст ответа, без кавычек и пояснений."""


def review_prompt(rv):
    parts = [
        f"Товар: {rv['product']}",
        f"Характеристики: {rv['characteristics']}" if rv["characteristics"] else "",
        f"Оценка: {rv['rating']} из 5",
        f"Покупатель: {rv['customer']}" if rv["customer"] else "",
        f"Достоинства: {rv['pros']}" if rv["pros"] else "",
        f"Недостатки: {rv['cons']}" if rv["cons"] else "",
        f"Комментарий: {rv['content']}" if rv["content"] else "Комментария нет, только оценка.",
    ]
    return "\n".join(p for p in parts if p)


def write_reply(rv, shop="наш магазин", hint=""):
    extra = os.getenv("AI_EXTRA_RULES", "")
    system = SYSTEM.format(shop=shop, max_chars=MAX_CHARS,
                           extra=("Дополнительно:\n" + extra) if extra else "")
    prompt = rv if isinstance(rv, str) else review_prompt(rv)
    if hint:
        prompt += f"\n\nНапиши другой вариант, не похожий на этот: {hint}"
    msg = anthropic.Anthropic().messages.create(
        model=MODEL, max_tokens=600, system=system,
        messages=[{"role": "user", "content": prompt}],
    )
    text = "".join(b.text for b in msg.content if b.type == "text").strip().strip('"«»')
    return text[:MAX_CHARS].rstrip()
