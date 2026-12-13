#!/bin/bash
cd "$(dirname "$0")"
python3 ai_usage.py --connect codex
read -r -p "Pulsa Intro para cerrar"
