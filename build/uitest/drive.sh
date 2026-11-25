#!/bin/bash
# Прогон интерфейса в демо-режиме со скриншотами: drive.sh <папка_выхода> "<шаги>"
# шаг: key:<клавиша> | wait:<сек> | shot:<имя>
OUT=$1; shift
mkdir -p "$OUT"
Xvfb :1 -screen 0 1920x1080x24 >/dev/null 2>&1 &
sleep 1
export DISPLAY=:1 PRIEMKA_DEMO=1 PRIEMKA_FULL=1 PRIEMKA_FLASH=/flash
python3 /app/main.py > "$OUT/app.log" 2>&1 &
sleep 2
for s in $1; do
  case $s in
    key:*) xdotool key "${s#key:}";;
    wait:*) sleep "${s#wait:}";;
    shot:*) import -window root "$OUT/${s#shot:}.png";;
  esac
done
