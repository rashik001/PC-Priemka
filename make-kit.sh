#!/bin/bash
# Собрать комплект для коллег: out/Приёмка ПК/ (программа, скрипты создания флешки, система, инструкция)
set -euo pipefail
cd "$(dirname "$0")"
python3 kit/build_app.py >/dev/null
[ -f out/usb/casper/filesystem.squashfs ] || { echo "сначала ./build.sh"; exit 1; }
K="out/Приёмка ПК"
rm -rf "${K:?}"; mkdir -p "$K/tools"
cp "kit/Программа приёмки.html" "kit/Создать флешку (Windows).cmd" "kit/Создать флешку (Mac).command" "$K/"
cp kit/tools/make-flash.ps1 "$K/tools/"
cp kit/README-флешка.txt "$K/Инструкция.txt"
cp -R out/usb "$K/система"
cp "kit/Программа приёмки.html" "$K/система/ПРИЁМКА/"
cp out/priemka-usb.img "$K/tools/priemka-usb.img"
du -sh "$K"; ls -la "$K"
