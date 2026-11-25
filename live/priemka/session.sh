#!/bin/sh
# X-сессия: без заставки и энергосбережения, сразу программа приёмки
xset s off -dpms s noblank 2>/dev/null
xsetroot -solid white 2>/dev/null
setxkbmap -layout us,ru -option grp:alt_shift_toggle 2>/dev/null
exec python3 /opt/priemka/main.py
