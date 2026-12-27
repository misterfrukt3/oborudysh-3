#!/bin/bash
cd "$(dirname "$0")" || exit 1
echo "Оборудыш · Б5.1 · Отдельный тестовый бот"
echo "Не отправляй токен в чат. При вводе в этом окне он скрыт."
./telegram.sh open
result=$?
echo
read -r -p "Нажми Enter, чтобы закрыть это окно. Стенд работает отдельно. "
exit "$result"
