#!/bin/bash
# Runs inside the privileged amd64 build container.
#   rootfs  — debootstrap + packages (slow, cached in /cache)
#   image   — inject app, squashfs, assemble USB folder + .img
set -euo pipefail
STAGE=${1:-all}
CACHE=/cache
R=$CACHE/rootfs
OUT=/work/out
NV=615
MIRROR=${MIRROR:-http://mirror.truenetwork.ru/ubuntu}  # archive.ubuntu.com из сети заказчика недоступен
SUITE=resolute

in_chroot() { chroot "$R" /usr/bin/env DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 "$@"; }

mount_chroot() {
  mountpoint -q "$R/proc" || mount -t proc proc "$R/proc"
  mountpoint -q "$R/sys"  || mount -t sysfs sys "$R/sys"
  mountpoint -q "$R/dev"  || mount --bind /dev "$R/dev"
  mountpoint -q "$R/dev/pts" || mount --bind /dev/pts "$R/dev/pts"
}
umount_chroot() {
  for m in dev/pts dev sys proc; do umount -l "$R/$m" 2>/dev/null || true; done
}
trap umount_chroot EXIT

stage_rootfs() {
  if [ ! -x "$R/usr/bin/apt-get" ]; then
    rm -rf "$R"; mkdir -p "$R"
    debootstrap --arch=amd64 --variant=minbase \
      --components=main,restricted,universe,multiverse "$SUITE" "$R" "$MIRROR" \
      /usr/share/debootstrap/scripts/gutsy
  fi
  cat > "$R/etc/apt/sources.list.d/ubuntu.sources" <<EOF
Types: deb
URIs: $MIRROR
Suites: $SUITE $SUITE-updates $SUITE-security
Components: main restricted universe multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
EOF
  rm -f "$R/etc/apt/sources.list"
  echo priemka > "$R/etc/hostname"
  cp /etc/resolv.conf "$R/etc/resolv.conf"
  # no recommends, no docs/man in the image
  cat > "$R/etc/apt/apt.conf.d/99priemka" <<'EOF'
APT::Install-Recommends "false";
APT::Install-Suggests "false";
Acquire::http::Timeout "20";
Acquire::Retries "8";
EOF
  cat > "$R/etc/dpkg/dpkg.cfg.d/99nodoc" <<'EOF'
path-exclude=/usr/share/doc/*
path-include=/usr/share/doc/*/copyright
path-exclude=/usr/share/man/*
path-exclude=/usr/share/info/*
path-exclude=/usr/share/locale/*
path-include=/usr/share/locale/ru/*
EOF
  mount_chroot
  in_chroot apt-get update
  in_chroot apt-get -y dist-upgrade
  # update-initramfs внутри контейнера видит ядро Docker (uname -r), а не наше — глушим до этапа image
  if [ ! -e "$R/usr/sbin/update-initramfs.real" ]; then
    in_chroot dpkg-divert --local --rename --divert /usr/sbin/update-initramfs.real --add /usr/sbin/update-initramfs
  fi
  printf '#!/bin/sh\nexit 0\n' > "$R/usr/sbin/update-initramfs"; chmod +x "$R/usr/sbin/update-initramfs"
  in_chroot dpkg --configure -a || true
  in_chroot apt-get install -y \
    zstd linux-image-generic linux-firmware casper initramfs-tools systemd-sysv udev kmod dbus \
    iproute2 ethtool pciutils pci.ids usbutils dmidecode lshw smartmontools nvme-cli hdparm fdisk i2c-tools \
    fio stress-ng lm-sensors util-linux tzdata systemd-timesyncd systemd-resolved procps psmisc kbd console-setup locales \
    xserver-xorg-core xserver-xorg-input-libinput xinit x11-xserver-utils xauth \
    python3 python3-tk fonts-dejavu-core \
    libgl1-mesa-dri libglx-mesa0 libegl-mesa0 mesa-vulkan-drivers libvulkan1 vulkan-tools \
    glmark2-x11 alsa-utils \
    linux-modules-nvidia-$NV-open-generic nvidia-kernel-common-$NV nvidia-utils-$NV \
    libnvidia-gl-$NV libnvidia-compute-$NV xserver-xorg-video-nvidia-$NV
  in_chroot dpkg --configure -a
  in_chroot locale-gen ru_RU.UTF-8 en_US.UTF-8
  echo 'LANG=ru_RU.UTF-8' > "$R/etc/default/locale"
  in_chroot apt-get clean
  rm -rf "$R/var/lib/apt/lists/"*
  umount_chroot
  echo "rootfs ready: $(du -sh "$R" | cut -f1)"
}

stage_image() {
  mount_chroot
  # --- app ---
  rm -rf "$R/opt/priemka"; mkdir -p "$R/opt/priemka"
  cp -r /work/live/priemka/. "$R/opt/priemka/"
  cp -r /work/live/rootfs/. "$R/"
  # файлы правились на Windows — убрать CR, иначе sh-скрипты и хуки не запустятся
  find "$R/opt/priemka" "$R/etc/initramfs-tools" "$R/etc/systemd/system" "$R/etc/modprobe.d" "$R/etc/systemd/network" \
       -type f -exec sed -i 's/\r$//' {} +
  chmod +x "$R/etc/initramfs-tools/hooks/"* "$R/opt/priemka/"*.sh
  rm -rf "$R/opt/priemka/__pycache__"
  if [ ! -x "$R/opt/memtest_vulkan/memtest_vulkan" ]; then
    mkdir -p "$R/opt/memtest_vulkan"
    curl -fsSL https://github.com/GpuZelenograd/memtest_vulkan/releases/download/v0.5.0/memtest_vulkan-v0.5.0_DesktopLinux_X86_64.tar.xz \
      | tar -xJ -C "$R/opt/memtest_vulkan"
    chmod +x "$R/opt/memtest_vulkan/memtest_vulkan"
  fi
  # live user handling: we run as root from our own service, no casper user / no getty on tty1
  in_chroot systemctl enable priemka.service systemd-networkd systemd-timesyncd
  ln -sf /usr/share/zoneinfo/Europe/Moscow "$R/etc/localtime"; echo Europe/Moscow > "$R/etc/timezone"
  in_chroot systemctl mask getty@tty1.service apt-daily.timer apt-daily-upgrade.timer \
     motd-news.timer systemd-networkd-wait-online.service 2>/dev/null || true
  # Ускорение загрузки (замеры с флешек приёмки 03.12: userspace 8–10 с, из них ldconfig 5–7 с, console-setup 5–6 с).
  # Кэши (ld.so.cache, hwdb, каталог журнала) строим при сборке — при загрузке они не пересобираются (это чтение
  # сотен файлов с флешки). Шрифт консоли не нужен — интерфейс в X. Служебные демоны дисков не нужны.
  in_chroot ldconfig
  in_chroot systemd-hwdb update 2>/dev/null || true
  in_chroot journalctl --update-catalog 2>/dev/null || true
  in_chroot systemctl mask ldconfig.service systemd-update-done.service systemd-hwdb-update.service \
     systemd-journal-catalog-update.service console-setup.service keyboard-setup.service setvtrgb.service \
     e2scrub_reap.service e2scrub_all.timer nvmf-autoconnect.service smartmontools.service smartd.service \
     fstrim.timer man-db.timer dpkg-db-backup.timer 2>/dev/null || true
  # casper монтирует FAT в iso8859-1 — кириллица (ПРИЁМКА, отчёты) ломается; монтируем с utf8
  sed -i 's|mount -t ${fstype} -o ro,noatime "${devname}" $mountpoint|mount -t ${fstype} -o ro,noatime$([ "${fstype}" = vfat ] \&\& echo ,utf8,shortname=mixed) "${devname}" $mountpoint|' \
    "$R/usr/share/initramfs-tools/scripts/casper"
  grep -q 'shortname=mixed' "$R/usr/share/initramfs-tools/scripts/casper" || { echo "casper patch failed"; exit 1; }
  printf 'vfat\nnls_utf8\nnls_cp437\nnls_iso8859_1\n' > "$R/etc/initramfs-tools/modules"
  # вернуть настоящий update-initramfs (заглушка нужна была только при установке пакетов)
  if [ -e "$R/usr/sbin/update-initramfs.real" ]; then
    rm -f "$R/usr/sbin/update-initramfs"
    in_chroot dpkg-divert --local --rename --remove /usr/sbin/update-initramfs
  fi
  KV=$(ls "$R/boot" | sed -n 's/^vmlinuz-//p' | sort -V | tail -1)
  rm -f "$R/boot/initrd.img-kernel" "$R"/boot/initrd.img-6.*
  in_chroot update-initramfs -u -k "$KV"
  # проверка: правка casper должна попасть в initrd
  in_chroot bash -c "rm -rf /tmp/u && unmkinitramfs /boot/initrd.img-$KV /tmp/u && grep -q shortname=mixed /tmp/u/scripts/casper && rm -rf /tmp/u" \
    || { echo "ОШИБКА: initrd без правки casper"; exit 1; }
  # Ускорение загрузки: выкинуть из initrd то, что не нужно для поиска флешки (сетевые и видео-драйверы,
  # прошивки к ним). Хуки initramfs-tools тут не помогают — модули копируются уже после хуков, поэтому
  # распаковываем готовый initrd, чистим, пересчитываем зависимости модулей и пакуем обратно.
  # (в системе нет cpio — пакуем своим build/repack_initrd.py; проверено распаковкой: состав совпадает)
  rm -rf "$R/tmp/ird"; mkdir -p "$R/tmp/ird"
  in_chroot unmkinitramfs "/boot/initrd.img-$KV" /tmp/ird
  M=main; [ -d "$R/tmp/ird/main" ] || M=.
  MB="$R/tmp/ird/$M"
  for d in net infiniband gpu media sound bluetooth; do rm -rf "$MB/usr/lib/modules/$KV/kernel/drivers/$d"; done
  # база оборудования udev (14 МБ) для поиска флешки не нужна (в самой системе она есть); initrd меньше — загрузчик читает быстрее
  rm -f "$MB/usr/lib/udev/hwdb.bin" "$MB/etc/udev/hwdb.bin"
  rm -rf "$MB/usr/lib/modules/$KV/kernel/sound"
  # прошивки: только сетевых карт и видеокарт (прошивки USB-контроллеров, напр. Renesas, оставить — без них флешку не найти)
  for f in mellanox liquidio netronome qed qlogic bnx2 bnx2x cxgb4 mrvl ti-connectivity intel/ice intel/ish LENOVO \
           nvidia amdgpu radeon i915 xe; do rm -rf "$MB/usr/lib/firmware/$f" "$MB/lib/firmware/$f"; done
  in_chroot depmod -b "/tmp/ird/$M/usr" "$KV"
  python3 /work/build/repack_initrd.py "$R/tmp/ird" "$R/tmp/initrd.new"
  rm -rf "$R/tmp/ird"
  # проверка до замены: новый initrd распаковывается, в нём правка casper и микрокод
  rm -rf "$R/tmp/u"; mkdir -p "$R/tmp/u"
  in_chroot unmkinitramfs /tmp/initrd.new /tmp/u
  grep -rq shortname=mixed "$R/tmp/u" --include=casper && [ -e "$R/tmp/u/init" -o -e "$R/tmp/u/main/init" ] \
    || { echo "ОШИБКА: initrd после чистки повреждён"; exit 1; }
  rm -rf "$R/tmp/u"
  mv "$R/tmp/initrd.new" "$R/boot/initrd.img-$KV"
  # что занимает место в initrd — для дальнейшего ускорения загрузки
  in_chroot bash -c "rm -rf /tmp/u && unmkinitramfs /boot/initrd.img-$KV /tmp/u && du -ah /tmp/u | sort -rh | head -40; rm -rf /tmp/u" \
    > "$OUT/initrd-top.txt" 2>&1 || true
  echo "initrd: $(du -h "$R/boot/initrd.img-$KV" | cut -f1)"
  umount_chroot

  KVER=$(ls "$R/boot" | sed -n 's/^vmlinuz-//p' | sort -V | tail -1)
  U=$OUT/usb
  rm -rf "$U"; mkdir -p "$U/casper" "$U/EFI/BOOT" "$U/boot/grub" "$U/.disk" "$U/ПРИЁМКА/отчёты"
  cp "$R/boot/vmlinuz-$KVER" "$U/casper/vmlinuz"
  cp "$R/boot/initrd.img-$KVER" "$U/casper/initrd"
  rm -f "$OUT/filesystem.squashfs"
  mksquashfs "$R" "$U/casper/filesystem.squashfs" -noappend -comp zstd -Xcompression-level 15 \
     -e boot -e var/cache/apt -e tmp -wildcards -e 'var/log/*'
  printf '%s' "$(du -sx --block-size=1 "$R" | cut -f1)" > "$U/casper/filesystem.size"
  echo "Priemka PC acceptance live $(TZ=Europe/Moscow date "+%Y-%m-%d %H:%M")" > "$U/.disk/info"
  # загрузчики с подписью Microsoft/Canonical — из репозитория 26.04, без установки в систему
  EB=$CACHE/efi; rm -rf "$EB"; mkdir -p "$EB/x"
  mount_chroot
  in_chroot bash -c 'cd /tmp && rm -f *.deb && apt-get update -qq && apt-get download shim-signed grub-efi-amd64-signed shim-signed-common 2>/dev/null; apt-get download shim-signed grub-efi-amd64-signed && rm -rf /var/lib/apt/lists/*'
  umount_chroot
  for d in "$R"/tmp/*.deb; do dpkg-deb -x "$d" "$EB/x"; done
  rm -f "$R"/tmp/*.deb
  SHIM="$EB/x/usr/lib/shim/shimx64.efi.signed.latest"
  [ -f "$SHIM" ] || SHIM="$EB/x/usr/lib/shim/shimx64.efi.signed"
  cp "$SHIM" "$U/EFI/BOOT/BOOTX64.EFI"
  cp "$EB/x/usr/lib/shim/mmx64.efi" "$U/EFI/BOOT/mmx64.efi" 2>/dev/null || true
  cp "$EB/x/usr/lib/grub/x86_64-efi-signed/gcdx64.efi.signed" "$U/EFI/BOOT/grubx64.efi"
  sed 's/\r$//' /work/live/grub.cfg > "$U/boot/grub/grub.cfg"
  cp /work/kit/batch.example.json "$U/ПРИЁМКА/партия.json"
  cp /work/kit/Программа\ приёмки.html "$U/ПРИЁМКА/" 2>/dev/null || true
  cp /work/kit/README-флешка.txt "$U/ПРИЁМКА/Прочитай.txt" 2>/dev/null || true

  # --- raw image for Rufus(DD)/Etcher and for QEMU tests ---
  SZ_MB=$(( $(du -sm "$U" | cut -f1) + 300 ))
  IMG=$OUT/priemka-usb.img
  rm -f "$IMG"; truncate -s $((SZ_MB + 1))M "$IMG"
  echo 'label: dos
start=2048, type=c, bootable' | sfdisk -q "$IMG"
  mkfs.vfat -F 32 -n PRIEMKA --offset 2048 "$IMG" $((SZ_MB * 1024)) >/dev/null
  export MTOOLS_SKIP_CHECK=1 LANG=C.UTF-8 LC_ALL=C.UTF-8
  ( cd "$U" && mcopy -s -i "$IMG@@1M" ./* ./.disk ::/ )
  echo "image ready: $IMG ($(du -h "$IMG" | cut -f1)), kernel $KVER"
}

case "$STAGE" in
  rootfs) stage_rootfs ;;
  image)  stage_image ;;
  all)    stage_rootfs; stage_image ;;
esac
