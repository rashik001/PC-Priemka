#!/usr/bin/env python3
"""Приёмка ПК — полноэкранный мастер проверки.

Шаги: характеристики → номер ПК → сверка → автотесты → ручные проверки → вердикт → отчёт на флешку.
Управление: Enter — да/дальше, 2 — плохо, S — пропустить, P — выключить. Мышь тоже работает.
"""
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hw  # noqa: E402
import spec as specmod  # noqa: E402
import storage  # noqa: E402
import tests  # noqa: E402
from util import DEMO, read, run  # noqa: E402

VERSION = "1.1"
C = {"bg": "#ffffff", "fg": "#1d1d1f", "mut": "#6e6e73", "ok": "#1a7f37", "fail": "#c62828",
     "warn": "#9a6700", "skip": "#8e8e93", "info": "#0a58ca", "soft": "#f2f2f5", "bar": "#0a58ca"}
ICON = {"ok": "✔", "fail": "✘", "warn": "!", "skip": "»", "info": "i", "run": "…", "wait": "·"}
BAD_REASONS = {
    "display": ["Полосы или битые пиксели", "Неправильные цвета", "Мерцание", "Нет изображения на части экрана", "Другое"],
    "3d": ["Артефакты, мусор на экране", "Рывки, зависания", "Чёрный экран / вылет", "Другое"],
    "sound": ["Звука нет", "Хрип, искажения", "Только один канал", "Другое"],
}


NOSPEC = {"batch_id": "без-спецификации", "name": "Без спецификации", "spec": {}, "tests": {}}


def spec_short(sp):
    g = sp.get("gpu") or {}
    parts = [(sp.get("cpu") or {}).get("model", ""),
             f"{(sp.get('ram') or {}).get('total_gb')} ГБ" if (sp.get("ram") or {}).get("total_gb") else "",
             g.get("model", "") if g.get("model") else "встроенная графика",
             " + ".join(f"{d.get('kind', '')} {d.get('size_gb')}" for d in sp.get("disks") or [])]
    return " · ".join(p for p in parts if p)


def monitor_geometry(root):
    """(ширина, высота, x, y) экрана для окна по xrandr; если не вышло — весь экран X."""
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    try:
        out = subprocess.run(["xrandr", "--listactivemonitors"], capture_output=True, text=True, timeout=5).stdout
        mons = []
        for ln in out.splitlines()[1:]:
            mm = re.search(r"^\s*\d+:\s+\+?(\*?)\S+\s+(\d+)/\d+x(\d+)/\d+\+(\d+)\+(\d+)", ln)
            if mm:
                mons.append((mm.group(1) == "*", int(mm.group(2)), int(mm.group(3)), int(mm.group(4)), int(mm.group(5))))
        if mons:
            # выходы зеркалятся (session.sh), поэтому берём самый маленький экран из тех, что в (0,0):
            # окно целиком видно на каждом. Если зеркала нет — основной/левый верхний.
            at0 = [x for x in mons if x[3] == 0 and x[4] == 0]
            pick = min(at0, key=lambda x: x[1] * x[2]) if at0 else sorted(mons, key=lambda x: (not x[0], x[3] + x[4]))[0]
            _, w, h, x, y = pick
            if w >= 640 and h >= 480:
                return w, h, x, y
    except Exception:
        pass
    return sw, sh, 0, 0


class App:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Приёмка ПК")
        self.root.configure(bg=C["bg"], cursor="arrow")
        if DEMO and not os.environ.get("PRIEMKA_FULL"):
            self.root.geometry("1280x800")
        else:
            # на флешке нет оконного менеджера: занимаем экран сами — ровно основной монитор,
            # а не весь экран X (при двух выходах он больше монитора, и видно только угол)
            sw, sh, sx, sy = monitor_geometry(self.root)
            self.root.overrideredirect(True)
            self.root.geometry(f"{sw}x{sh}+{sx}+{sy}")
        self.root.update_idletasks()
        self.root.focus_force()
        h = max(self.root.winfo_height(), 600)
        w = max(self.root.winfo_width(), 800)
        self.W, self.H = w, h
        self.s = min(h / 1080, w / 1920) * 1.0 or 1
        if sys.platform != "darwin":
            # размеры шрифтов — как на эталонном экране 96 dpi; иначе драйвер NVIDIA сообщает реальный
            # dpi монитора (140–180), и весь текст раздувается в 1,5–2 раза
            self.root.tk.call("tk", "scaling", 96 / 72)
        fam = "DejaVu Sans"
        f = lambda px, wt="normal": (fam, max(9, int(px * self.s)), wt)
        self.F = {"huge": f(260, "bold"), "big": f(64, "bold"), "title": f(42, "bold"), "text": f(28),
                  "small": f(21), "tiny": f(17), "btn": f(28, "bold"), "mono": ("DejaVu Sans Mono", max(9, int(19 * self.s)))}
        self.keys = {}
        self.root.bind_all("<Key>", self._on_key)
        self.q = queue.Queue()
        self.root.after(100, self._pump)
        self.rep = None
        self.flash = None
        self.batch = {}
        self.acc = None
        self.batches = []

    # ------------------------------------------------------------ каркас
    def _pump(self):
        try:
            while True:
                fn = self.q.get_nowait()
                fn()
        except queue.Empty:
            pass
        self.root.after(80, self._pump)

    def later(self, fn):
        """Вызвать fn в потоке интерфейса."""
        self.q.put(fn)

    def bg(self, work, done):
        def runner():
            try:
                res = work()
            except Exception:
                res = None
                traceback.print_exc()
            self.later(lambda: done(res))
        threading.Thread(target=runner, daemon=True).start()

    def _on_key(self, ev):
        k = (ev.keysym or "").lower()
        alias = {"kp_enter": "return", "space": "space", "escape": "escape", "kp_1": "1", "kp_2": "2",
                 "kp_3": "3", "kp_4": "4", "kp_5": "5", "kp_6": "6", "kp_7": "7", "kp_8": "8", "kp_9": "9", "cyrillic_ery": "s", "cyrillic_ze": "p",
                 "cyrillic_ka": "r", "cyrillic_ve": "d", "cyrillic_es": "c"}
        k = alias.get(k, k)
        fn = self.keys.get(k)
        if fn:
            fn()

    def clear(self, bgc=None):
        self.keys = {"f12": self.shell_hint}
        for w in self.root.winfo_children():
            w.destroy()
        self.root.configure(bg=bgc or C["bg"])
        fr = tk.Frame(self.root, bg=bgc or C["bg"])
        fr.pack(fill="both", expand=True, padx=int(70 * self.s), pady=int(50 * self.s))
        return fr

    def label(self, parent, text, font="text", fg=None, bgc=None, **kw):
        lb = tk.Label(parent, text=text, font=self.F[font], fg=fg or C["fg"], bg=bgc or parent["bg"],
                      justify="left", anchor="w", wraplength=kw.pop("wrap", int(self.W - 160 * self.s)), **kw)
        return lb

    def buttons(self, parent, items, side="bottom"):
        """items: (текст, клавиши, цвет, функция)."""
        row = tk.Frame(parent, bg=parent["bg"])
        row.pack(side=side, fill="x", pady=(int(20 * self.s), 0))
        for text, keys, color, fn in items:
            b = tk.Label(row, text=text, font=self.F["btn"], fg="#fff", bg=color, padx=int(26 * self.s),
                         pady=int(18 * self.s), cursor="hand2")
            b.pack(side="left", padx=(0, int(16 * self.s)))
            b.bind("<Button-1>", lambda _e, f=fn: f())
            for k in keys:
                self.keys[k] = fn
        return row

    def header(self, parent, title, sub=None):
        top = tk.Frame(parent, bg=parent["bg"])
        top.pack(fill="x")
        if self.rep:
            self.label(top, f"№{self.rep['number']:02d}", "title", C["info"]).pack(side="right")
        self.label(top, title, "title").pack(side="left")
        if sub:
            self.label(parent, sub, "small", C["mut"]).pack(fill="x", pady=(int(6 * self.s), 0))

    def shell_hint(self):
        pass

    # ------------------------------------------------------------ 1. старт
    def start(self):
        fr = self.clear()
        self.label(fr, "Приёмка ПК", "big").pack(anchor="w")
        self.label(fr, "Собираю характеристики компьютера…", "text", C["mut"]).pack(anchor="w", pady=20)
        self.bg(self._collect, self.after_inventory)

    def _collect(self):
        inv = hw.inventory()
        return inv

    def after_inventory(self, inv):
        if not inv:
            return self.fatal("Не удалось собрать характеристики. Сфотографируйте экран и сообщите разработчику.")
        self.inv = inv
        self.flash = storage.flash_root()
        acc = storage.load_batch(self.flash) if self.flash else None
        self.batch_warning = None
        if not self.flash:
            self.batch_warning = "Папка ПРИЁМКА на флешке не найдена — отчёт НЕ будет сохранён."
        elif acc is None or (not acc.get("error") and not acc.get("batches")):
            self.batch_warning = "Партия на флешке не задана — сверка со спецификацией не выполняется."
            acc = None
        elif acc.get("error"):
            self.batch_warning = acc["error"] + " — сверка не выполняется."
            acc = None
        self.acc = acc
        self.batches = acc["batches"] if acc else []
        self.batch = NOSPEC
        self.ids = hw.identity(inv)
        prev = storage.find_previous(self.flash, self.ids) if self.flash else None
        if prev:
            self.show_previous(prev)
        else:
            self.pick_batch()

    def show_previous(self, prev):
        fr = self.clear()
        self.label(fr, "Этот компьютер уже проверялся", "title").pack(anchor="w")
        pb = next((b for b in self.batches if b["batch_id"] == prev.get("batch_id")), None)
        tk.Frame(fr, bg=C["bg"], height=int(30 * self.s)).pack()
        self.label(fr, f"№{prev['number']:02d}", "huge", C["info"]).pack(anchor="w")
        self.label(fr, f"Партия: {prev.get('batch_name', '')}\nДата: {prev.get('started', '')[:16]}\n"
                       f"Результат: {prev.get('verdict') or 'проверка не была завершена'}", "text").pack(anchor="w")
        for p in prev.get("problems", [])[:5]:
            self.label(fr, "• " + p, "small", C["fail"]).pack(anchor="w")
        if not pb:
            self.label(fr, "Проверялся в другой приёмке — при перепроверке получит новый номер.",
                       "small", C["mut"]).pack(anchor="w", pady=10)

        def again():
            if pb:
                self.batch = pb
                self.new_number(prev)
            else:
                self.pick_batch()
        items = [("Перепроверить  [Enter]", ["return"], C["info"], again)]
        if pb and len(self.batches) > 1:
            items.append(("Другая партия  [D]", ["d"], C["skip"], lambda: self.pick_batch(keep=prev)))
        items.append(("Выключить  [P]", ["p"], C["skip"], self.poweroff))
        self.buttons(fr, items)

    def pick_batch(self, keep=None):
        """Несколько партий: сверяем железо с каждой и предлагаем самую похожую."""
        if len(self.batches) <= 1:
            self.batch = self.batches[0] if self.batches else NOSPEC
            return self.new_number(keep)
        shown = self.batches[:9]
        res = []  # (партия, строки сверки, совпало, не совпало, всего)
        for bt in shown:
            rows = specmod.compare(bt.get("spec", {}), self.inv)
            ok = sum(r["status"] == "ok" for r in rows)
            bad = sum(r["status"] == "fail" for r in rows)
            res.append((bt, rows, ok, bad, ok + bad + sum(r["status"] == "warn" for r in rows)))
        best = min(res, key=lambda x: (x[3], -x[2]))[0]

        # строки таблицы: параметры, которые заданы хоть в одной партии
        def keyed(rows):
            seen, out = {}, {}
            for r in rows:
                if r["status"] not in ("ok", "fail", "warn"):
                    continue
                k = (r["section"], r["param"])
                seen[k] = seen.get(k, 0) + 1
                out[k + (seen[k],)] = r
            return out
        per = [keyed(x[1]) for x in res]
        order = []
        for kd in per:
            for k in kd:
                if k not in order:
                    order.append(k)

        fr = self.clear()
        self.header(fr, "Из какой партии этот компьютер?",
                    "Сверил железо со всеми партиями. Enter — согласиться с выделенной, или нажмите номер партии.")
        grid = tk.Frame(fr, bg=C["bg"])
        grid.pack(fill="both", expand=True, pady=(int(18 * self.s), 0))
        n = len(shown)
        font = "small" if len(order) <= 10 and n <= 3 else "tiny"
        full = self.W - int(160 * self.s)
        w_param, w_act = int(full * 0.17), int(full * (0.25 if n <= 3 else 0.2))
        w_b = max(int(120 * self.s), (full - w_param - w_act) // n - 12)
        pad = int(5 * self.s)

        def cell(r, c, text, fg=None, bgc=None, wrap=None, fnt=None):
            lb = self.label(grid, text, fnt or font, fg, bgc, wrap=wrap or w_b)
            lb.grid(row=r, column=c, sticky="nsew", padx=1, pady=1, ipadx=pad, ipady=pad)
            return lb

        cell(0, 0, "Параметр", C["mut"], C["soft"], w_param, "tiny")
        cell(0, 1, "В этом ПК", C["mut"], C["soft"], w_act, "tiny")
        for j, (bt, rows, ok, bad, total) in enumerate(res):
            is_best = bt is best
            bgc = C["info"] if is_best else C["soft"]
            fg = "#fff" if is_best else C["fg"]
            info = (f"совпало {ok} из {total}" if total else "спецификация пустая") + ("  ← подходит" if is_best else "")
            hd = cell(0, 2 + j, f"[{j + 1}]  {bt.get('name', '')}\n{info}", fg, bgc, w_b, font)
            hd.configure(cursor="hand2")
            pick = lambda _e=None, bb=bt: self._use_batch(bb, keep)
            hd.bind("<Button-1>", pick)
            self.keys[str(j + 1)] = pick
        for i, k in enumerate(order, 1):
            any_row = next(kd[k] for kd in per if k in kd)
            zebra = C["bg"] if i % 2 else "#f7f7f9"
            cell(i, 0, f"{k[0]}: {k[1].lower()}", C["mut"], zebra, w_param, "tiny")
            cell(i, 1, any_row["actual"], C["fg"], zebra, w_act)
            for j, kd in enumerate(per):
                r = kd.get(k)
                if not r:
                    cell(i, 2 + j, "—  не задано", C["mut"], zebra)
                    continue
                st = r["status"]
                cell(i, 2 + j, f"{ICON[st]}  {r['expected']}", C.get(st, C["fg"]), zebra)
        if not order:
            self.label(grid, "В партиях не задано ни одного параметра — выберите партию по названию.",
                       "text", C["mut"]).grid(row=1, column=0, columnspan=2 + n, sticky="w", pady=20)
        self.buttons(fr, [(f"Партия «{best.get('name', '')}»  [Enter]", ["return", "space"], C["info"],
                           lambda: self._use_batch(best, keep))])

    def _use_batch(self, b, keep=None):
        self.batch = b
        self.new_number(keep)

    def new_number(self, prev=None):
        n = prev["number"] if prev else (storage.next_number(self.flash, self.acc) if self.flash else 0)
        self.rep = {
            "app_version": VERSION, "acceptance_id": (self.acc or {}).get("acceptance_id", ""),
            "batch_id": self.batch["batch_id"], "batch_name": self.batch.get("name", ""),
            "number": n, "uid": (prev or {}).get("uid") or uuid.uuid4().hex[:12], "recheck": bool(prev),
            "serial": hw.short_serial(self.inv), "identity": self.ids, "started": storage.now(),
            "finished": "", "verdict": "", "verdict_code": "progress", "spec": self.batch.get("spec", {}),
            "inventory": self.inv, "compare": [], "tests": [], "manual": [], "problems": [],
            "screen": {"window": f"{self.W}x{self.H}", "tk_scaling": float(self.root.tk.call("tk", "scaling")),
                       "xrandr": read("/run/priemka-xrandr.txt")[:4000]},
        }
        self.rep["compare"] = specmod.compare(self.batch.get("spec", {}), self.inv)
        self.save()  # номер занят сразу — даже если выключат посреди проверки
        fr = self.clear()
        self.label(fr, "Номер этого компьютера", "title", C["mut"]).pack(anchor="center")
        self.label(fr, f"{n:02d}" if n else "—", "huge", C["info"]).pack(anchor="center")
        self.label(fr, "Наклейте этот номер на корпус и на коробку", "big").pack(anchor="center")
        self.label(fr, f"Партия: {self.batch.get('name', '')}", "text", C["mut"]).pack(anchor="center", pady=10)
        if self.batch_warning:
            self.label(fr, "⚠ " + self.batch_warning, "text", C["warn"]).pack(anchor="center", pady=10)
        self.buttons(fr, [("Наклеил — дальше  [Enter]", ["return", "space"], C["info"], self.show_compare)])

    def save(self):
        if self.flash and self.rep:
            try:
                storage.save(self.flash, self.rep)
            except Exception as ex:
                traceback.print_exc()
                self.batch_warning = f"Не удалось записать отчёт на флешку: {ex}"

    # ------------------------------------------------------------ 2. сверка
    def show_compare(self):
        rows = self.rep["compare"]
        fr = self.clear()
        bad = sum(r["status"] == "fail" for r in rows)
        warn = sum(r["status"] == "warn" for r in rows)
        checked = sum(r["status"] in ("ok", "fail", "warn") for r in rows)
        sub = (f"Совпало {checked - bad - warn} из {checked}" + (f" · не совпало: {bad}" if bad else "") +
               (f" · замечаний: {warn}" if warn else "")) if checked else "Спецификация не задана — только характеристики"
        self.header(fr, "Сверка характеристик", sub)
        grid = tk.Frame(fr, bg=C["bg"])
        grid.pack(fill="both", expand=True, pady=(int(20 * self.s), 0))
        hdr = ["", "Узел", "Параметр", "Заявлено", "По факту"]
        widths = [3, 11, 12, 22, 34]
        for i, h in enumerate(hdr):
            self.label(grid, h, "tiny", C["mut"]).grid(row=0, column=i, sticky="w", padx=6)
        font = "small" if len(rows) <= 14 else "tiny"
        wrap = int(self.W * 0.36)
        for j, r in enumerate(rows, 1):
            col = C.get(r["status"], C["fg"])
            self.label(grid, ICON.get(r["status"], ""), font, col).grid(row=j, column=0, sticky="nw", padx=6)
            self.label(grid, r["section"], font, C["mut"]).grid(row=j, column=1, sticky="nw", padx=6)
            self.label(grid, r["param"], font).grid(row=j, column=2, sticky="nw", padx=6)
            self.label(grid, r["expected"], font, wrap=int(self.W * 0.22)).grid(row=j, column=3, sticky="nw", padx=6)
            act = r["actual"] + (f"\n{r['note']}" if r.get("note") else "")
            self.label(grid, act, font, col if r["status"] in ("fail", "warn") else C["fg"],
                       wrap=wrap).grid(row=j, column=4, sticky="nw", padx=6)
        for i, wdt in enumerate(widths):
            grid.columnconfigure(i, minsize=int(wdt * 14 * self.s))
        self.buttons(fr, [("Дальше — тесты  [Enter]", ["return", "space"], C["info"], self.start_tests),
                          ("Без тестов — к итогу  [F]", ["f"], C["skip"], self.finish)])

    # ------------------------------------------------------------ 3. автотесты
    def start_tests(self):
        cfg = {"cpu_s": 60, "ram_s": 120, "disk_s": 15, "gpu_s": 60, "display": True, "3d": True, "sound": False}
        cfg.update(self.batch.get("tests") or {})
        self.cfg = cfg
        plan = []
        if cfg.get("cpu_s"):
            plan.append(("cpu", "Процессор", lambda p, s: tests.test_cpu(cfg, p, s)))
        if cfg.get("ram_s"):
            plan.append(("ram", "Оперативная память", lambda p, s: tests.test_ram(cfg, p, s)))
        if cfg.get("disk_s"):
            plan.append(("disk", "Накопители", lambda p, s: tests.test_disks(cfg, p, s, self.inv)))
        if cfg.get("gpu_s") and self.inv["gpus"]:
            plan.append(("gpu", "Видеокарта", lambda p, s: tests.test_gpu(cfg, p, s, self.inv)))
        self.plan = plan
        self.rep["tests"] = []
        self.run_test(0)

    def run_test(self, i):
        if i >= len(self.plan):
            self.save()
            return self.manual_start()
        key, title, fn = self.plan[i]
        fr = self.clear()
        total = sum(int(self.cfg.get(k + "_s", 0)) for k, _t, _f in self.plan)
        self.header(fr, "Проверка работоспособности", f"Автоматически, около {max(1, round(total / 60))} мин. "
                                                       f"Можно не смотреть — по окончании будут ручные проверки.")
        lst = tk.Frame(fr, bg=C["bg"])
        lst.pack(fill="x", pady=int(30 * self.s))
        for j, (_k, t, _f) in enumerate(self.plan):
            done = self.rep["tests"][j] if j < len(self.rep["tests"]) else None
            st = done["status"] if done else ("run" if j == i else "wait")
            col = C.get(st, C["info"] if st == "run" else C["mut"])
            line = f"{ICON[st]}  {t}" + (f" — {done['summary']}" if done else "")
            self.label(lst, line, "text" if j == i else "small", col).pack(anchor="w", pady=2)
        self.label(fr, title, "big").pack(anchor="w", pady=(int(30 * self.s), 10))
        bar = tk.Canvas(fr, height=int(34 * self.s), bg=C["soft"], highlightthickness=0)
        bar.pack(fill="x")
        status = self.label(fr, "запуск…", "text", C["mut"])
        status.pack(anchor="w", pady=10)
        stop = threading.Event()

        def skip():
            stop.set()
            status.config(text="пропускаю…")
        self.buttons(fr, [("Пропустить  [S]", ["s"], C["skip"], skip)])

        def progress(frac, text):
            def upd():
                try:
                    w = bar.winfo_width()
                    bar.delete("all")
                    bar.create_rectangle(0, 0, int(w * max(0, min(1, frac))), int(34 * self.s), fill=C["bar"], width=0)
                    status.config(text=text)
                except tk.TclError:
                    pass
            self.later(upd)

        def done(res):
            if not res:
                res = {"key": key, "title": title, "status": "fail", "summary": "тест завершился с ошибкой программы",
                       "details": [], "data": {}}
            self.rep["tests"].append(res)
            self.save()
            self.run_test(i + 1)
        self.bg(lambda: fn(progress, stop), done)

    # ------------------------------------------------------------ 4. ручные проверки
    def manual_start(self):
        self.manual_plan = []
        if self.cfg.get("display", True):
            self.manual_plan.append(self.check_colors)
        if self.cfg.get("3d", True):
            self.manual_plan.append(self.check_3d)
        if self.cfg.get("sound"):
            self.manual_plan.append(self.check_sound)
        self.rep["manual"] = []
        self.manual_next()

    def manual_next(self):
        self.save()
        if not self.manual_plan:
            return self.finish()
        self.manual_plan.pop(0)()

    def ask(self, key, title, question, hint=None):
        """Экран вопроса оператору: ✅ / ❌ (с причиной) / ⏭."""
        fr = self.clear()
        self.header(fr, "Ручная проверка: " + title)
        self.label(fr, question, "big").pack(anchor="w", pady=(int(60 * self.s), 10))
        if hint:
            self.label(fr, hint, "text", C["mut"]).pack(anchor="w")

        def rec(status, summary):
            self.rep["manual"].append({"key": key, "title": title, "status": status, "summary": summary,
                                       "details": [], "data": {}})
            self.manual_next()
        self.buttons(fr, [
            ("✔ Всё хорошо  [Enter]", ["return", "1"], C["ok"], lambda: rec("ok", "оператор: всё хорошо")),
            ("✘ Плохо  [2]", ["2"], C["fail"], lambda: self.ask_reason(key, title, rec)),
            ("» Пропустить  [S]", ["s"], C["skip"], lambda: rec("skip", "пропущено оператором")),
            ("↺ Ещё раз  [R]", ["r"], C["info"], lambda: self.repeat_manual(key)),
        ])

    def repeat_manual(self, key):
        {"display": self.check_colors, "3d": self.check_3d, "sound": self.check_sound}[key]()

    def ask_reason(self, key, title, rec):
        fr = self.clear()
        self.header(fr, "Что не так? — " + title)
        reasons = BAD_REASONS.get(key, ["Другое"])
        box = tk.Frame(fr, bg=C["bg"])
        box.pack(fill="x", pady=int(40 * self.s))
        for i, r in enumerate(reasons, 1):
            b = self.label(box, f"  {i}.  {r}", "text", "#fff", bgc=C["fail"], padx=20, pady=12, cursor="hand2")
            b.pack(anchor="w", pady=6, fill="x")
            fn = (lambda r=r: rec("fail", "оператор: " + r.lower()))
            b.bind("<Button-1>", lambda _e, f=fn: f())
            self.keys[str(i)] = fn
        self.buttons(fr, [("Назад  [Esc]", ["escape"], C["skip"], lambda: self.ask(key, title, "Изображение в порядке?"))])

    def check_colors(self):
        colors = [("#ff0000", "красный"), ("#00ff00", "зелёный"), ("#0000ff", "синий"), ("#ffffff", "белый"),
                  ("#000000", "чёрный"), ("grad", "градиент")]
        idx = [0]

        def show():
            if idx[0] >= len(colors):
                return self.ask("display", "Монитор и видеовыход",
                                "Все цвета были ровными, без полос, пятен и мерцания?",
                                "Битые пиксели лучше всего видны на чёрном и белом.")
            col, name = colors[idx[0]]
            self.keys = {}
            for w in self.root.winfo_children():
                w.destroy()
            cv = tk.Canvas(self.root, bg=col if col != "grad" else "#000", highlightthickness=0, cursor="none")
            cv.pack(fill="both", expand=True)
            self.root.update_idletasks()
            w, h = self.root.winfo_width(), self.root.winfo_height()
            if col == "grad":
                steps = 64
                for k in range(steps):
                    v = int(255 * k / (steps - 1))
                    x0, x1 = w * k / steps, w * (k + 1) / steps
                    cv.create_rectangle(x0, 0, x1, h / 3, fill=f"#{v:02x}{v:02x}{v:02x}", width=0)
                    cv.create_rectangle(x0, h / 3, x1, 2 * h / 3, fill=f"#{v:02x}0000", width=0)
                    cv.create_rectangle(x0, 2 * h / 3, x1, h, fill=f"#00{v:02x}{v:02x}", width=0)
            tc = "#000" if col in ("#ffffff", "#00ff00") else "#888"
            cv.create_text(20, h - 20, anchor="sw", fill=tc, font=self.F["tiny"],
                           text=f"{idx[0] + 1}/{len(colors)} {name} — пробел или клик: дальше · S: пропустить проверку")

            def nxt(*_):
                idx[0] += 1
                show()
            cv.bind("<Button-1>", nxt)
            self.keys = {"space": nxt, "return": nxt, "right": nxt,
                         "s": lambda: (self.rep["manual"].append(
                             {"key": "display", "title": "Монитор и видеовыход", "status": "skip",
                              "summary": "пропущено оператором", "details": [], "data": {}}), self.manual_next())}
        show()

    def check_3d(self):
        fr = self.clear()
        self.header(fr, "Ручная проверка: 3D-графика")
        self.label(fr, "Сейчас примерно 40 секунд будет 3D-анимация на весь экран.", "big").pack(anchor="w", pady=40)
        self.label(fr, "Смотрите: нет ли мусора и полос, не дёргается ли картинка, не гаснет ли экран.\n"
                       "Прервать досрочно — Esc.", "text", C["mut"]).pack(anchor="w")

        def go():
            fr2 = self.clear()
            if DEMO:  # на Mac нет glmark2 — показываем вращающийся куб, чтобы было видно, как выглядит шаг
                return self._demo_3d(lambda: after((4321, None)))
            self.label(fr2, "Запускаю 3D…", "big").pack(anchor="center", pady=200)
            self.root.update()
            self.bg(self._run_glmark, after)

        def after(res):
            score, err = res or (None, "не запустилось")
            hint = (f"Результат теста: {score} баллов." if score else "") + (f"  Ошибка: {err}" if err else "")
            self.ask("3d", "3D-графика", "3D-анимация шла плавно и без артефактов?", hint or None)
            if score:
                self.rep.setdefault("data", {})["glmark2"] = score
        self.buttons(fr, [("Запустить  [Enter]", ["return", "space"], C["info"], go),
                          ("» Пропустить  [S]", ["s"], C["skip"], lambda: (self.rep["manual"].append(
                              {"key": "3d", "title": "3D-графика", "status": "skip", "summary": "пропущено оператором",
                               "details": [], "data": {}}), self.manual_next()))])

    def _demo_3d(self, done, seconds=10):
        import math
        for w in self.root.winfo_children():
            w.destroy()
        cv = tk.Canvas(self.root, bg="#0b1020", highlightthickness=0)
        cv.pack(fill="both", expand=True)
        cv.create_text(30, 30, anchor="nw", fill="#8899bb", font=self.F["small"],
                       text="ДЕМО: на флешке здесь 40 с настоящей 3D-графики (glmark2) на весь экран.  Esc — прервать")
        pts = [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
        edges = [(a, b) for a in range(8) for b in range(a + 1, 8) if sum(p != q for p, q in zip(pts[a], pts[b])) == 1]
        t0 = time.time()
        state = {"stop": False}
        self.keys = {"escape": lambda: state.update(stop=True)}

        def frame():
            t = time.time() - t0
            if state["stop"] or t > seconds:
                cv.destroy()
                return done()
            w, h = cv.winfo_width() or self.W, cv.winfo_height() or self.H
            cv.delete("cube")
            ax, ay = t * 1.1, t * 0.7
            sc = min(w, h) * 0.22
            proj = []
            for x, y, z in pts:
                y, z = y * math.cos(ax) - z * math.sin(ax), y * math.sin(ax) + z * math.cos(ax)
                x, z = x * math.cos(ay) + z * math.sin(ay), -x * math.sin(ay) + z * math.cos(ay)
                k = 3.5 / (z + 4.5)
                proj.append((w / 2 + x * sc * k * 1.6, h / 2 + y * sc * k * 1.6))
            for i, (a, b) in enumerate(edges):
                hue = ["#4f8cff", "#3fb950", "#e3b341", "#ff6b6b"][i % 4]
                cv.create_line(*proj[a], *proj[b], fill=hue, width=max(3, int(6 * self.s)), tags="cube")
            self.root.after(16, frame)
        frame()

    def _run_glmark(self):
        if DEMO:
            time.sleep(2)
            return 4321, None
        exe = shutil.which("glmark2")
        if not exe:
            return None, "glmark2 нет в образе"
        cmd = [exe, "--fullscreen", "--annotate"]
        for b in ("build:use-vbo=true", "texture:texture-filter=linear", "shading:shading=phong",
                  "bump:bump-render=normals", "effect2d", "refract", "terrain", "jellyfish", "desktop"):
            cmd += ["-b", b + (":" if ":" in b else ":") + "duration=4.5"]
        code, out = run(cmd, timeout=180)
        import re
        m = re.search(r"glmark2 Score:\s*(\d+)", out)
        if m:
            return int(m.group(1)), None
        return None, (out.strip().splitlines() or ["код " + str(code)])[-1][:160]

    def check_sound(self):
        fr = self.clear()
        self.header(fr, "Ручная проверка: звук")
        self.label(fr, "Подключите наушники или колонки к зелёному гнезду (или используйте динамик монитора).",
                   "text").pack(anchor="w", pady=40)

        def go():
            self.label(fr, "Играет сигнал…", "big", C["info"]).pack(anchor="w")
            self.root.update()
            self.bg(lambda: run("for c in $(aplay -l 2>/dev/null | sed -n 's/^card \\([0-9]*\\):.*device \\([0-9]*\\):.*/\\1,\\2/p'); do "
                                "timeout 3 speaker-test -D plughw:$c -t sine -f 660 -c 2 -l 1 >/dev/null 2>&1; done",
                                timeout=60) if not DEMO else time.sleep(1),
                    lambda _r: self.ask("sound", "Звук", "Звук был слышен в обоих каналах?"))
        self.buttons(fr, [("Воспроизвести  [Enter]", ["return", "space"], C["info"], go),
                          ("» Пропустить  [S]", ["s"], C["skip"], lambda: (self.rep["manual"].append(
                              {"key": "sound", "title": "Звук", "status": "skip", "summary": "пропущено оператором",
                               "details": [], "data": {}}), self.manual_next()))])

    # ------------------------------------------------------------ 5. итог
    def verdict(self):
        probs, codes = [], []
        for r in self.rep["compare"]:
            if r["status"] in ("fail", "warn"):
                codes.append(r["status"])
                probs.append(f"{r['section']} — {r['param'].lower()}: " +
                             (r["note"] if r.get("note") else f"заявлено {r['expected']}, по факту {r['actual']}"))
        for t in self.rep["tests"] + self.rep["manual"]:
            if t["status"] in ("fail", "warn", "skip"):
                codes.append(t["status"])
                probs.append(f"{t['title']}: {t['summary']}" + ("; " + "; ".join(t["details"]) if t.get("details") else ""))
        if not self.rep["tests"] and not self.rep["manual"]:
            codes.append("skip")
            probs.append("тесты работоспособности не проводились")
        code = "fail" if "fail" in codes else ("warn" if codes else "ok")
        self.rep["verdict_code"] = code
        self.rep["verdict"] = {"ok": "ГОДЕН", "warn": "ГОДЕН С ЗАМЕЧАНИЯМИ", "fail": "НЕ ГОДЕН"}[code]
        self.rep["problems"] = probs

    def finish(self):
        self.rep["finished"] = storage.now()
        self.verdict()
        self.save()
        code = self.rep["verdict_code"]
        col = {"ok": C["ok"], "warn": C["warn"], "fail": C["fail"]}[code]
        fr = self.clear(col)
        top = tk.Frame(fr, bg=col)
        top.pack(fill="x")
        self.label(top, f"№{self.rep['number']:02d}", "huge", "#fff").pack(side="left")
        self.label(top, self.rep["verdict"], "big", "#fff").pack(side="left", padx=40)
        box = tk.Frame(fr, bg=col)
        box.pack(fill="both", expand=True, pady=10)
        for p in self.rep["problems"][:9]:
            self.label(box, "• " + p, "small", "#fff").pack(anchor="w", pady=2)
        if len(self.rep["problems"]) > 9:
            self.label(box, f"… и ещё {len(self.rep['problems']) - 9} — см. отчёт", "small", "#fff").pack(anchor="w")
        if not self.rep["problems"]:
            self.label(box, "Характеристики совпадают, все проверки пройдены.", "text", "#fff").pack(anchor="w")
        saved = (f"Отчёт сохранён на флешку: ПРИЁМКА/отчёты/{storage.report_base(self.rep)}.html"
                 if self.flash and not (self.batch_warning or "").startswith("Не удалось") else
                 "⚠ ОТЧЁТ НЕ СОХРАНЁН: " + (self.batch_warning or "флешка недоступна") + " — сфотографируйте экран.")
        self.label(fr, saved, "small", "#fff", bgc=col).pack(anchor="w", pady=(10, 0))
        self.label(fr, "Выключите ПК кнопкой ниже, вставьте флешку в следующий компьютер.", "small", "#fff",
                   bgc=col).pack(anchor="w")
        self.buttons(fr, [("Выключить  [P]", ["p", "return"], "#222", self.poweroff),
                          ("Комментарий  [C]", ["c"], "#444", self.comment),
                          ("Перезагрузить  [R]", ["r"], "#444", self.reboot)])

    def comment(self):
        fr = self.clear()
        self.header(fr, "Комментарий к отчёту")
        txt = tk.Text(fr, font=self.F["text"], height=5, wrap="word", bd=2, relief="solid")
        txt.pack(fill="x", pady=30)
        txt.insert("1.0", self.rep.get("operator_note", ""))
        txt.focus_set()

        def ok():
            self.rep["operator_note"] = txt.get("1.0", "end").strip()
            self.finish()
        self.keys = {}
        b = self.label(fr, "Сохранить", "btn", "#fff", bgc=C["info"], padx=30, pady=16, cursor="hand2")
        b.pack(anchor="w")
        b.bind("<Button-1>", lambda _e: ok())
        txt.bind("<Control-Return>", lambda _e: ok())
        self.label(fr, "Ctrl+Enter — сохранить", "tiny", C["mut"]).pack(anchor="w", pady=8)

    def fatal(self, msg):
        fr = self.clear()
        self.label(fr, "Ошибка", "big", C["fail"]).pack(anchor="w")
        self.label(fr, msg, "text").pack(anchor="w", pady=20)
        self.buttons(fr, [("Выключить  [P]", ["p"], C["skip"], self.poweroff),
                          ("Начать заново  [R]", ["r"], C["info"], self.start)])

    def poweroff(self):
        self._power("poweroff")

    def reboot(self):
        self._power("reboot")

    def _power(self, what):
        fr = self.clear()
        self.label(fr, "Сохраняю и выключаю…", "big").pack(anchor="center", pady=200)
        self.root.update()
        run("sync", timeout=60)
        if DEMO:
            self.root.after(800, self.root.destroy)
            return
        subprocess.Popen(["systemctl", what, "--no-wall"])


def main():
    app = App()
    app.root.after(200, app.start)
    app.root.mainloop()


if __name__ == "__main__":
    main()
