#!/bin/bash
cd "$(dirname "$0")" || exit 1
echo "Оборудыш 3.0 · Пилот · Отдельный тестовый бот"
echo "Не отправляй токен в чат. При вводе в этом окне он скрыт."
./telegram.sh open
result=$?
if [[ "$result" == 0 ]]; then
  ./telegram.sh check --wait
  result=$?
fi
echo
read -r -p "Нажми Enter, чтобы закрыть это окно. "
exit "$result"
