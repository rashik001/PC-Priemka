# Сборка и отладка

[К описанию проекта](../README.md)

Для повторной сборки USB-системы под Windows после создания rootfs выполните `MSYS_NO_PATHCONV=1 bash build.sh image`.

## Проверка интерфейса

Проверка программы без флешек: `PRIEMKA_FAKE_FLASHES="C:\t\D;C:\t\E"` (папки, в каждой ПРИЁМКА), `PRIEMKA_TEST_DIR=<папка>` — «обновление» пишет в папку без прав администратора.

Проверки загрузочной системы:
- Соберите образ командой `docker build -t priemka-ui build/uitest`. Подготовьте демофлешку командой `mkdir -p out/demo-flash/ПРИЁМКА` и скопируйте `kit/batch.example.json` в `out/demo-flash/ПРИЁМКА/партия.json`.
- `build/uitest/run.sh "<шаги>"` — интерфейс в Xvfb с демо-железом, скриншоты в `build/uitest/shots`.
- `build/vm.sh start|shot|key|stop` — виртуальный ПК (QEMU, Secure Boot с ключами Microsoft, NVMe, e1000e).

## Особенности сборки
- GNU tar из 26.04 не работает под эмуляцией в Docker → сборщик на 24.04, система 26.04.
- `update-initramfs` в chroot видит ядро Docker → при установке пакетов заглушка, initrd собирается явно под ядро образа.
- casper монтирует FAT в iso8859-1 → патч на `utf8,shortname=mixed`, иначе «ПРИЁМКА» превращается в `???????`.
- mtools без `LANG=C.UTF-8` портит кириллические имена в образе.
- Загрузка (замеры с флешек 03.12): 31–35 с, из них ldconfig 5–7 с и console-setup 5–6 с — кэши строятся при сборке, службы замаскированы; hwdb.bin выкинут из initrd. Замеры каждой загрузки — `ПРИЁМКА/загрузка-диагностика.txt`.
