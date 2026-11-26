"""Один экран на все выходы видеокарты.

Если к видеокарте подключено несколько выходов (монитор + ТВ/второй монитор/«фантомный» разъём),
X склеивает их в один большой экран: окно приёмки и 3D-тест (glmark2 --fullscreen) рисуются
на всю эту площадь, а монитор показывает только угол. Ставим всем выходам одно разрешение —
самое маленькое из «родных» (preferred) — и подгоняем под него размер экрана X.
Выход, который не умеет это разрешение, выключаем (но не все сразу).

Запуск: python3 screen.py [--dry-run < вывод_xrandr]
"""
import re
import subprocess
import sys


def parse(text):
    outs, cur = [], None
    for ln in text.splitlines():
        m = re.match(r"^(\S+) (connected|disconnected)( primary)?", ln)
        if m:
            cur = {"name": m.group(1), "connected": m.group(2) == "connected", "primary": bool(m.group(3)),
                   "modes": [], "preferred": None}
            outs.append(cur)
            continue
        m = re.match(r"^\s+(\d+)x(\d+)i?\s+(.*)$", ln)
        if m and cur is not None:
            mode = (int(m.group(1)), int(m.group(2)))
            cur["modes"].append(mode)
            if "+" in m.group(3) and cur["preferred"] is None:
                cur["preferred"] = mode
    for o in outs:
        if o["modes"] and not o["preferred"]:
            o["preferred"] = max(o["modes"], key=lambda x: x[0] * x[1])
    return [o for o in outs if o["connected"] and o["modes"]]


def plan(outs):
    """Список команд xrandr (без самого 'xrandr')."""
    if not outs:
        return []
    if len(outs) == 1:
        o = outs[0]
        w, h = o["preferred"]
        return [["--output", o["name"], "--mode", f"{w}x{h}", "--pos", "0x0", "--primary"], ["--fb", f"{w}x{h}"]]
    target = min((o["preferred"] for o in outs), key=lambda x: x[0] * x[1])
    w, h = target
    cmds, kept = [], []
    for o in sorted(outs, key=lambda o: not o["primary"]):
        if target in o["modes"]:
            args = ["--output", o["name"], "--mode", f"{w}x{h}", "--pos", "0x0"]
            if not kept:
                args.append("--primary")
            kept.append(o["name"])
            cmds.append(args)
    for o in outs:
        if o["name"] not in kept:
            cmds.append(["--output", o["name"], "--off"])
    cmds.append(["--fb", f"{w}x{h}"])
    return cmds


def main():
    if "--dry-run" in sys.argv:
        for c in plan(parse(sys.stdin.read())):
            print("xrandr " + " ".join(c))
        return
    q = subprocess.run(["xrandr", "--query"], capture_output=True, text=True, timeout=10).stdout
    for c in plan(parse(q)):
        r = subprocess.run(["xrandr"] + c, capture_output=True, text=True, timeout=10)
        print("xrandr", " ".join(c), "->", r.returncode, r.stderr.strip()[:200])


if __name__ == "__main__":
    main()
