#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
source tools/env.sh
if [[ "${1:-}" != --telegram-only ]]; then
  runtime="$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3.12"
  if [[ ! -x "$runtime" ]]; then runtime="$(command -v python3.12 || true)"; fi
  if [[ ! -x .venv/bin/python ]]; then
    [[ -x "$runtime" ]] || { echo "Для сборки нужен Python 3.12"; exit 1; }
    "$runtime" -m venv .venv
  fi
  .venv/bin/python -m pip --isolated install --disable-pip-version-check --cache-dir "$PWD/.cache/pip" -r requirements.txt
  command -v node > /dev/null || { echo "Установи Node.js 22.12+ или 24"; exit 1; }
  ./tools/npm.sh ci --ignore-scripts --no-audit --no-fund
  ./tools/npm.sh run build
  node_modules/.bin/playwright install --only-shell chromium webkit
fi
if [[ "${1:-}" == --telegram-only || "${1:-}" == --telegram ]]; then
  [[ "$(uname -sm)" == "Darwin arm64" ]] || { echo "Комплект туннеля рассчитан на Mac с Apple Silicon"; exit 1; }
  mkdir -p .cache/tunnel
  cd .cache/tunnel
  package=cloudflared-darwin-arm64.tgz
  checksum=9a01239dc2fbdb1af4b7ea7230db612069ae2e6a2ca4466ee70e18b04b7156e3
  check_package() { echo "$checksum  $package" | shasum -a 256 -c -; }
  if ! [[ -f "$package" ]] || ! check_package; then
    curl -fsSL --retry 2 -o "$package" "https://github.com/cloudflare/cloudflared/releases/download/2026.12.2/$package"
    check_package
  fi
  if ! [[ -x cloudflared ]] || ! echo "fc141a98e7ea45a691b9c5b72fde614b1e5f17bf4ae3e499084a8da6d6595082  cloudflared" | shasum -a 256 -c -; then
    tar -xzf "$package" cloudflared
    chmod 700 cloudflared
  fi
  codesign --verify --strict cloudflared
fi
echo "Готово. Для локального запуска выполни ./run.sh"
