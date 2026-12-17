#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

INSTALL_SERVICE=false
AIRFLOW_MODE=""          # "", "enable", "disable"
INSTALL_AIRFLOW_DOCKER=false

usage() {
  cat <<EOF
Usage: ./setup_ubuntu.sh [OPTIONS]

Options:
  --no-airflow, --without-airflow   Opt out of Apache Airflow integration (default on fresh installs).
  --with-airflow                    Enable optional Apache Airflow integration in workspace/studio_config.json.
  --install-airflow-docker          Enable Airflow AND build/start the optional local Docker Airflow container.
  --service                         Install and enable the blueprint-studio.service user systemd unit.
  -h, --help                        Show this help message.
EOF
}

for arg in "$@"; do
  case "$arg" in
    --service)
      INSTALL_SERVICE=true
      ;;
    --with-airflow)
      if [ "$AIRFLOW_MODE" = "disable" ]; then
        echo "Error: cannot combine --with-airflow and --no-airflow." >&2
        exit 2
      fi
      AIRFLOW_MODE="enable"
      ;;
    --install-airflow-docker)
      if [ "$AIRFLOW_MODE" = "disable" ]; then
        echo "Error: cannot combine --install-airflow-docker and --no-airflow." >&2
        exit 2
      fi
      AIRFLOW_MODE="enable"
      INSTALL_AIRFLOW_DOCKER=true
      ;;
    --no-airflow|--without-airflow)
      if [ "$AIRFLOW_MODE" = "enable" ]; then
        echo "Error: cannot combine --with-airflow and --no-airflow." >&2
        exit 2
      fi
      AIRFLOW_MODE="disable"
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      usage >&2
      exit 2
      ;;
  esac
done

echo "[Blueprint Studio] Setting up Ubuntu/Linux environment in $ROOT"

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 not found. Installing via apt..."
  sudo apt-get update && sudo apt-get install -y python3 python3-venv python3-pip
fi

if [ ! -d "$ROOT/.venv" ]; then
  echo "[Blueprint Studio] Creating virtual environment (.venv)..."
  if ! python3 -m venv "$ROOT/.venv" 2>/dev/null; then
    echo "python3-venv missing; installing via apt..."
    sudo apt-get update && sudo apt-get install -y python3-venv
    python3 -m venv "$ROOT/.venv"
  fi
fi

echo "[Blueprint Studio] Installing Python dependencies..."
"$ROOT/.venv/bin/python" -m pip install --upgrade pip
"$ROOT/.venv/bin/python" -m pip install -r "$ROOT/requirements.txt"

chmod +x "$ROOT/start_studio.sh" "$ROOT/setup_ubuntu.sh" "$ROOT/run_studio.py"
if [ -f "$ROOT/scripts/setup_airflow_docker.sh" ]; then
  chmod +x "$ROOT/scripts/setup_airflow_docker.sh"
fi

# --- Optional Apache Airflow configuration ---
CONFIG_FILE="$ROOT/workspace/studio_config.json"
if [ -z "$AIRFLOW_MODE" ]; then
  if [ -f "$CONFIG_FILE" ]; then
    EXISTING="$(PYTHONPATH="$ROOT/engine" "$ROOT/.venv/bin/python" -m blueprint_studio.studio_config --workspace "$ROOT/workspace" --get-airflow || echo true)"
    if [ "$EXISTING" = "true" ]; then
      AIRFLOW_MODE="enable"
    else
      AIRFLOW_MODE="disable"
    fi
    echo "[Blueprint Studio] Keeping existing Airflow setting from $CONFIG_FILE (airflow_enabled=$EXISTING)"
  elif [ -t 0 ]; then
    read -r -p "[Blueprint Studio] Enable optional Apache Airflow integration? [y/N]: " REPLY
    case "${REPLY:-N}" in
      [Yy]|[Yy][Ee][Ss])
        AIRFLOW_MODE="enable"
        ;;
      *)
        AIRFLOW_MODE="disable"
        ;;
    esac
  else
    AIRFLOW_MODE="disable"
  fi
fi

if [ "$AIRFLOW_MODE" = "enable" ]; then
  PYTHONPATH="$ROOT/engine" "$ROOT/.venv/bin/python" -m blueprint_studio.studio_config --workspace "$ROOT/workspace" --set-airflow true
  if [ "$INSTALL_AIRFLOW_DOCKER" = true ]; then
    "$ROOT/scripts/setup_airflow_docker.sh"
  fi
else
  PYTHONPATH="$ROOT/engine" "$ROOT/.venv/bin/python" -m blueprint_studio.studio_config --workspace "$ROOT/workspace" --set-airflow false
  echo "[Blueprint Studio] Airflow integration disabled (optional). Re-enable anytime with ./setup_ubuntu.sh --with-airflow"
fi

if [ "$INSTALL_SERVICE" = true ]; then
  SERVICE_DIR="$HOME/.config/systemd/user"
  mkdir -p "$SERVICE_DIR"
  cat > "$SERVICE_DIR/blueprint-studio.service" <<EOF
[Unit]
Description=Blueprint Studio (Design, ELT & Theme Engine)
After=network.target

[Service]
Type=simple
WorkingDirectory=$ROOT
ExecStart=$ROOT/.venv/bin/python $ROOT/run_studio.py --host 0.0.0.0 --port 8765
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF
  systemctl --user daemon-reload
  systemctl --user enable --now blueprint-studio.service
  echo "[Blueprint Studio] Installed and started user service: blueprint-studio.service"
  echo "  Status : systemctl --user status blueprint-studio.service"
  echo "  URL    : http://$(hostname -I | awk '{print $1}'):8765/"
else
  echo ""
  echo "[Blueprint Studio] Setup complete!"
  echo "  Airflow    : $AIRFLOW_MODE (change with --with-airflow / --no-airflow)"
  echo "  Local only : ./start_studio.sh"
  echo "  LAN access : ./start_studio.sh --lan"
  echo "  Auto-start : ./setup_ubuntu.sh --service"
fi
