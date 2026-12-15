# Бот отзывов Uzum Market

- **GitHub Actions** каждые 30 минут забирает неотвеченные отзывы из кабинета seller.uzum.uz и пишет ответы через Claude.
- **Telegram:** ответы на отзывы приходят черновиками с кнопками «Отправить», «Другой» и «Пропустить». Чтобы отправить свой вариант, ответьте (reply) на сообщение текстом.
- **Vercel** принимает нажатия кнопок и отправляет ответ в Uzum.

Когда формат ответов проверен, можно включить автоотправку для 4–5★: в репозитории **Settings → Secrets and variables → Actions → Variables** задайте `AUTO_SEND = true`.

## Секреты

| Где | Имя | Что |
|---|---|---|
| GitHub (Secrets) и Vercel (Env) | `UZUM_LOGIN`, `UZUM_PASSWORD` | вход в кабинет Uzum |
| GitHub и Vercel | `ANTHROPIC_API_KEY` | ключ Claude API |
| GitHub и Vercel | `TELEGRAM_BOT_TOKEN` | токен от @BotFather |
| GitHub и Vercel | `TELEGRAM_CHAT_ID` | ваш chat id (@userinfobot) |
| Vercel | `TELEGRAM_WEBHOOK_SECRET` | любая случайная строка |

Необязательные переменные GitHub (Variables): `UZUM_SHOP_IDS` (через запятую, по умолчанию все магазины), `AUTO_SEND`, `AI_EXTRA_RULES` (свои правила для ответов).

После деплоя на Vercel один раз откройте `https://<проект>.vercel.app/api/telegram?setup`.

⚠️ Это внутренний API кабинета, не официальный. Uzum может изменить его без предупреждения, а частые запросы приводят к временной блокировке (429).
