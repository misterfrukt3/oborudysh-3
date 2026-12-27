# Выполнять из папки «Основа»
export TMPDIR="$PWD/tmp" PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1
export PIP_CACHE_DIR="$PWD/.cache/pip" npm_config_cache="$PWD/.cache/npm" XDG_CACHE_HOME="$PWD/.cache"
export PLAYWRIGHT_BROWSERS_PATH="$PWD/.cache/browsers" PATH="$PWD/.venv/bin:$PWD/node_modules/.bin:$PATH"
mkdir -p tmp .cache var
OB_NODE="$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin"
if test -x "$OB_NODE/node"; then export PATH="$OB_NODE:$PATH"; fi
