#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
source tools/env.sh
case "${1:-open}" in
  open|invite|start|reconnect)
    [[ -x .venv/bin/python && -f dist-pilot/index.html ]] || ./setup.sh
    [[ -x .cache/tunnel/cloudflared ]] || ./setup.sh --telegram-only
    echo "fc141a98e7ea45a691b9c5b72fde614b1e5f17bf4ae3e499084a8da6d6595082  .cache/tunnel/cloudflared" | shasum -a 256 -c - >/dev/null
    ;;
esac
exec .venv/bin/python -m tools.telegram_cli "$@"
