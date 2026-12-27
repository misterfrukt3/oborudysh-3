#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. ./tools/env.sh
export TMPDIR="$PWD/tmp" npm_config_cache="$PWD/.cache/npm" npm_config_update_notifier=false
mkdir -p .cache tmp
if command -v npm > /dev/null; then exec npm "$@"; fi
# Node is bundled without npm in some local development environments.
if [ ! -f .cache/npm-cli/bin/npm-cli.js ]; then
  curl -fsS --retry 2 -o .cache/npm.tgz https://registry.npmjs.org/npm/-/npm-11.11.0.tgz
  echo "cbcf4cc03148ccdb586a8bf2093c952f093fb43d5cbc97593c98b67ef8c003b0  .cache/npm.tgz" | shasum -a 256 -c -
  mkdir -p .cache/npm-cli
  tar -xzf .cache/npm.tgz -C .cache/npm-cli --strip-components=1
fi
exec node .cache/npm-cli/bin/npm-cli.js "$@"
