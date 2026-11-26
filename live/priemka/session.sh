#!/bin/sh
# X-сессия: без заставки и энергосбережения, сразу программа приёмки
xset s off -dpms s noblank 2>/dev/null
xsetroot -solid white 2>/dev/null
setxkbmap -layout us,ru -option grp:alt_shift_toggle 2>/dev/null
# Несколько выходов видеокарты (монитор + второй разъём/ТВ) склеиваются в один большой экран,
# и окно приёмки видно только углом. Делаем все выходы зеркалом основного.
xrandr --query > /run/priemka-xrandr.txt 2>&1
OUTS=$(xrandr --query 2>/dev/null | awk '/ connected/{print $1}')
P=$(xrandr --query 2>/dev/null | awk '/ connected primary/{print $1; exit}')
[ -n "$P" ] || P=$(echo "$OUTS" | head -n1)
if [ -n "$P" ]; then
  xrandr --output "$P" --auto --primary --pos 0x0 2>/dev/null
  for o in $OUTS; do [ "$o" = "$P" ] || xrandr --output "$o" --auto --same-as "$P" 2>/dev/null; done
fi
xrandr --query >> /run/priemka-xrandr.txt 2>&1
exec python3 /opt/priemka/main.py
