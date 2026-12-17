#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="$ROOT/.venv/bin/python"
if [ ! -x "$PY" ]; then
  PY="$(command -v python3 || true)"
fi
if [ -z "$PY" ]; then
  echo "[Blueprint Studio] Python 3 not found. Run ./setup_ubuntu.sh first." >&2
  exit 1
fi

HOST="127.0.0.1"
PORT="8765"
OPEN_FLAG=""
EXTRA=()

for arg in "$@"; do
  case "$arg" in
    --lan)
      HOST="0.0.0.0"
      ;;
    --open)
      OPEN_FLAG="--open"
      ;;
    --no-airflow|--without-airflow|--with-airflow)
      EXTRA+=("$arg")
      ;;
    *)
      EXTRA+=("$arg")
      ;;
  esac
done

if [ "$HOST" = "0.0.0.0" ]; then
  IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
  echo "[Blueprint Studio] LAN URL: http://${IP:-localhost}:${PORT}/"
else
  echo "[Blueprint Studio] URL    : http://127.0.0.1:${PORT}/"
fi

exec "$PY" "$ROOT/run_studio.py" --host "$HOST" --port "$PORT" $OPEN_FLAG "${EXTRA[@]}"
