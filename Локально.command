#!/bin/bash
cd "$(dirname "$0")" || exit 1
if ./run.sh start; then
  open "http://127.0.0.1:8841/"
else
  read -r -p "Нажми Enter, чтобы закрыть. "
fi
