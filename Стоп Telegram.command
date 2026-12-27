#!/bin/bash
cd "$(dirname "$0")" || exit 1
./telegram.sh stop
result=$?
read -r -p "Нажми Enter, чтобы закрыть. "
exit "$result"
