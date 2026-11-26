#!/bin/bash
# Создание флешки приёмки ПК (macOS). Двойной клик в Finder.
cd "$(dirname "$0")" || exit 1
SRC="$PWD/система"
[ -f "$SRC/casper/filesystem.squashfs" ] || { echo "Не найдена папка «система» рядом со скриптом."; read -r; exit 1; }
echo; echo "=== Флешка приёмки ПК ==="; echo
diskutil list external physical
echo
EXT=$(diskutil list external physical | sed -n 's#^/dev/\(disk[0-9]*\).*#\1#p')
[ -n "$EXT" ] || { echo "Флешка не найдена. Вставьте её и запустите снова."; read -r -p "Enter — выход"; exit 1; }
DEF=""; [ "$(echo "$EXT" | wc -l)" -eq 1 ] && DEF=$EXT
while :; do
  if [ -n "$DEF" ]; then read -r -p "Флешка — $DEF? Enter — да, или введите другой диск: " D; D=${D:-$DEF}
  else read -r -p "Какой диск — флешка? ($(echo $EXT | sed 's/ /, /g')): " D; fi
  D=${D#/dev/}
  echo "$EXT" | grep -qx "$D" && break
  echo ""$D" — не флешка (это может быть диск самого Mac). Выберите из списка: $(echo $EXT | sed 's/ /, /g')"
done
NAME=$(diskutil info "$D" | sed -n 's/.*Media Name: *//p')
VOL=$(diskutil info "${D}s1" 2>/dev/null | sed -n 's/.*Volume Name: *//p')
MODE=2
if [ "$VOL" = "PRIEMKA" ]; then
  echo "Это уже флешка приёмки. 1 — обновить систему (отчёты останутся), 2 — стереть всё"
  read -r -p "Выбор (1/2): " MODE
fi
DST=/Volumes/PRIEMKA
if [ "$MODE" = "1" ] && [ "$VOL" = "PRIEMKA" ]; then
  diskutil mount "${D}s1" >/dev/null
  for p in casper EFI boot .disk; do rm -rf "${DST:?}/$p"; done
else
  echo; echo "ВСЕ ДАННЫЕ на "$NAME" ($D) будут удалены."
  read -r -p "Напишите ДА (или YES) для продолжения: " OK
  case "$OK" in ДА|Да|да|YES|Yes|yes) ;; *) echo "Отменено."; read -r -p "Enter — выход"; exit 0;; esac
  diskutil eraseDisk FAT32 PRIEMKA MBRFormat "/dev/$D" || { echo "Не удалось стереть диск"; read -r; exit 1; }
fi
[ -d "$DST" ] || { echo "Флешка не смонтировалась как $DST"; read -r; exit 1; }
echo "Копирую систему (1–3 минуты)…"
for p in casper EFI boot .disk; do ditto --norsrc --noextattr "$SRC/$p" "$DST/$p"; done
[ -d "$DST/ПРИЁМКА" ] || ditto --norsrc --noextattr "$SRC/ПРИЁМКА" "$DST/ПРИЁМКА"
cp -X "Программа приёмки.html" "$DST/ПРИЁМКА/"
find "$DST" -name '._*' -delete 2>/dev/null
sync; diskutil eject "/dev/$D" >/dev/null
echo; echo "Готово! Флешку можно вынимать и загружаться с неё."
read -r -p "Enter — выход"
