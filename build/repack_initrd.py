"""Собрать initrd из распакованных частей (unmkinitramfs): early-части без сжатия + main, сжатый zstd.
Свой упаковщик cpio (newc), чтобы не зависеть от наличия cpio в системе.
    python3 repack_initrd.py <распакованный_каталог> <выходной_файл>"""
import os
import stat
import subprocess
import sys


def newc(root, only=None, skip=()):
    """only/skip — по первому компоненту пути (например, "kernel" — микрокод)."""
    out, ino = bytearray(), 1
    entries = []
    for dp, dns, fns in os.walk(root):
        if dp == root:
            dns[:] = [d for d in dns if (only is None or d == only) and d not in skip]
            fns = [f for f in fns if only is None and f not in skip]
        dns.sort()
        rel = os.path.relpath(dp, root)
        if rel != ".":
            entries.append(rel)
        for f in sorted(fns):
            entries.append(os.path.normpath(os.path.join(rel, f)))
        for d in list(dns):  # ссылки на каталоги os.walk не обходит — кладём как ссылки
            if os.path.islink(os.path.join(dp, d)):
                entries.append(os.path.normpath(os.path.join(rel, d)))
                dns.remove(d)
    for name in entries:
        p = os.path.join(root, name)
        st = os.lstat(p)
        if stat.S_ISLNK(st.st_mode):
            data = os.readlink(p).encode()
        elif stat.S_ISREG(st.st_mode):
            with open(p, "rb") as fh:
                data = fh.read()
        else:
            data = b""
        nb = name.encode() + b"\0"
        rdev = st.st_rdev if (stat.S_ISCHR(st.st_mode) or stat.S_ISBLK(st.st_mode)) else 0
        hdr = "070701" + "".join(f"{v & 0xFFFFFFFF:08X}" for v in (
            ino, st.st_mode, 0, 0, 1, int(st.st_mtime), len(data), 0, 0,
            os.major(rdev), os.minor(rdev), len(nb), 0))
        ino += 1
        out += hdr.encode() + nb
        out += b"\0" * (-len(out) % 4)
        out += data
        out += b"\0" * (-len(out) % 4)
    nb = b"TRAILER!!!\0"
    out += ("070701" + "".join(f"{v:08X}" for v in (0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(nb), 0))).encode() + nb
    out += b"\0" * (-len(out) % 512)
    return bytes(out)


def main(src, dst):
    parts = [os.path.join(src, d) for d in ("early", "early2", "early3") if os.path.isdir(os.path.join(src, d))]
    main_dir = os.path.join(src, "main") if os.path.isdir(os.path.join(src, "main")) else src
    with open(dst, "wb") as f:
        if parts:
            for p in parts:
                f.write(newc(p))
            main = newc(main_dir)
        else:
            # unmkinitramfs слил всё в одно дерево: микрокод (kernel/…) — отдельным несжатым архивом в начале,
            # иначе ядро его не подхватит при загрузке
            if os.path.isdir(os.path.join(main_dir, "kernel")):
                f.write(newc(main_dir, only="kernel"))
            main = newc(main_dir, skip=("kernel",))
        f.write(subprocess.run(["zstd", "-q", "-19", "-T0", "-c"], input=main,
                               capture_output=True, check=True).stdout)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
