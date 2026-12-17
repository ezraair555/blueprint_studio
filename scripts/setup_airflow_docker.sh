#!/usr/bin/env bash
# Optional local Dockerized Apache Airflow setup for Blueprint Studio.
# Blueprint Studio does NOT require this script; run it only on machines where
# you want a local Airflow standalone container alongside Blueprint Studio.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
AIRFLOW_HOME_DIR="${AIRFLOW_HOME_DIR:-$HOME/airflow}"
CONTAINER_NAME="${AIRFLOW_CONTAINER_NAME:-airflow-standalone}"
IMAGE_NAME="${AIRFLOW_IMAGE_NAME:-blueprint-airflow:2.10.5}"
AIRFLOW_PORT="${AIRFLOW_PORT:-8080}"

if ! command -v docker >/dev/null 2>&1; then
  echo "[Blueprint Studio] Docker is not installed. Skipping optional local Airflow container." >&2
  echo "  Install Docker or connect to an existing Airflow server via workspace/airflow_profiles.json." >&2
  exit 1
fi

if docker ps --format "{{.Names}}" | grep -qx "$CONTAINER_NAME"; then
  echo "[Blueprint Studio] Airflow container '$CONTAINER_NAME' is already running on 127.0.0.1:${AIRFLOW_PORT}."
  exit 0
fi

mkdir -p "$AIRFLOW_HOME_DIR"/{dags,logs,plugins,config}
chmod 777 "$AIRFLOW_HOME_DIR" "$AIRFLOW_HOME_DIR"/{dags,logs,plugins,config} 2>/dev/null || true

if [ ! -f "$AIRFLOW_HOME_DIR/.admin_password" ]; then
  python3 -c "import secrets; print(secrets.token_urlsafe(16))" > "$AIRFLOW_HOME_DIR/.admin_password"
  chmod 600 "$AIRFLOW_HOME_DIR/.admin_password"
fi
ADMIN_PASS="$(tr -d "\r\n" < "$AIRFLOW_HOME_DIR/.admin_password")"

echo "[Blueprint Studio] Building optional Airflow image ($IMAGE_NAME)..."
docker build -t "$IMAGE_NAME" -f "$ROOT/airflow/Dockerfile" "$ROOT/airflow"

if docker ps -a --format "{{.Names}}" | grep -qx "$CONTAINER_NAME"; then
  echo "[Blueprint Studio] Starting existing container '$CONTAINER_NAME'..."
  docker start "$CONTAINER_NAME"
else
  echo "[Blueprint Studio] Starting local Airflow container '$CONTAINER_NAME' on 127.0.0.1:${AIRFLOW_PORT}..."
  docker run -d \
    --name "$CONTAINER_NAME" \
    --restart unless-stopped \
    -p "127.0.0.1:${AIRFLOW_PORT}:8080" \
    -v "$AIRFLOW_HOME_DIR:/opt/airflow" \
    -e "AIRFLOW__CORE__LOAD_EXAMPLES=False" \
    -e "AIRFLOW__API__AUTH_BACKENDS=airflow.api.auth.backend.basic_auth,airflow.api.auth.backend.session" \
    -e "_AIRFLOW_WWW_USER_USERNAME=admin" \
    -e "_AIRFLOW_WWW_USER_PASSWORD=$ADMIN_PASS" \
    "$IMAGE_NAME" \
    standalone
fi

echo "[Blueprint Studio] Local Airflow ready:"
echo "  UI/API : http://127.0.0.1:${AIRFLOW_PORT}"
echo "  DAGs   : $AIRFLOW_HOME_DIR/dags"
echo "  Pass   : $AIRFLOW_HOME_DIR/.admin_password"
