# Бот отзывов Uzum Market

Бот работает на сервере в Узбекистане и каждые 30 минут проверяет новые отзывы в кабинете seller.uzum.uz. Ответ на каждый отзыв пишет Claude и присылает вам в Telegram с кнопками:
**✅ Отправить**, **🔄 Другой**, **🙈 Пропустить**. Чтобы отправить свой текст, ответьте (reply) на сообщение бота.

## Установка на сервер (Ubuntu)

```bash
curl -fsSL https://raw.githubusercontent.com/akmalovakhmad/uzum-reviews-bot/main/install.sh | sudo bash
```

Скрипт спросит логин и пароль Uzum, ключ Claude API, токен бота и ваш chat id. Всё это сохраняется в `/opt/uzum-bot/.env` только на сервере.

## Команды в Telegram

- `/check` — проверить отзывы сейчас.
- `/status` — время последней проверки и её результат.

## На сервере

- Логи: `journalctl -u uzum-bot -n 50`
- Обновить бота: `sudo bash /opt/uzum-bot/install.sh`
- Автоотправка ответов на 4–5★ без подтверждения: добавьте в `.env` строку `AUTO_SEND="true"` и выполните `sudo systemctl restart uzum-bot`.

⚠️ Бот использует внутренний API кабинета, а не официальный. Uzum может изменить его без предупреждения.
