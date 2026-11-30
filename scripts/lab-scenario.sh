#!/usr/bin/env bash
# Usage: bash scripts/lab-scenario.sh baseline|slow|failure|rejected|downstream|timeout|not-found [count]
set -eu
scenario="${1:-baseline}"
count="${2:-30}"
case "$count" in ''|*[!0-9]*) echo 'Count must be a positive integer.' >&2; exit 1;; esac
if [ "$count" -le 0 ]; then echo 'Count must be positive.' >&2; exit 1; fi
case "$scenario" in
  baseline) path='/checkout?item=keyboard';;
  slow) path='/checkout?item=keyboard&slow=1';;
  failure) path='/checkout?item=keyboard&fail=1';;
  rejected) path='/checkout?item=missing';;
  downstream) path='/checkout?item=keyboard&inventory_fail=1';;
  timeout) path='/checkout?item=keyboard&inventory_delay_ms=2500';;
  not-found) path='/does-not-exist';;
  *) echo 'Choose baseline, slow, failure, rejected, downstream, timeout, or not-found.' >&2; exit 1;;
esac
for ((i=1; i<=count; i++)); do
  echo "[$scenario $i/$count]"
  curl --silent --show-error --max-time 8 --dump-header - "${SHOP_URL:-http://localhost:8080}$path"
  printf '\n'
  sleep 1
done
