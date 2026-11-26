#!/bin/sh
# X-сессия: без заставки и энергосбережения, сразу программа приёмки
xset s off -dpms s noblank 2>/dev/null
xsetroot -solid white 2>/dev/null
setxkbmap -layout us,ru -option grp:alt_shift_toggle 2>/dev/null
# Несколько выходов видеокарты склеиваются в один большой экран — окно и 3D видны только углом.
# screen.py ставит всем выходам одно разрешение и подгоняет под него экран X.
xrandr --query > /run/priemka-xrandr.txt 2>&1
python3 /opt/priemka/screen.py >> /run/priemka-xrandr.txt 2>&1
echo "--- после ---" >> /run/priemka-xrandr.txt
xrandr --query >> /run/priemka-xrandr.txt 2>&1
exec python3 /opt/priemka/main.py
