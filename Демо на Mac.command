#!/bin/bash
# Демо экрана приёмки на Mac (выдуманное железо, тесты имитируются). Отчёты — в out/demo-flash.
cd "$(dirname "$0")"
PY=~/.local/bin/python3.12
"$PY" -c "import tkinter" 2>/dev/null || PY=python3
PRIEMKA_DEMO=1 PRIEMKA_FLASH="$PWD/out/demo-flash" LANG=ru_RU.UTF-8 "$PY" live/priemka/main.py
