#!/usr/bin/env bash
# Three minutes by default; override with: bash scripts/demo-traffic.sh 360
set -eu
duration="${1:-180}"
case "$duration" in ''|*[!0-9]*) echo 'Duration must be a positive number of seconds.' >&2; exit 1;; esac
if [ "$duration" -le 0 ]; then echo 'Duration must be positive.' >&2; exit 1; fi
base_url="${SHOP_URL:-http://localhost:8080}"
started=$SECONDS
last_phase=-1
while (( SECONDS - started < duration )); do
  phase=$(( ((SECONDS - started) / 60) % 3 ))
  if (( phase != last_phase )); then
    case "$phase" in 0) echo 'NORMAL: successful checkouts';; 1) echo 'SLOW: each checkout adds 650ms';; 2) echo 'FAILURES: alternating 500 and 409 responses';; esac
    last_phase=$phase
  fi
  case "$phase" in
    0) query='item=keyboard';;
    1) query='item=keyboard&slow=1';;
    2) if (( (SECONDS - started) % 2 == 0 )); then query='item=keyboard&fail=1'; else query='item=missing'; fi;;
  esac
  # Deliberately accept HTTP errors: they are part of this demonstration.
  curl --silent --show-error --max-time 5 --output /dev/null --write-out 'HTTP %{http_code} — %{time_total}s\n' "$base_url/checkout?$query"
  sleep 1
done
