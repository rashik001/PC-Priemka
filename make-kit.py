"""Собрать комплект «Приёмка ПК» для Windows: out/Приёмка ПК/
    Приёмка ПК.exe   — программа (её файлы — в папке «программа» рядом) (флешки, позиции из ТЗ, ответственные, акт, запись флешек)
    система/          — система флешки (из ./build.sh image → out/usb)
    Инструкция.txt
Запуск: python make-kit.py   (нужны pywebview и pyinstaller: pip install pywebview pyinstaller)
"""
import os
import shutil
import struct
import subprocess
import sys
import zlib

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "out")
KIT = os.path.join(OUT, "Приёмка ПК")
NAME = "Приёмка ПК"


def icon(path, n=256):
    """Значок: синий квадрат со скруглением и белой галочкой (PNG внутри ICO, без сторонних библиотек)."""
    px = bytearray()
    r = n * 0.18
    pts = [(0.24, 0.52), (0.42, 0.70), (0.76, 0.32)]

    def seg_d(x, y, a, b):
        (x1, y1), (x2, y2) = a, b
        dx, dy = x2 - x1, y2 - y1
        t = max(0, min(1, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
        return ((x - x1 - t * dx) ** 2 + (y - y1 - t * dy) ** 2) ** 0.5
    for j in range(n):
        px.append(0)
        for i in range(n):
            cx, cy = min(max(i, r), n - 1 - r), min(max(j, r), n - 1 - r)
            inside = ((i - cx) ** 2 + (j - cy) ** 2) ** 0.5 <= r
            if not inside:
                px += b"\0\0\0\0"
                continue
            x, y = i / n, j / n
            d = min(seg_d(x, y, pts[0], pts[1]), seg_d(x, y, pts[1], pts[2]))
            px += b"\xff\xff\xff\xff" if d < 0.055 else bytes((10, 88, 202, 255))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(bytes(px), 9)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHII", 0, 0, 0, 0, 1, 32, len(png), 22) + png)


def main():
    usb = os.path.join(OUT, "usb")
    if not os.path.isfile(os.path.join(usb, "casper", "filesystem.squashfs")):
        sys.exit("нет out/usb — сначала соберите систему: MSYS_NO_PATHCONV=1 bash build.sh image")
    subprocess.run([sys.executable, "-X", "utf8", os.path.join(ROOT, "kit", "build_app.py")], check=True)
    work = os.path.join(OUT, "pyi")
    os.makedirs(work, exist_ok=True)
    ico = os.path.join(work, "icon.ico")
    icon(ico)
    d = os.path.join(ROOT, "kit", "desktop")
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--windowed", "--contents-directory", "программа", "--name", NAME,
                    "--icon", ico, "--add-data", f"{os.path.join(d, 'ui.html')};.",
                    "--add-data", f"{os.path.join(ROOT, 'kit', 'tools', 'flash-tool.ps1')};.",
                    "--distpath", os.path.join(work, "dist"), "--workpath", os.path.join(work, "build"),
                    "--specpath", work, os.path.join(d, "priemka_app.py")], check=True)
    if os.path.isdir(KIT):
        shutil.rmtree(KIT)
    # папкой, а не одним файлом: .exe одним файлом при каждом запуске распаковывается во временную папку (+3–5 с)
    shutil.copytree(os.path.join(work, "dist", NAME), KIT, dirs_exist_ok=True)
    shutil.copytree(usb, os.path.join(KIT, "система"))
    shutil.copy2(os.path.join(ROOT, "kit", "README-флешка.txt"), os.path.join(KIT, "Инструкция.txt"))
    size = sum(os.path.getsize(os.path.join(p, f)) for p, _d, fs in os.walk(KIT) for f in fs)
    print(f"готово: {KIT} ({size / 2**30:.1f} ГБ)")


if __name__ == "__main__":
    main()
