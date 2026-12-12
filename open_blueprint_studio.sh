#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE_URL="http://127.0.0.1:8790/"
TOKEN_FILE="$ROOT/workspace/.studio-token"

read_token() {
  [ -r "$TOKEN_FILE" ] || return 1
  tr -d '\r\n' < "$TOKEN_FILE"
}

token_works() {
  local token
  token="$(read_token)" || return 1
  [ -n "$token" ] || return 1
  curl -fsS --max-time 1 -H "Authorization: Bearer $token" "${BASE_URL}api/health" >/dev/null 2>&1
}

if ! curl -fsS --max-time 1 "$BASE_URL" >/dev/null 2>&1; then
  systemctl --user start blueprint-studio.service
fi
for _ in $(seq 1 40); do
  if token_works; then
    break
  fi
  sleep 0.25
done

OPEN_URL="$BASE_URL"
TOKEN="$(read_token || true)"
if [ -n "$TOKEN" ]; then
  OPEN_URL="${BASE_URL}?token=${TOKEN}"
fi
exec firefox --new-window "$OPEN_URL"