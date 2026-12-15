#!/bin/bash
cd "$(dirname "$0")"
python3 ai_usage.py --connect gemini
read -r -p "Pulsa Intro para cerrar"
