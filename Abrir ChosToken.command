#!/bin/bash
# Doble clic en macOS: abre el panel de uso de IA.
cd "$(dirname "$0")"
if ! command -v python3 >/dev/null 2>&1; then
  echo "Necesitas Python 3. Instálalo con: xcode-select --install"
  read -n 1 -s -r -p "Pulsa una tecla para cerrar"
  exit 1
fi
nohup python3 ai_usage.py "$@" >/dev/null 2>&1 &
disown
