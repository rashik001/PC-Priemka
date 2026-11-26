#!/bin/bash
# Проверка: X-экран шире монитора (два выхода) + высокий dpi, как у драйвера NVIDIA
OUT=$1; mkdir -p "$OUT"
Xvfb :1 -screen 0 4480x1440x24 -dpi 160 >/dev/null 2>&1 &
sleep 1
export DISPLAY=:1 PRIEMKA_DEMO=1 PRIEMKA_FULL=1 PRIEMKA_FLASH=/flash
xrandr --setmonitor MON-A 2560/600x1440/340+0+0 none
xrandr --setmonitor MON-B 1920/500x1080/300+2560+0 none
xrandr --listactivemonitors
python3 /app/main.py > "$OUT/app.log" 2>&1 &
sleep 5
import -window root "$OUT/multi.png"
