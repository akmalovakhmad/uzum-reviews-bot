import os
import time

# Всё время бота — по Ташкенту (UTC+5), независимо от часового пояса сервера
os.environ["TZ"] = os.getenv("BOT_TZ", "Asia/Tashkent")
if hasattr(time, "tzset"):
    time.tzset()

from bot import env  # noqa: E402,F401  (загружает .env)
