#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
source tools/env.sh
mode="${1:-all}"
case "$mode" in
  all|server|browser|layout|foundation|independent|telegram-ui|guide|pilot|rental|operations|communication|training|resilience|concurrent) ;;
  *) echo "Режимы — all, server, browser, layout, foundation, independent, telegram-ui, guide, pilot, rental, operations, communication, training, resilience, concurrent"; exit 2 ;;
esac
[[ -x .venv/bin/python && -x node_modules/.bin/playwright ]] || ./setup.sh
# Vite clears its output directory on build. Never replace a live client's files during QA.
if [[ -S var/pilot.sock || -S var/control.sock || -f var/connected/telegram-test.sqlite ]] || compgen -G 'var/*.sqlite' >/dev/null; then
  run_dir="$(.venv/bin/python -m tools.test_copy)"
  echo "Отдельная сборка и отчёты · $run_dir"
  cd "$run_dir"
  exec ./test.sh "$mode"
fi
# A full run always uses all engines and fresh loopback servers.
unset SUITE ENGINE WIDTH THEME CASE TEST_ENGINE TEST_WIDTH WORK_ENGINE WORK_WIDTH HANDOFF_ENGINE HANDOFF_WIDTH
unset TASKS_IN_MEMORY TASKS_WIDTH STOCK_IN_MEMORY STOCK_WIDTH REPORT_ONLY REPORT_ENGINES REPORT_BUILD BASE_URL
unset TALK_MEDIA_ENGINES TALK_MEDIA_BUILD
unset ORDER_BUILD ORDER_ENGINES STUDIO_BUILD STUDIO_ENGINES
unset ALERTS_BUILD ALERTS_ENGINES
unset CONNECTED_BUILD CONNECTED_ENGINES
./tools/npm.sh run build
function ob3_run_server_tests() {
  .venv/bin/ruff check app tools tests
  .venv/bin/ruff format --check app tools tests
  .venv/bin/python -m tools.contract --check
  local test_dir
  test_dir="$(mktemp -d "$PWD/tmp/pytest-XXXXXXXX")"
  # Preserve failed runs for diagnosis. On success remove only our new disposable databases.
  .venv/bin/python -m pytest -q --runxfail --tb=short --basetemp="$test_dir" tests
  rm -rf -- "${test_dir:?}"
}
function ob3_run_bridge_tests() {
  AIOHTTP_NOSENDFILE=1 .venv/bin/python -m tools.browser_suite telegram-ui
  AIOHTTP_NOSENDFILE=1 .venv/bin/python -m tools.browser_suite phone-try-ui
  AIOHTTP_NOSENDFILE=1 .venv/bin/python -m tools.browser_suite phone-question-retry
  AIOHTTP_NOSENDFILE=1 .venv/bin/python -m tools.browser_suite phone-offline-ui
  AIOHTTP_NOSENDFILE=1 .venv/bin/python -m tools.browser_suite phone-roles-ui
  AIOHTTP_NOSENDFILE=1 .venv/bin/python -m tools.browser_suite phone-roles-race
  AIOHTTP_NOSENDFILE=1 .venv/bin/python -m tools.browser_suite phone-equipment-ui
  AIOHTTP_NOSENDFILE=1 .venv/bin/python -m tools.browser_suite phone-incident-ui
  AIOHTTP_NOSENDFILE=1 .venv/bin/python tests/test_connected_browser.py
}
function ob3_run_foundation_tests() {
  node tests/browser.mjs
  node tests/mascot-ui.mjs
  .venv/bin/python -m tools.browser_suite motion-ui
  .venv/bin/python -m tools.browser_suite independent-ui
  .venv/bin/python -m tools.browser_suite affiliations-ui
  .venv/bin/python -m tools.browser_suite roles-directory-ui
  .venv/bin/python -m tools.browser_suite people-impact-ui
  .venv/bin/python -m tools.browser_suite fresh-review-ui
  .venv/bin/python -m tools.browser_suite channel-routes-ui
  .venv/bin/python -m tools.browser_suite booking-access-changes-ui
  .venv/bin/python -m tools.browser_suite event-organizations-ui
  .venv/bin/python -m tools.browser_suite manual-profile-ui
  .venv/bin/python -m tools.browser_suite draft-review-ui
  .venv/bin/python -m tools.browser_suite settings-ui
  .venv/bin/python -m tools.browser_suite help-ui
  ob3_run_bridge_tests
}
function ob3_run_rental_tests() {
  node tests/rental-ui.mjs
  .venv/bin/python -m tools.browser_suite kits-ui
  .venv/bin/python -m tools.browser_suite model-contents-ui
  .venv/bin/python -m tools.browser_suite cart-alternatives-ui
  .venv/bin/python -m tools.browser_suite studio-early-ui
  .venv/bin/python -m tools.browser_suite pilot-photos
  .venv/bin/python -m tools.browser_suite kit-refresh-ui
  .venv/bin/python -m tools.browser_suite own-ui
  .venv/bin/python -m tools.browser_suite clock-ui
  .venv/bin/python -m tools.browser_suite dates-ui
  .venv/bin/python -m tools.browser_suite schedule-ui
  .venv/bin/python -m tools.browser_suite studio-refresh-ui
  .venv/bin/python -m tools.browser_suite booking-offers-ui
  .venv/bin/python -m tools.browser_suite visit-actions-ui
  .venv/bin/python -m tools.browser_suite time-rollover-ui
  .venv/bin/python -m tools.browser_suite notice-links-ui
  .venv/bin/python -m tools.browser_suite gear-refresh-ui
  .venv/bin/python -m tools.browser_suite recipient-ui
  .venv/bin/python -m tools.browser_suite recipient-history-ui
  .venv/bin/python -m tools.browser_suite catalog-ui
  .venv/bin/python -m tools.browser_suite booking-motion-ui
  .venv/bin/python -m tools.browser_suite live-stock-ui
  .venv/bin/python -m tools.browser_suite cart-preview-ui
  .venv/bin/python -m tools.browser_suite cart-race-ui
  .venv/bin/python -m tools.browser_suite cart-replies-ui
  .venv/bin/python -m tools.browser_suite cart-reopen-ui
  .venv/bin/python -m tools.browser_suite resilience-ui
  .venv/bin/python -m tools.browser_suite receipts-ui
  node tests/archive-ui.mjs
}
function ob3_run_operations_tests() {
  node tests/stock-ui.mjs
  .venv/bin/python -m tools.browser_suite dashboard-ui
  node tests/tasks-ui.mjs
  node tests/work-ui.mjs
  node tests/work-motion-ui.mjs
  .venv/bin/python -m tools.browser_suite work-settings-ui
  .venv/bin/python -m tools.browser_suite work-retention-ui
  .venv/bin/python -m tools.browser_suite work-exchange-ui
  .venv/bin/python -m tools.browser_suite photos-policy-ui
  node tests/handoff-ui.mjs
  .venv/bin/python tests/test_studio_opening_browser.py
  .venv/bin/python tests/test_order_priority_browser.py
}
function ob3_run_training_tests() {
  node tests/training-ui.mjs
  node tests/sim-ui.mjs
}
function ob3_run_pilot_tests() {
  ob3_run_rental_tests
  ob3_run_operations_tests
  .venv/bin/python tests/test_reports_browser.py
  AIOHTTP_NOSENDFILE=1 .venv/bin/python tests/test_alerts_browser.py
  .venv/bin/python tests/test_staff_metrics_browser.py
  .venv/bin/python tests/test_talk_media_browser.py
  ob3_run_training_tests
}
function ob3_check_guides() {
  .venv/bin/python -m tools.guide
  .venv/bin/python -m tools.browser_suite guide
}
case "$mode" in
  all|browser)
    if [[ "$mode" == all ]]; then ob3_run_server_tests; fi
    ob3_run_foundation_tests
    ob3_run_pilot_tests
    .venv/bin/python tests/test_concurrent_browser.py
    node tests/compact-ui.mjs
    node tests/staff-archive-ui.mjs
    ob3_check_guides
    .venv/bin/python -m tools.browser_suite layout-ui ;;
  layout) .venv/bin/python -m tools.browser_suite layout-ui ;;
  server) ob3_run_server_tests ;;
  concurrent) .venv/bin/python tests/test_concurrent_browser.py ;;
  foundation) ob3_run_foundation_tests ;;
  independent) .venv/bin/python -m tools.browser_suite independent-ui ;;
  telegram-ui) ob3_run_bridge_tests ;;
  pilot) ob3_run_pilot_tests ;;
  rental) ob3_run_rental_tests ;;
  operations) ob3_run_operations_tests ;;
  communication)
    .venv/bin/python tests/test_reports_browser.py
    AIOHTTP_NOSENDFILE=1 .venv/bin/python tests/test_alerts_browser.py
    .venv/bin/python tests/test_staff_metrics_browser.py
    .venv/bin/python tests/test_talk_media_browser.py ;;
  training) ob3_run_training_tests ;;
  resilience)
    .venv/bin/python -m tools.browser_suite resilience-ui
    .venv/bin/python -m tools.browser_suite receipts-ui ;;
  guide)
    if ! .venv/bin/python -m tools.guide 2>/dev/null; then
      node tests/browser.mjs
      node tests/rental-ui.mjs
    fi
    ob3_check_guides ;;
esac
echo "Готово · $mode"
