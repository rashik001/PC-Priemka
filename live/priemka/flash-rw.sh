#!/bin/sh
# Флешка, с которой загрузились, смонтирована casper'ом в /cdrom только на чтение.
# Делаем её доступной на запись в /run/priemka-flash (туда пишутся отчёты).
T=/run/priemka-flash
mkdir -p $T
if ! mountpoint -q $T; then
  if mountpoint -q /cdrom; then
    mount -o remount,rw /cdrom 2>/dev/null
    mount --bind /cdrom $T
  else
    # запасной путь: найти флешку по метке
    D=$(blkid -L PRIEMKA 2>/dev/null)
    [ -n "$D" ] && mount -t vfat -o rw,utf8,shortname=mixed "$D" $T
  fi
fi
# диагностика — в последовательный порт и в файл (видно в QEMU и через Alt+F2)
{
  echo "=== priemka diag $(date) ==="
  findmnt -no TARGET,SOURCE,FSTYPE,OPTIONS /cdrom $T 2>&1
  ls -la $T 2>&1 | head -20
} > /run/priemka-diag.txt 2>&1
[ -w /dev/ttyS0 ] && cat /run/priemka-diag.txt > /dev/ttyS0 2>/dev/null
exit 0
