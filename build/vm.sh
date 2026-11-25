#!/bin/bash
# Тестовый ПК в QEMU: Secure Boot (ключи Microsoft), флешка = out/priemka-usb.img, NVMe-диск.
# Управление: build/vm.sh start | shot <файл.png> | key <клавиша> | stop
cd "$(dirname "$0")/.."
VM=out/vm; SOCK=$VM/qmp.sock
qmp() { python3 - "$SOCK" "$@" <<'PY'
import json, socket, sys
s = socket.socket(socket.AF_UNIX); s.connect(sys.argv[1]); f = s.makefile("rw")
f.readline(); f.write(json.dumps({"execute": "qmp_capabilities"}) + "\n"); f.flush(); f.readline()
cmd = sys.argv[2]
if cmd == "shot":
    msg = {"execute": "screendump", "arguments": {"filename": sys.argv[3], "format": "png"}}
elif cmd == "key":
    msg = {"execute": "send-key", "arguments": {"keys": [{"type": "qcode", "data": k} for k in sys.argv[3].split("+")]}}
else:
    msg = {"execute": cmd}
f.write(json.dumps(msg) + "\n"); f.flush()
while True:
    r = json.loads(f.readline())
    if "return" in r or "error" in r:
        print(r); break
PY
}
case $1 in
  start)
    cp $VM/OVMF_VARS_4M.ms.fd $VM/vars.fd
    qemu-system-x86_64 -machine q35,smm=on -global driver=cfi.pflash01,property=secure,value=on \
      -drive if=pflash,format=raw,unit=0,file=$VM/OVMF_CODE_4M.secboot.fd,readonly=on \
      -drive if=pflash,format=raw,unit=1,file=$VM/vars.fd \
      -cpu max -smp 4 -m 4096 -accel tcg,thread=multi \
      -device qemu-xhci -drive if=none,id=usb,format=raw,file=out/priemka-usb.img -device usb-storage,drive=usb,bootindex=0 \
      -drive if=none,id=nv,file=$VM/nvme.qcow2 -device nvme,drive=nv,serial=TESTNVME0001 \
      -device usb-kbd -device usb-tablet -vga std -netdev user,id=n -device e1000e,netdev=n,mac=52:54:00:12:34:56 \
      -smbios type=1,manufacturer=TestVendor,product=TestPC,serial=VMSERIAL123 -smbios type=2,serial=BOARD-SN-1 \
      -display none -qmp unix:$SOCK,server,nowait -serial file:$VM/serial.log -daemonize ;;
  shot) qmp shot "$PWD/$2" >/dev/null ;;
  key) qmp key "$2" >/dev/null ;;
  stop) qmp quit >/dev/null 2>&1 ;;
esac
