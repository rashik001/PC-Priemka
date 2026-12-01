#!/bin/sh
# Флешка, с которой загрузились, смонтирована casper'ом в /cdrom только на чтение.
# Делаем её доступной на запись в /run/priemka-flash (туда пишутся отчёты).
T=/run/priemka-flash
mkdir -p $T
if ! mountpoint -q $T; then
  # при «toram» /cdrom — копия флешки в памяти: отчёты туда писать нельзя, нужна сама флешка (по метке)
  if mountpoint -q /cdrom && ! grep -qw toram /proc/cmdline; then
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
# Быстрое обновление программы без перезаписи всей системы: файлы из priemka-update/ в корне
# флешки кладутся поверх /opt/priemka (корень системы живёт в памяти, на флешку ничего не пишется).
for U in $T/priemka-update /cdrom/priemka-update; do
  if [ -d "$U" ]; then
    cp -f "$U"/*.py "$U"/*.sh /opt/priemka/ 2>/dev/null
    chmod +x /opt/priemka/*.sh 2>/dev/null
    echo "обновление программы с флешки ($U): $(ls "$U" | tr '\n' ' ')" >> /run/priemka-diag.txt
    break
  fi
done
[ -w /dev/ttyS0 ] && cat /run/priemka-diag.txt > /dev/ttyS0 2>/dev/null
exit 0
