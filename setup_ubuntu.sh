#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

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

if [[ "${1:-}" == "--service" ]]; then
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
  echo "  Local only : ./start_studio.sh"
  echo "  LAN access : ./start_studio.sh --lan"
  echo "  Auto-start : ./setup_ubuntu.sh --service"
fi
