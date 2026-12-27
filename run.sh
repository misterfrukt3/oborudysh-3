#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
source tools/env.sh
[[ -x .venv/bin/python && -f dist-pilot/index.html ]] || ./setup.sh
case "${1:-start}" in
  start|stop|status) exec .venv/bin/python -m tools.local "${1:-start}" ;;
  *) exec .venv/bin/python -m app "$@" ;;
esac
