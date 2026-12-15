#!/usr/bin/env bash
# Установка бота отзывов Uzum на сервер Ubuntu.
# Запуск: curl -fsSL https://raw.githubusercontent.com/akmalovakhmad/uzum-reviews-bot/main/install.sh | sudo bash
set -e
DIR=/opt/uzum-bot
REPO=https://github.com/akmalovakhmad/uzum-reviews-bot
# Для приватного репозитория: GH_TOKEN=... (токен только на чтение этого репозитория)
[ -n "$GH_TOKEN" ] && REPO="https://x-access-token:${GH_TOKEN}@github.com/akmalovakhmad/uzum-reviews-bot"
[ "$(id -u)" = 0 ] || { echo "Нужны права root: запустите через sudo"; exit 1; }

echo "== 1/5 Устанавливаю Python и git…"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq && apt-get install -y -qq git python3 python3-venv >/dev/null

echo "== 2/5 Загружаю бота…"
if [ -d "$DIR/.git" ]; then
  [ -n "$GH_TOKEN" ] && git -C "$DIR" remote set-url origin "$REPO"
  git -C "$DIR" pull -q
else
  git clone -q "$REPO" "$DIR"
fi
chmod 700 "$DIR/.git"
python3 -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install -q --upgrade pip >/dev/null
"$DIR/.venv/bin/pip" install -q -r "$DIR/requirements.txt"

if [ ! -f "$DIR/.env" ]; then
  echo "== 3/5 Ваши данные (хранятся только на этом сервере, ввод пароля и ключей не отображается)"
  read -rp  "Логин Uzum (телефон или email): " UZUM_LOGIN </dev/tty
  read -rsp "Пароль Uzum: " UZUM_PASSWORD </dev/tty; echo
  read -rsp "Ключ Claude API (sk-ant-...): " ANTHROPIC_API_KEY </dev/tty; echo
  read -rsp "Токен Telegram-бота: " TELEGRAM_BOT_TOKEN </dev/tty; echo
  read -rp  "Ваш Telegram chat id (число): " TELEGRAM_CHAT_ID </dev/tty
  export UZUM_LOGIN UZUM_PASSWORD ANTHROPIC_API_KEY TELEGRAM_BOT_TOKEN TELEGRAM_CHAT_ID
  (umask 077; python3 - "$DIR/.env" <<'PY'
import os, sys
keys = ["UZUM_LOGIN", "UZUM_PASSWORD", "ANTHROPIC_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"]
esc = lambda v: v.strip().replace("\\", "\\\\").replace('"', '\\"')
with open(sys.argv[1], "w") as f:
    for k in keys:
        f.write(f'{k}="{esc(os.environ[k])}"\n')
PY
  )
else
  echo "== 3/5 Данные уже сохранены ($DIR/.env) — пропускаю"
fi

echo "== 4/5 Проверяю доступ к Uzum…"
cd "$DIR"
if ! .venv/bin/python run.py probe; then
  echo
  echo "❌ Проверка не прошла. Сделайте скриншот текста выше и пришлите его в чат с Claude."
  echo "   Исправить данные: sudo nano $DIR/.env   Повторить: sudo bash $DIR/install.sh"
  exit 1
fi

echo "== 5/5 Запускаю бота как службу…"
cat > /etc/systemd/system/uzum-bot.service <<UNIT
[Unit]
Description=Uzum reviews bot
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory=$DIR
ExecStart=$DIR/.venv/bin/python -m bot.service
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable -q uzum-bot
systemctl restart uzum-bot
echo
echo "✅ Готово! Бот работает и напишет вам в Telegram."
echo "   Логи: journalctl -u uzum-bot -n 50    Обновить: sudo bash $DIR/install.sh"
