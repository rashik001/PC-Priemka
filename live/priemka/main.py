#!/usr/bin/env python3
"""Приёмка ПК — полноэкранный мастер проверки.

Шаги: характеристики → позиция → сверка с ТЗ → автотесты → ручные проверки → вердикт → отчёт на флешку.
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
     "warn": "#9a6700", "skip": "#8e8e93", "info": "#0a58ca", "soft": "#f2f2f5", "bar": "#0a58ca",
     "extra": "#a86b00", "pending": "#8e8e93"}
ICON = {"ok": "✔", "fail": "✘", "warn": "✘", "skip": "–", "info": "", "run": "…", "wait": "·",
        "extra": "▲", "pending": "?"}
BG = {"fail": "#fdecea", "extra": "#fff3cd", "warn": "#fff8e1"}  # фон строк итоговой таблицы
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


RUN_MARK = "/run/priemka.running"  # есть при старте — прошлый запуск программы оборвался (вылет)
TEST_NAMES = {"cpu": "процессор", "ram": "память", "disk": "накопители", "gpu": "видеокарта"}
TEST_TITLES = {"cpu": "Процессор", "ram": "Оперативная память", "disk": "Накопители", "gpu": "Видеокарта"}


def _protect_ui():
    """Программа и X-сервер — последние кандидаты на убийство при нехватке памяти (тесты — первые, см. tests._spawn)."""
    if DEMO:
        return
    pids = ["self"] + run("pidof Xorg xinit X", 5)[1].split()
    for pid in pids:
        try:
            with open(f"/proc/{pid}/oom_score_adj", "w") as f:
                f.write("-900")
        except Exception:
            pass


def _uptime():
    try:
        with open("/proc/uptime") as f:
            return round(float(f.read().split()[0]), 1)
    except Exception:
        return None


class App:
    def __init__(self):
        App.T_START = _uptime()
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
        self._wheel = None
        for ev in ("<MouseWheel>", "<Button-4>", "<Button-5>"):  # Windows/Mac и Linux (X11)
            self.root.bind_all(ev, self._on_wheel)
        self.q = queue.Queue()
        self.root.after(100, self._pump)
        self.rep = None
        self.flash = None
        self.batch = {}
        self.acc = None
        self.batches = []
        self.crashed_test = None
        self.partial = None
        self._bgd = None  # фоновый тест накопителей
        _protect_ui()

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
                self.last_error = None
            except Exception as ex:
                res = None
                traceback.print_exc()
                # текст ошибки — на экран и в отчёт, иначе причину не узнать (журнал в /run пропадает)
                self.last_error = (f"{type(ex).__name__}: {ex}", traceback.format_exc().splitlines()[-6:])
            self.later(lambda: done(res))
        threading.Thread(target=runner, daemon=True).start()

    def _on_key(self, ev):
        k = (ev.keysym or "").lower()
        if isinstance(ev.widget, tk.Entry) and not (k in ("return", "kp_enter", "escape") or re.fullmatch(r"f\d+", k)):
            return  # в поле ввода буквы — это текст, а не горячие клавиши
        alias = {"kp_enter": "return", "space": "space", "escape": "escape", "kp_1": "1", "kp_2": "2",
                 "kp_3": "3", "kp_4": "4", "kp_5": "5", "kp_6": "6", "kp_7": "7", "kp_8": "8", "kp_9": "9", "cyrillic_ery": "s", "cyrillic_ze": "p",
                 "cyrillic_ka": "r", "cyrillic_shcha": "o", "cyrillic_ve": "d", "cyrillic_es": "c", "cyrillic_ef": "a"}
        k = alias.get(k, k)
        fn = self.keys.get(k)
        if fn:
            fn()

    def clear(self, bgc=None):
        self.keys = {"f12": self.shell_hint}
        self._wheel = None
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

    def scroll_area(self, parent, bgc=None):
        """Область, которая прокручивается, если не помещается: колесо мыши, ↑↓, PgUp/PgDn, Home/End,
        полоса справа. Кнопки экрана создавать ДО неё — тогда они всегда видны внизу."""
        bgc = bgc or parent["bg"]
        outer = tk.Frame(parent, bg=bgc)
        outer.pack(fill="both", expand=True, pady=(int(10 * self.s), 0))
        cv = tk.Canvas(outer, bg=bgc, highlightthickness=0, yscrollincrement=int(36 * self.s))
        sb = tk.Scrollbar(outer, orient="vertical", command=cv.yview, width=int(26 * self.s))
        inner = tk.Frame(cv, bg=bgc)
        win = cv.create_window(0, 0, window=inner, anchor="nw")
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        hint = self.label(parent, "Не помещается: прокрутка колесом мыши, стрелками ↑↓ или PgUp/PgDn",
                          "tiny", C["mut"])

        def fit(_e=None):
            cv.configure(scrollregion=(0, 0, inner.winfo_reqwidth(), inner.winfo_reqheight()))
            if inner.winfo_reqheight() > cv.winfo_height() > 1:
                if not sb.winfo_ismapped():
                    sb.pack(side="right", fill="y", before=cv)
                    hint.pack(side="bottom", anchor="w", before=outer)
            elif sb.winfo_ismapped():
                sb.pack_forget()
                hint.pack_forget()
                cv.yview_moveto(0)
        inner.bind("<Configure>", fit)
        cv.bind("<Configure>", lambda e: (cv.itemconfigure(win, width=e.width), fit()))

        def step(n, what="units"):
            try:
                cv.yview_scroll(n, what)
            except tk.TclError:
                pass
        self._wheel = step
        self.keys.update({"up": lambda: step(-2), "down": lambda: step(2), "prior": lambda: step(-1, "pages"),
                          "next": lambda: step(1, "pages"), "home": lambda: cv.yview_moveto(0),
                          "end": lambda: cv.yview_moveto(1)})
        return inner

    def _on_wheel(self, ev):
        if self._wheel:
            self._wheel(-2 if (getattr(ev, "num", 0) == 4 or getattr(ev, "delta", 0) > 0) else 2)

    def header(self, parent, title, sub=None, back=None):
        top = tk.Frame(parent, bg=parent["bg"])
        top.pack(fill="x")
        if back:
            self.back_btn(top, back).pack(side="left", padx=(0, int(24 * self.s)))
        if self.rep:
            self.label(top, f"№{self.rep['number']:02d}", "title", C["info"]).pack(side="right")
        self.label(top, title, "title").pack(side="left")
        if sub:
            self.label(parent, sub, "small", C["mut"]).pack(fill="x", pady=(int(6 * self.s), 0))

    def back_btn(self, parent, fn, text="←  Назад  [Esc]"):
        """Шаг назад: кнопка и Esc. В поле ввода Esc тоже работает (_on_key его пропускает)."""
        bgc = parent["bg"]
        b = tk.Label(parent, text=text, font=self.F["small"], fg="#fff", bg="#6e6e73", padx=int(16 * self.s),
                     pady=int(8 * self.s), cursor="hand2")
        b.bind("<Button-1>", lambda _e: fn())
        self.keys["escape"] = fn
        return b

    def shell_hint(self):
        pass

    # ------------------------------------------------------------ 1. старт
    def start(self):
        App.T_SCREEN = _uptime()
        fr = self.clear()
        self.label(fr, "Приёмка ПК", "big").pack(anchor="w")
        self.label(fr, "Собираю характеристики компьютера…", "text", C["mut"]).pack(anchor="w", pady=20)
        self.bg(self._collect, self.after_inventory)

    def _collect(self):
        inv = hw.inventory()
        threading.Thread(target=self._boot_diag, args=(inv,), daemon=True).start()
        return inv

    @staticmethod
    def _boot_diag(inv):
        """Куда ушло время загрузки — в файл на флешку (чтобы ускорять дальше по фактам)."""
        if DEMO:
            return
        try:
            out = ["== systemd-analyze", run(["systemd-analyze"], 20)[1],
                   "== самые долгие службы", "\n".join(run(["systemd-analyze", "blame"], 20)[1].splitlines()[:20]),
                   "== критическая цепочка", run(["systemd-analyze", "critical-chain", "priemka.service"], 20)[1],
                   "== сбор характеристик, с", " · ".join(f"{k} {v}" for k, v in (inv.get("timing") or {}).items()),
                   "== программа: запуск / первый экран, с от включения ядра",
                   f"{getattr(App, 'T_START', '?')} / {getattr(App, 'T_SCREEN', '?')}",
                   "== ядро и initrd (флешка найдена, система смонтирована)",
                   "\n".join(ln for ln in run("dmesg", 20)[1].splitlines()
                             if re.search(r"Run /init|usb-storage|Attached SCSI removable|squashfs|loop0|EXT4-fs|"
                                          r"Freeing unused kernel|systemd\[1\]: systemd |NVRM: loading", ln))[:6000]]
            d = storage.flash_root()
            if d:
                with open(os.path.join(d, "загрузка-диагностика.txt"), "w", encoding="utf-8") as f:
                    f.write("\n".join(out))
        except Exception:
            pass

    def after_inventory(self, inv):
        if not inv:
            return self.fatal("Не удалось собрать характеристики. Сфотографируйте экран и сообщите разработчику.")
        self.inv = inv
        self.flash = storage.flash_root()
        acc = storage.load_batch(self.flash) if self.flash else None
        self.batch_warning = None
        if not self.flash:
            self.batch_warning = ("Флешка недоступна на запись" + (f" ({storage.LAST_ERROR})" if storage.LAST_ERROR else "")
                                  + " — отчёт НЕ будет сохранён. Переподключите флешку: в конце будет кнопка «Сохранить ещё раз».")
        elif acc is None or (not acc.get("error") and not acc.get("batches")):
            self.batch_warning = "Позиции на флешке не заданы — сверка с ТЗ не выполняется."
            acc = None
        elif acc.get("error"):
            self.batch_warning = acc["error"] + " — сверка не выполняется."
            acc = None
        self.acc = acc
        self.batches = acc["batches"] if acc else []
        if getattr(App, "CRASHED", False) and self.flash:  # прошлый запуск оборвался — журнал на флешку
            App.CRASHED = False
            try:
                d = os.path.join(self.flash, "журналы")
                os.makedirs(d, exist_ok=True)
                with open("/run/priemka.log", encoding="utf-8", errors="replace") as f:
                    log = f.read()[-300000:]
                with open(os.path.join(d, f"сбой_{storage.now()[:19].replace(':', '-').replace('T', '_')}.log"), "w",
                          encoding="utf-8") as f:
                    f.write(log)
            except Exception:
                traceback.print_exc()
        self.batch = NOSPEC
        self.ids = hw.identity(inv)
        prev = storage.find_previous(self.flash, self.ids) if self.flash else None
        # тест накопителей — сразу, фоном, у каждого ПК (если в прошлый раз ПК завис не на нём)
        self._bgd = None
        if self._crashed_on(prev) != "disk":
            self._bg_disk_start()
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
        self.label(fr, f"Позиция: {prev.get('batch_name', '')}\nДата:{prev.get('started', '')[:16]}\n"
                       f"Результат: {prev.get('verdict') or 'проверка не была завершена'}", "text").pack(anchor="w")
        rt = self._crashed_on(prev)
        if rt:
            self.label(fr, f"⚠ Проверка оборвалась на тесте «{TEST_NAMES.get(rt, rt)}»: ПК завис, перезагрузился или "
                           "программа вылетела. При перепроверке этот тест повторяться не будет — он попадёт в замечания.",
                       "small", C["warn"]).pack(anchor="w", pady=(10, 0))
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
            items.append(("Другая позиция  [D]", ["d"], C["skip"], lambda: self.pick_batch(keep=prev)))
        items.append(("Выключить  [P]", ["p"], C["skip"], self.poweroff))
        self.buttons(fr, items)

    @staticmethod
    def _crashed_on(prev):
        if not prev or prev.get("_same") or prev.get("verdict_code") not in ("progress", None, ""):
            return None
        return (prev.get("data") or {}).get("running_test")

    def _vis(self):
        """Требования, которые проверяет оператор глазами (разъёмы, кнопки, блок питания…)."""
        return [q for q in self.batch.get("reqs") or [] if specmod.by_eye(q, self.inv)]

    def pick_batch(self, keep=None):
        """Позицию выбирает оператор. Компьютер сверен со всеми позициями — самая подходящая выделена.
        Подбор — по характеристикам из ТЗ (ядра, кеш, память…), а не по названию процессора."""
        if not self.batches:
            self.batch = NOSPEC
            return self.new_number(keep)
        res = []
        for bt in self.batches:
            rows = specmod.compare_position(bt, self.inv)
            res.append((bt, rows, specmod.score(rows)))
        # меньше несовпадений, потом ближе значения (SSD 980 ГБ ближе к позиции «1000 ГБ», чем к «512 ГБ»)
        best = min(res, key=lambda x: specmod.closeness(x[1]))[0]
        fr = self.clear()
        back = None
        if keep and keep.get("_same"):
            back = lambda: (setattr(self, "batch", keep["_batch"]), self.show_compare())  # передумал — к сверке как было
        elif keep:
            back = lambda: self.show_previous(keep)
        self.header(fr, "Какая это позиция?", "Компьютер сверен со всеми позициями, самая подходящая выделена. "
                                             "Выберите позицию: щелчок или цифра на клавиатуре; Enter — выделенная.", back)
        if self.batch_warning:
            self.label(fr, "⚠ " + self.batch_warning, "small", C["warn"]).pack(anchor="w", pady=(6, 0))
        self.buttons(fr, [(f"Выделенная: {best.get('name', '')[:40]}  [Enter]", ["return", "space"], C["info"],
                           lambda: self._use_batch(best, keep))])
        area = self.scroll_area(fr)
        pad = int(12 * self.s)
        for j, (bt, rows, (bad, extra, ok, total)) in enumerate(res):
            is_best = bt is best
            bgc = C["info"] if is_best else C["soft"]
            fg, mut = ("#fff", "#dde8ff") if is_best else (C["fg"], C["mut"])
            card = tk.Frame(area, bg=bgc, padx=pad, pady=int(8 * self.s), cursor="hand2")
            card.pack(fill="x", pady=int(5 * self.s))
            key = f"[{j + 1}]  " if j < 9 else ""
            self.label(card, key + bt.get("name", "") + (f" · {bt['count']} шт." if bt.get("count") else "") +
                       ("   ← больше всего подходит" if is_best else ""), "text", fg, bgc).pack(anchor="w")
            info = (f"совпало {ok} из {total}" if total else "характеристики не заданы") + \
                   (f" · не совпало {bad}" if bad else "") + \
                   (f" · больше заявленного {extra} (нужно допсоглашение)" if extra else "")
            self.label(card, info, "small", fg if not bad or is_best else C["fail"], bgc).pack(anchor="w")
            why = [("✘ ", r) for r in rows if r["status"] == "fail"][:3] + \
                [("▲ ", r) for r in sorted((r for r in rows if r["status"] == "extra"), key=lambda r: -r.get("dist", 0))][:2]
            for mark, r in why:
                self.label(card, f"{mark}{r['param']}: заявлено {r['expected']}, здесь {r['actual']}", "tiny", mut,
                           bgc).pack(anchor="w")
            pick = lambda _e=None, bb=bt: self._use_batch(bb, keep)
            for w in [card] + card.winfo_children():
                w.bind("<Button-1>", pick)
            if j < 9:
                self.keys[str(j + 1)] = pick

    def _use_batch(self, b, keep=None):
        self.batch = b
        self.new_number(keep)

    def new_number(self, prev=None):
        """Номер — для имени отчёта и реестра (наклейки сейчас не печатаем — экран с номером не показываем)."""
        n = prev["number"] if prev else (storage.next_number(self.flash, self.acc) if self.flash else 0)
        self.rep = {
            "app_version": VERSION, "acceptance_id": (self.acc or {}).get("acceptance_id", ""),
            "batch_id": self.batch["batch_id"], "batch_name": self.batch.get("name", ""),
            "number": n, "uid": (prev or {}).get("uid") or uuid.uuid4().hex[:12],
            "recheck": prev.get("recheck", False) if (prev or {}).get("_same") else bool(prev),
            "serial": hw.short_serial(self.inv), "mac": hw.primary_mac(self.inv), "identity": self.ids,
            "started": prev["started"] if (prev or {}).get("_same") else storage.now(),
            "finished": "", "verdict": "", "verdict_code": "progress", "spec": self.batch.get("spec", {}),
            "reqs": self.batch.get("reqs", []), "inventory": self.inv, "compare": [], "tests": [], "manual": [],
            "problems": [], "visual": {},
            "screen": {"window": f"{self.W}x{self.H}", "tk_scaling": float(self.root.tk.call("tk", "scaling")),
                       "xrandr": read("/run/priemka-xrandr.txt")[:4000]},
        }
        # ID для маркера на корпусе: цифра флешки + 3 знака, не повторяется между приёмками
        if prev and prev.get("pc_id"):
            self.rep.update(pc_id=prev["pc_id"], id_n=prev.get("id_n"))
        elif self.flash:
            self.rep["id_n"], self.rep["pc_id"] = storage.next_pc_id(self.flash)
        if prev and prev.get("serial_entered"):  # перепроверка: серийник, введённый оператором, сохраняем
            self.rep.update({k: prev[k] for k in ("serial", "serial_entered", "serial_kind", "serial_auto") if k in prev})
        if prev and prev.get("owner"):  # закреплённый ответственный (ставит программа приёмки) — при перепроверке сохраняем
            self.rep["owner"] = prev["owner"]
        if not (prev or {}).get("_same"):
            self.crashed_test = self._crashed_on(prev)
            if self.crashed_test:
                self.rep.setdefault("data", {})["crashed_test"] = self.crashed_test
        self.rep["compare"] = specmod.compare_position(self.batch, self.inv)
        # эталон позиции: первый ПК, прошедший полную проверку. Такие же следующие — без тестов
        self.reference = None
        if self.flash and self.batch is not NOSPEC:
            self.reference = storage.find_reference(self.flash, self.batch["batch_id"], self.rep["uid"], self.acc)
        self.plan = []
        if self._bgd and not self._bgd["done"]:
            self.rep.setdefault("data", {})["running_test"] = "disk"
        self.save()  # номер занят сразу — даже если выключат посреди проверки
        self.show_compare()

    def save(self):
        if self.rep and not self.flash:
            self.flash = storage.flash_root()
            if not self.flash:
                self.batch_warning = "Не удалось записать отчёт на флешку: " + (storage.LAST_ERROR or "флешка недоступна")
        if self.flash and self.rep:
            for attempt in (1, 2):
                try:
                    storage.save(self.flash, self.rep)
                    if (self.batch_warning or "").startswith("Не удалось записать"):
                        self.batch_warning = None  # после перемонтирования записалось
                    return
                except Exception as ex:
                    traceback.print_exc()
                    # флешка отвалилась по USB и вернулась под другим именем — перемонтировать и повторить
                    if attempt == 1 and storage.remount_flash():
                        self.flash = os.path.join(storage.MNT, storage.DIR_NAME)
                        os.makedirs(os.path.join(self.flash, storage.REPORTS), exist_ok=True)
                        self.rep.setdefault("data", {})["flash_remounted"] = storage.now()
                        continue
                    usb = storage.usb_events()
                    self.rep.setdefault("data", {})["usb_events"] = usb
                    self.batch_warning = f"Не удалось записать отчёт на флешку: {ex}" + \
                        (f". Ядро: {usb[-1]}" if usb else "")

    # ------------------------------------------------------------ 2. сверка
    def show_compare(self):
        """Сверка пунктами: компонент → его характеристики. ✔ совпало, ✘ нет, ▲ больше заявленного (допсоглашение),
        ? — проверится позже (скорость SSD — тестом, разъёмы — осмотром в конце)."""
        rows = self.rep["compare"]
        fr = self.clear()
        bad = sum(r["status"] == "fail" for r in rows)
        extra = sum(r["status"] == "extra" for r in rows)
        checked = sum(r["status"] in ("ok", "fail", "extra") for r in rows)
        sub = (f"Совпало {checked - bad - extra} из {checked}" + (f" · не совпало: {bad}" if bad else "") +
               (f" · больше заявленного: {extra} (допсоглашение)" if extra else "")) \
            if checked else "ТЗ не задано — показаны только характеристики"
        self.header(fr, ("Сверка с контрактом: " if self.batch.get("source_kind") == "contract" else "Сверка с ТЗ: ") +
                    self.batch.get("name", "")[:50], sub,
                    self.back_to_batch if len(self.batches) > 1 else None)
        if self.batch_warning:
            self.label(fr, "⚠ " + self.batch_warning, "small", C["warn"]).pack(anchor="w", pady=(6, 0))
        # эталон позиции
        ref, diff = self.reference, None
        items = [("Дальше — тесты  [Enter]", ["return", "space"], C["info"], self.choose_tests),
                 ("Без тестов  [F]", ["f"], C["skip"], self.to_end)]
        if ref:
            diff = specmod.components_diff(ref.get("inventory") or {}, self.inv)
            name = f"эталона №{ref['number']:02d}" + (f" с флешки {ref.get('station') or 'другой'}" if ref.get("_other_flash") else "")
            need = [k for k in ("cpu", "ram", "disk", "gpu") if k in {specmod.DIFF_TEST.get(d[0]) for d in diff}]
            if not diff:
                self.label(fr, f"✔ Комплектующие такие же, как у {name} (прошёл полную проверку "
                               f"{ref.get('started', '')[:10]}) — тесты не нужны.", "small", C["ok"]).pack(anchor="w", pady=(6, 0))
                items = [("Дальше без тестов  [Enter]", ["return", "space"], C["info"], self.use_reference),
                         ("Всё равно провести тесты  [T]", ["t"], C["skip"], self.choose_tests)]
            elif need:
                what = ", ".join(TEST_NAMES[k] for k in need)
                self.label(fr, f"⚠ Отличается от {name}: " + "; ".join(f"{k}: {a} → {b}" for k, a, b in diff) +
                           f". Остальное как у эталона — тесты только: {what}.", "small", C["warn"]).pack(anchor="w", pady=(6, 0))
                items = [(f"Дальше — тест: {what}  [Enter]", ["return", "space"], C["info"], lambda: self.choose_tests(need)),
                         ("Все тесты  [T]", ["t"], C["skip"], self.choose_tests),
                         ("Без тестов  [F]", ["f"], C["skip"], self.to_end)]
        elif self.batch is not NOSPEC:
            self.label(fr, "Первый ПК позиции — полная проверка. Он станет эталоном: следующие ПК с такими же "
                           "комплектующими пройдут без тестов.", "small", C["mut"]).pack(anchor="w", pady=(6, 0))
        # кнопки — первыми и внизу: всегда видны, сколько бы ни было строк
        self.buttons(fr, items)
        grid = self.scroll_area(fr)
        sections = []
        for r in rows:
            if not sections or sections[-1][0] != r["section"]:
                sections.append((r["section"], []))
            sections[-1][1].append(r)
        font, pad = "small", int(3 * self.s)
        for i, h in enumerate(["", "", "Заявлено", "По факту"]):
            self.label(grid, h, "tiny", C["mut"]).grid(row=0, column=i + 1, sticky="w", padx=6)
        j = 1
        for name, its in sections:
            sts = {r["status"] for r in its}
            st = next((s for s in ("fail", "warn", "extra", "ok") if s in sts), "")
            self.label(grid, ICON.get(st, ""), font, C.get(st)).grid(row=j, column=0, sticky="nw", padx=4,
                                                                     pady=(pad * 3, 0))
            self.label(grid, name, "text").grid(row=j, column=1, columnspan=4, sticky="w", pady=(pad * 3, 0))
            j += 1
            for r in its:
                s = r["status"] if r["status"] in ("ok", "fail", "extra", "pending", "warn") else ""
                col = C.get(s, C["fg"])
                self.label(grid, ICON.get(s, ""), font, col).grid(row=j, column=1, sticky="nw", padx=(30, 4))
                self.label(grid, r["param"], font, C["mut"], wrap=int(self.W * 0.3)).grid(row=j, column=2, sticky="nw", padx=6)
                self.label(grid, r["expected"], font, wrap=int(self.W * 0.16)).grid(row=j, column=3, sticky="nw", padx=6)
                act = r["actual"] + (f"  — {r['note']}" if r.get("note") else "")
                self.label(grid, act, font, col if s in ("fail", "extra", "pending", "warn") else C["fg"],
                           wrap=int(self.W * 0.3)).grid(row=j, column=4, sticky="nw", padx=6)
                j += 1
        for i, wdt in enumerate([3, 4, 12, 14, 30]):
            grid.columnconfigure(i, minsize=int(wdt * 14 * self.s))

    def back_to_batch(self):
        """С экрана сверки — снова выбор позиции. Тот же отчёт (номер, ID, uid), не новая проверка."""
        keep = dict(self.rep, _same=True, _batch=self.batch)
        self.pick_batch(keep=keep)

    def step_back(self):
        """Назад с осмотра/итога: последняя ручная проверка заново, иначе — к сверке."""
        if self.rep.get("manual"):
            last = self.rep["manual"].pop()
            self.manual_plan = list(getattr(self, "manual_plan", []))
            return self.repeat_manual(last["key"])
        self.show_compare()

    def _ref_test(self, only=None):
        ref = self.reference
        self.rep["reference"] = ref["number"]
        self.rep["reference_uid"] = ref.get("uid")
        what = "остальные тесты" if only or self._bgd else "Тесты"
        return {"key": "ref", "title": "Тесты работоспособности", "status": "ok",
                "summary": f"{what} не проводились: комплектующие как у эталона №{ref['number']:02d}, "
                           f"он прошёл полную проверку", "details": [], "data": {}}

    def use_reference(self):
        """Такой же ПК, как эталон позиции: тесты не проводим, результаты замеров — по эталону."""
        self.rep["tests"] = [self._ref_test()]
        self.rep["manual"] = []
        self.save()
        self.to_end()

    def to_end(self):
        """Перед итогом — осмотр того, что видно только глазами (разъёмы, кнопки, блок питания)."""
        vis = self._vis()
        if vis and not self.rep.get("visual_done"):
            # осмотр — один раз на позицию: следующие ПК берут результат первого осмотренного (с любой флешки)
            src = storage.find_inspected(self.flash, self.batch["batch_id"], self.rep["uid"], self.acc) if self.flash else None
            if not src:
                return self.visual_check(vis)
            ids = {q["id"] for q in vis}
            self.rep["visual"] = {k: v for k, v in (src.get("visual") or {}).items() if k in ids}
            for q in vis:
                self.rep["visual"].setdefault(q["id"], "ok")
            self.rep["visual"]["_src"] = f"по осмотру №{src['number']:02d}"
            self.rep["visual_from"] = src["number"]
            self.rep["visual_done"] = True
        self.finish()

    def reinspect(self):
        """Осмотреть этот ПК самому, а не брать результат первого ПК позиции."""
        self._vis_back = dict(visual=self.rep.get("visual"), visual_done=self.rep.get("visual_done"),
                              visual_from=self.rep.get("visual_from"))
        self.rep["visual"], self.rep["visual_done"] = {}, False
        self.rep.pop("visual_from", None)
        vis = self._vis()
        self.visual_check(vis, back=self._reinspect_cancel)

    def _reinspect_cancel(self):
        self.rep.update({k: v for k, v in self._vis_back.items() if v is not None})
        self.finish()

    def to_end_own(self):
        vis = self._vis()
        self.visual_check(vis)

    def visual_check(self, vis, back=None):
        fr = self.clear()
        self.header(fr, "Осмотр корпуса", "Всё с клавиатуры: ↑↓ — строка, 1 / 2 / 3 — ответ (и сразу следующая строка), "
                                         "←→ — сменить ответ, A — всё как заявлено, Enter — готово. Неотмеченные строки "
                                         "считаются «как заявлено». Осмотр нужен один раз на позицию — следующие ПК возьмут "
                                         "этот результат.", back or self.step_back)
        self.rep.setdefault("visual", {})
        self.rep["visual"].pop("_src", None)
        painters = []

        def all_ok():
            for q in vis:
                self.rep["visual"][q["id"]] = "ok"
            for p in painters:
                p()

        def done():
            for q in vis:
                self.rep["visual"].setdefault(q["id"], "ok")
            self.rep["visual_done"] = True
            self.finish()
        self.buttons(fr, [("Готово — к итогу  [Enter]", ["return"], C["info"], done),
                          ("✔ Всё как заявлено  [A]", ["a"], C["ok"], all_ok)])
        grid = self.scroll_area(fr)
        font, cell = "small", dict(sticky="nsew", padx=2, pady=2, ipadx=int(8 * self.s), ipady=int(4 * self.s))
        rows = []  # (ячейка названия, варианты [(значение)], paint)
        cur = [0]

        def show_cur():
            for j, (nm, _o, _p, zb) in enumerate(rows):
                on = j == cur[0]
                nm.configure(bg="#dbe7ff" if on else zb, text=("▶ " if on else "") + vis[j].get("name", ""))
            if not rows:
                return
            cv = grid.master  # прокрутить, чтобы текущая строка была видна
            try:
                grid.update_idletasks()
                y, hh, ch = rows[cur[0]][0].winfo_y(), max(1, grid.winfo_height()), cv.winfo_height()
                top = cv.canvasy(0)
                if y < top or y + rows[cur[0]][0].winfo_height() > top + ch:
                    cv.yview_moveto(max(0, y - ch / 3) / hh)
            except tk.TclError:
                pass

        def move(d):
            if rows:
                cur[0] = max(0, min(len(rows) - 1, cur[0] + d))
                show_cur()

        def choose(n, step=True):
            if not rows:
                return
            _nm, opts, paint, _zb = rows[cur[0]]
            if n < len(opts):
                self.rep["visual"][vis[cur[0]]["id"]] = opts[n]
                paint()
                if step:
                    move(1)

        def cycle(d):
            if not rows:
                return
            _nm, opts, _p, _zb = rows[cur[0]]
            now = self.rep["visual"].get(vis[cur[0]]["id"], "ok")
            i = opts.index(now) if now in opts else 0
            choose((i + d) % len(opts), step=False)
        self.keys.update({"up": lambda: move(-1), "down": lambda: move(1), "left": lambda: cycle(-1),
                          "right": lambda: cycle(1), "1": lambda: choose(0), "2": lambda: choose(1),
                          "3": lambda: choose(2), "prior": lambda: move(-5), "next": lambda: move(5)})
        for c, h in enumerate(["Что проверить", "Заявлено", "По факту:  1   /   2   /   3"]):
            self.label(grid, h, "tiny", C["mut"], "#e8e8ed").grid(row=0, column=c, columnspan=1 if c < 2 else 3, **cell)
        for i, q in enumerate(vis, 1):
            conds = q.get("conds") or []
            ops = {cd[0] for cd in conds}
            if ops & {">=", ">", "="}:
                opts = [("Как заявлено", "ok"), ("Больше", "extra"), ("Меньше / нет", "fail")]
            elif ops & {"yes", "no"}:
                opts = [("Есть" if "yes" in ops else "Нет", "ok"), ("Нет" if "yes" in ops else "Есть", "fail")]
            else:
                opts = [("Соответствует", "ok"), ("Не соответствует", "fail")]
            zebra = C["bg"] if i % 2 else "#f7f7f9"
            nm = self.label(grid, q.get("name", ""), font, C["fg"], zebra, wrap=int(self.W * 0.38))
            nm.grid(row=i, column=0, **cell)
            self.label(grid, specmod.short_units(q.get("raw", "")), font, C["fg"], zebra, wrap=int(self.W * 0.14)).grid(row=i, column=1, **cell)
            btns = []

            def paint(qid=q["id"], bl=btns):
                cur = self.rep["visual"].get(qid)
                for b, val in bl:
                    on = cur == val
                    b.configure(bg=C[val] if on else C["soft"], fg="#fff" if on else C["fg"])
            for c, (text, val) in enumerate(opts):
                b = self.label(grid, f"{c + 1}  {text}", font, C["fg"], C["soft"], cursor="hand2")
                b.grid(row=i, column=2 + c, **cell)
                b.bind("<Button-1>", lambda _e, qid=q["id"], v=val, p=paint, j=i - 1: (
                    self.rep["visual"].__setitem__(qid, v), p(), cur.__setitem__(0, j), show_cur()))
                btns.append((b, val))
            paint()
            painters.append(paint)
            rows.append((nm, [v for _t, v in opts], paint, zebra))
        grid.columnconfigure(0, weight=1)
        self.root.after(50, show_cur)

    # ------------------------------------------------------------ 3. автотесты
    def _test_cfg(self):
        cfg = {"cpu_s": 60, "ram_s": 120, "disk_s": 15, "gpu_s": 60, "display": True, "3d": True, "sound": False}
        cfg.update(self.batch.get("tests") or {})
        return cfg

    def choose_tests(self, preselect=None):
        """Перед тестами — какие провести. По умолчанию отмечены все (или только нужные, если ПК как эталон,
        но с другим SSD); Enter — «Запустить все тесты» / «Запустить выбранные»."""
        cfg = self._test_cfg()
        auto = [(k, t) for k, t, _f in self._auto_plan(cfg)]
        manual = [(k, t) for k, t in self.MANUAL]
        if getattr(self, "_choice_uid", None) != self.rep["uid"] or preselect is not None or not hasattr(self, "_choice"):
            self._choice_uid = self.rep["uid"]
            keys = [k for k, _t in auto]
            on = set(preselect) if preselect is not None else set(keys)
            on.discard(self.crashed_test)  # на нём ПК завис — по умолчанию не повторяем
            if self._bgd:
                on.add("disk")
            on |= {k for k, _t in manual if cfg.get(k, k != "sound") and preselect is None}
            self._choice = on
        on = self._choice
        mins = {"cpu": cfg.get("cpu_s", 60), "ram": cfg.get("ram_s", 120), "disk": 30 * max(1, len(self.inv.get("disks", []))),
                "gpu": cfg.get("gpu_s", 60), "display": 30, "3d": 45, "sound": 15}
        what = {"cpu": "полная нагрузка, температура, частота", "ram": "проверка памяти на ошибки",
                "disk": "SMART, скорость чтения и записи (как CrystalDiskMark)", "gpu": "видеопамять, температура, шина PCIe",
                "display": "цвета на весь экран — смотрите полосы и битые пиксели", "3d": "3D-анимация ~40 с",
                "sound": "сигнал в колонки или наушники"}
        fr = self.clear()
        self.header(fr, "Какие тесты провести?", "Щелчок или цифра — отметить / снять. Enter — запустить.",
                    self.show_compare)
        items = auto + manual
        n_on = sum(k in on for k, _t in items)

        def go():
            self.start_tests([k for k, _t in auto if k in on], [k for k, _t in manual if k in on])
        main_on = all(k in on for k, _t in items if k != "sound")  # звук — по желанию (нужны колонки)
        label = "Запустить все тесты  [Enter]" if main_on else f"Запустить выбранные ({n_on})  [Enter]"
        btns = [(label, ["return", "space"], C["info"], go)]
        if not main_on:
            btns.append(("Отметить все  [A]", ["a"], C["skip"], lambda: (on.update(k for k, _t in items), self.choose_tests())))
        btns.append(("Без тестов  [F]", ["f"], C["skip"], self.to_end))
        self.buttons(fr, btns)
        area = self.scroll_area(fr)
        pad = int(12 * self.s)
        for j, (k, t) in enumerate(items):
            if j == len(auto):
                self.label(area, "Ручные проверки (смотрит оператор)", "small", C["mut"]).pack(anchor="w", pady=(int(14 * self.s), 0))
            elif j == 0:
                self.label(area, "Автоматические тесты", "small", C["mut"]).pack(anchor="w")
            sel = k in on
            bgc = C["soft"]
            row = tk.Frame(area, bg=bgc, padx=pad, pady=int(6 * self.s), cursor="hand2")
            row.pack(fill="x", pady=int(4 * self.s))
            sec = mins.get(k, 30)
            dur = f"{sec // 60} мин" if sec >= 60 else f"{sec} с"
            self.label(row, f"[{j + 1}]  {'☑' if sel else '☐'}  {t}", "text", C["fg"] if sel else C["mut"], bgc).pack(anchor="w")
            note = what.get(k, "") + f" · ~{dur}"
            if k == "disk" and self._bgd:
                note = what[k] + (" · уже проверено фоном" if self._bgd["done"] else
                                  f" · идёт фоном с включения ПК ({int(self._bgd['frac'] * 100)}%)") + " · всегда"
            if k == self.crashed_test:
                note += " · ⚠ в прошлый раз на этом тесте ПК завис"
            self.label(row, note, "tiny", C["warn"] if k == self.crashed_test else C["mut"], bgc).pack(anchor="w", padx=int(54 * self.s))
            flip = lambda _e=None, kk=k: (on.symmetric_difference_update({kk}) if not (kk == "disk" and self._bgd) else None,
                                          self.choose_tests())
            for w in [row] + row.winfo_children():
                w.bind("<Button-1>", flip)
            if j < 9:
                self.keys[str(j + 1)] = flip

    def _auto_plan(self, cfg):
        plan = []
        if cfg.get("cpu_s"):
            plan.append(("cpu", "Процессор", lambda p, s: tests.test_cpu(cfg, p, s)))
        if cfg.get("ram_s"):
            plan.append(("ram", "Оперативная память", lambda p, s: tests.test_ram(cfg, p, s)))
        if self._bgd:  # тест накопителей уже идёт фоном — первым в списке: дождаться его, потом нагрузочные
            plan.insert(0, ("disk", "Накопители", self._bg_disk_wait))
        elif cfg.get("disk_s"):
            plan.append(("disk", "Накопители", lambda p, s: tests.test_disks(cfg, p, s, self.inv)))
        # тест видеопамяти — только у дискретной карты: у встроенной своей памяти нет (это ОЗУ, её проверяет
        # тест памяти), а memtest_vulkan на встроенной графике забирает ОЗУ и вешал ПК (позиция 1, 03.12)
        if cfg.get("gpu_s") and any(not g["integrated"] for g in self.inv["gpus"]):
            plan.append(("gpu", "Видеокарта", lambda p, s: tests.test_gpu(cfg, p, s, self.inv)))
        return plan

    def start_tests(self, only=None, manual=None):
        """Тесты. only — какие автотесты (None — все); manual — какие ручные проверки (None — как в позиции).
        Есть эталон и выбраны не все — остальное по эталону; эталона нет — невыбранные «не проводились»."""
        cfg = self._test_cfg()
        if manual is not None:
            for k, _t in self.MANUAL:
                cfg[k] = k in manual
        self.cfg = cfg
        full = self._auto_plan(cfg)
        keys = [k for k, _t, _f in full]
        sel = keys if only is None else [k for k in keys if k in only or (k == "disk" and self._bgd)]
        self.partial = sel if self.reference and set(sel) != set(keys) else None
        if not self.partial:
            self.rep.pop("reference", None)
            self.rep.pop("reference_uid", None)
        plan = [x for x in full if x[0] in sel]
        self.rep["tests"] = []
        k = self.crashed_test
        if k in keys and k not in sel:
            # в прошлый раз на этом тесте ПК завис/перезагрузился — второй раз не вешаем, а пишем в замечания
            self._crashed_res = {"key": k, "title": TEST_TITLES.get(k, k),
                                 "status": "warn", "summary": "не проводился: в прошлый раз на этом тесте ПК завис "
                                                              "или перезагрузился", "details": [], "data": {}}
        else:
            self._crashed_res = None
        self._unselected = [] if self.partial else [(x, t) for x, t, _f in full if x not in sel and x != k]
        self.plan = plan
        self.skipping_all = False
        self.tests_back = False
        self.run_test(0)

    def _tests_done(self):
        """Все автотесты пройдены: дописать «оборвался в прошлый раз» и «остальное — по эталону»."""
        if getattr(self, "_crashed_res", None):
            self.rep["tests"].append(self._crashed_res)
            self._crashed_res = None
        if self.partial and self.reference and not any(t["key"] == "ref" for t in self.rep["tests"]):
            self.rep["tests"].append(self._ref_test(self.partial))
        for k, t in getattr(self, "_unselected", []):
            self.rep["tests"].append({"key": k, "title": t, "status": "skip", "summary": "не проводился (не выбран)",
                                      "details": [], "data": {}})
        self._unselected = []

    MANUAL = (("display", "Монитор и видеовыход"), ("3d", "3D-графика"), ("sound", "Звук"))

    def skip_rest(self):
        """«Пропустить все тесты»: всё, что ещё не пройдено (авто и ручное), — «пропущено», и сразу к итогу."""
        sk = lambda k, t: {"key": k, "title": t, "status": "skip", "summary": "пропущено оператором",
                           "details": [], "data": {}}
        done = {x["key"] for x in self.rep.get("tests", []) + self.rep.get("manual", [])}
        for k, t, _f in getattr(self, "plan", []):
            if k not in done and not (k == "disk" and self._bgd):  # фоновый тест дисков — дождёмся перед итогом
                self.rep["tests"].append(sk(k, t))
        self._tests_done()
        self.rep.setdefault("manual", [])
        cfg = getattr(self, "cfg", {})
        for k, t in self.MANUAL:
            if k not in done and cfg.get(k, k != "sound"):
                self.rep["manual"].append(sk(k, t))
        self.manual_plan = []
        self.to_end()

    def run_test(self, i):
        if i >= len(self.plan):
            self._tests_done()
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
            if done and done.get("list") and done.get("details"):  # накопители — списком под строкой
                self.label(lst, f"{ICON[st]}  {t}", "small", col).pack(anchor="w", pady=2)
                self.label(lst, "\n".join(done["details"]), "tiny", C["fg"]).pack(anchor="w", padx=int(36 * self.s))
                continue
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
        def skip_all():
            self.skipping_all = True
            stop.set()
            status.config(text="пропускаю все тесты…")
        def back():
            self.tests_back = True
            stop.set()
            status.config(text="останавливаю тест…")
        self.buttons(fr, [("Пропустить этот  [S]", ["s"], C["skip"], skip),
                          ("Пропустить все тесты  [A]", ["a"], C["skip"], skip_all),
                          ("←  К сверке  [Esc]", ["escape"], "#6e6e73", back)])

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
            self.rep.setdefault("data", {}).pop("running_test", None)
            if not res:
                err, tb = getattr(self, "last_error", None) or ("неизвестная ошибка", [])
                res = {"key": key, "title": title, "status": "fail",
                       "summary": f"тест завершился с ошибкой программы: {err}", "details": tb, "data": {}}
            if getattr(self, "tests_back", False):  # оператор вернулся к сверке — тесты не засчитываем
                self.tests_back = False
                self.rep["tests"] = []
                self.save()
                return self.show_compare()
            self.rep["tests"].append(res)
            self.save()
            if self.skipping_all:
                return self.skip_rest()
            self.run_test(i + 1)
        # какой тест идёт — на флешку: если ПК зависнет, при перепроверке будет видно, на чём, и тест не повторится
        self.rep.setdefault("data", {})["running_test"] = key
        self.save()
        self.bg(lambda: fn(progress, stop), done)

    # ------------------------------------------------------------ фоновый тест накопителей
    # Диск — то, что у ПК одной позиции бывает разным (03.12: SSD разных производителей в одной позиции), поэтому
    # его проверяем у каждого ПК, даже если остальное — по эталону. Запускается сразу после сбора характеристик:
    # пока оператор смотрит сверку, выбирает тесты и осматривает корпус, тест (~25–50 с на диск) уже идёт.
    # Процессор и экран почти не нагружает. Нагрузочные тесты начинаются только после него — замеры честные.
    def _bg_disk_start(self):
        cfg = {"disk_s": 15}
        for b in self.batches[:1]:
            t = b.get("tests") or {}
            cfg.update({k: t[k] for k in ("disk_s", "disk_write", "gpt_init") if k in t})
        cfg["disk_s"] = cfg.get("disk_s") or 15
        b = self._bgd = {"res": None, "done": False, "frac": 0.0, "text": "запуск…", "stop": threading.Event()}

        def prog(frac, text):
            b["frac"], b["text"] = frac, text

        def work():
            try:
                return tests.test_disks(cfg, prog, b["stop"], self.inv)
            except Exception as ex:
                traceback.print_exc()
                return {"key": "disk", "title": "Накопители", "status": "fail",
                        "summary": f"тест завершился с ошибкой программы: {type(ex).__name__}: {ex}",
                        "details": traceback.format_exc().splitlines()[-6:], "data": {}}

        def done(res):
            b["res"], b["done"] = res, True
            if self.rep and (self.rep.get("data") or {}).get("running_test") == "disk":
                self.rep["data"].pop("running_test")
                self.save()

        threading.Thread(target=lambda: (lambda r: self.later(lambda: done(r)))(work()), daemon=True).start()

    def _bg_disk_wait(self, progress, stop):
        """Пункт «Накопители» в списке тестов: дождаться фонового теста (S — остановить его)."""
        b = self._bgd
        while not b["done"]:
            if stop.is_set():
                if self.tests_back:  # «к сверке» — фоновый тест не останавливаем
                    return {"key": "disk", "title": "Накопители", "status": "skip", "summary": "", "details": [], "data": {}}
                b["stop"].set()
            progress(b["frac"], b["text"])
            time.sleep(0.3)
        return dict(b["res"])

    def _bg_disk_pending(self, cont):
        """Перед итогом: фоновый тест дисков ещё идёт — показать, сколько осталось, и продолжить, когда закончится."""
        b = self._bgd
        if not b or b["done"]:
            return False
        fr = self.clear()
        self.header(fr, "Дожидаемся проверки накопителей", "Тест дисков идёт фоном с включения ПК — осталось немного.")
        bar = tk.Canvas(fr, height=int(34 * self.s), bg=C["soft"], highlightthickness=0)
        bar.pack(fill="x", pady=(int(30 * self.s), 0))
        status = self.label(fr, b["text"], "text", C["mut"])
        status.pack(anchor="w", pady=10)

        def stop():
            b["stop"].set()
            status.config(text="останавливаю…")
        self.buttons(fr, [("Пропустить  [S]", ["s"], C["skip"], stop)])

        def tick():
            if b["done"]:
                return cont()
            try:
                w = bar.winfo_width()
                bar.delete("all")
                bar.create_rectangle(0, 0, int(w * max(0, min(1, b["frac"]))), int(34 * self.s), fill=C["bar"], width=0)
                if not b["stop"].is_set():
                    status.config(text=b["text"])
            except tk.TclError:
                return
            self.root.after(300, tick)
        self.root.after(100, tick)
        return True

    def _put_disk(self):
        """Результат фонового теста дисков — в отчёт (если его там ещё нет)."""
        b = self._bgd
        if b and b["done"] and not any(t.get("key") == "disk" for t in self.rep.get("tests", [])):
            self.rep.setdefault("tests", []).append(dict(b["res"]))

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
            return self.to_end()
        self.manual_cur = self.manual_plan.pop(0)
        self.manual_cur()

    def manual_back(self):
        """Предыдущая ручная проверка заново (её ответ стирается)."""
        if not self.rep.get("manual"):
            return
        last = self.rep["manual"].pop()
        cur = getattr(self, "manual_cur", None)
        if cur:
            self.manual_plan.insert(0, cur)
        self.repeat_manual(last["key"])

    def _mback(self):
        return self.manual_back if self.rep.get("manual") else None

    def ask(self, key, title, question, hint=None):
        """Экран вопроса оператору: ✅ / ❌ (с причиной) / ⏭."""
        fr = self.clear()
        self.header(fr, "Ручная проверка: " + title, back=self._mback())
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
            ("Пропустить все  [A]", ["a"], C["skip"], self.skip_rest),
            ("↺ Ещё раз  [R]", ["r"], C["info"], lambda: self.repeat_manual(key)),
        ])

    def repeat_manual(self, key):
        self.manual_cur = {"display": self.check_colors, "3d": self.check_3d, "sound": self.check_sound}[key]
        self.manual_cur()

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
                           text=f"{idx[0] + 1}/{len(colors)} {name} — пробел или клик: дальше · Esc: назад · S: пропустить проверку · A: пропустить все")

            def prv():
                if idx[0] > 0:
                    idx[0] -= 1
                    show()
                elif self.rep.get("manual"):
                    self.manual_back()

            def nxt(*_):
                idx[0] += 1
                show()
            cv.bind("<Button-1>", nxt)
            self.keys = {"space": nxt, "return": nxt, "right": nxt, "left": prv, "escape": prv, "backspace": prv,
                         "s": lambda: (self.rep["manual"].append(
                             {"key": "display", "title": "Монитор и видеовыход", "status": "skip",
                              "summary": "пропущено оператором", "details": [], "data": {}}), self.manual_next()),
                         "a": self.skip_rest}
        show()

    def check_3d(self):
        fr = self.clear()
        self.header(fr, "Ручная проверка: 3D-графика", back=self._mback())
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
            score, err, gpu = (list(res or (None, "не запустилось")) + [""])[:3]
            hint = (f"Результат: {score} баллов ≈ средние кадры/с по 9 сценам на этом мониторе"
                    f"{' · рисовала ' + gpu if gpu else ''}. Сравнивайте с другими ПК партии: "
                    "у одинаковых ПК баллы близки." if score else "") + (f"  Ошибка: {err}" if err else "")
            disc = [g["name"] for g in self.inv["gpus"] if not g["integrated"]]
            if gpu and disc and not any(k in gpu.lower() for k in ("nvidia", "geforce", "rtx", "radeon rx", "arc")):
                hint += f"\n⚠ Рисовала не видеокарта {disc[0]}, а {gpu}: монитор подключён к разъёму на материнской плате?"
            self.ask("3d", "3D-графика", "3D-анимация шла плавно и без артефактов?", hint or None)
            if score:
                self.rep.setdefault("data", {})["glmark2"] = score
                self.rep["data"]["glmark2_renderer"] = gpu
        self.buttons(fr, [("Запустить  [Enter]", ["return", "space"], C["info"], go),
                          ("» Пропустить  [S]", ["s"], C["skip"], lambda: (self.rep["manual"].append(
                              {"key": "3d", "title": "3D-графика", "status": "skip", "summary": "пропущено оператором",
                               "details": [], "data": {}}), self.manual_next())),
                          ("Пропустить все  [A]", ["a"], C["skip"], self.skip_rest)])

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
        r = re.search(r"GL_RENDERER:\s*(.+)", out)
        gpu = re.sub(r"/PCIe/SSE2|\(.*?\)", "", r.group(1)).strip() if r else ""
        if m:
            return int(m.group(1)), None, gpu
        return None, (out.strip().splitlines() or ["код " + str(code)])[-1][:160]

    def check_sound(self):
        fr = self.clear()
        self.header(fr, "Ручная проверка: звук", back=self._mback())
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
                               "details": [], "data": {}}), self.manual_next())),
                          ("Пропустить все  [A]", ["a"], C["skip"], self.skip_rest)])

    # ------------------------------------------------------------ 5. итог
    def measured(self):
        """Замеры для сверки с ТЗ (скорость SSD): из своего теста накопителей или — без него — у эталона.
        Скорость SSD — лучшего SSD (на ПК с SSD + HDD — это SSD), в «по факту» видно, какого именно."""
        src, rep = "", self.rep
        own = next((x for x in self.rep.get("tests", []) if x.get("key") == "disk" and x.get("data")), None)
        if not own and self.rep.get("reference") and self.reference:
            rep, src = self.reference, f"по эталону №{self.reference['number']:02d}"
        t = next((x for x in rep.get("tests", []) if x.get("key") == "disk"), None)
        data = (t or {}).get("data") or {}
        disks = {d["dev"]: d for d in (rep.get("inventory") or self.inv).get("disks", [])}
        ssd = {k for k, d in disks.items() if d.get("kind") in ("NVMe", "SSD")}
        per = {k: v.get("read_mbps") for k, v in data.items() if isinstance(v, dict) and v.get("read_mbps")}
        rd = sorted(((v.get("read_mbps"), k) for k, v in data.items() if k in ssd and isinstance(v, dict) and v.get("read_mbps")),
                    reverse=True)
        wr = [v.get("write_mbps") for k, v in data.items() if k in ssd and isinstance(v, dict) and v.get("write_mbps")]
        disk = f"{disks[rd[0][1]].get('model', '')}" if rd else ""
        return {"ssd_read_mbps": rd[0][0] if rd else None, "ssd_write_mbps": max(wr) if wr else None,
                "src": src if rd or wr else "", "disk": disk, "per_disk": per if rep is self.rep else {}, "final": True}

    def verdict(self):
        if self.rep.get("reqs"):  # пересверить с ТЗ: теперь есть замеры и осмотр
            self.rep["compare"] = specmod.compare_reqs(self.rep["reqs"], self.inv, self.measured(), self.rep.get("visual"))
        probs, codes, extra = [], [], []
        for r in self.rep["compare"]:
            if r["status"] == "pending":  # осмотр пропущен
                r["status"], r["note"] = "warn", "не проверено"
            if r["status"] in ("fail", "warn"):
                codes.append(r["status"])
                probs.append(f"{r['section']} — {r['param'].lower()}: " +
                             (r["note"] if r.get("note") else f"заявлено {r['expected']}, по факту {r['actual']}"))
            elif r["status"] == "extra":
                extra.append(f"{r['param']}: заявлено {r['expected']}, по факту {r['actual']}")
        for t in self.rep["tests"] + self.rep["manual"]:
            if t["status"] in ("fail", "warn", "skip"):
                codes.append(t["status"])
                det = [] if t.get("list") else t.get("details") or []
                probs.append(f"{t['title']}: {t['summary']}" + ("; " + "; ".join(det) if det else ""))
        if not any(t["key"] != "disk" for t in self.rep["tests"]) and not self.rep["manual"]:
            codes.append("skip")
            probs.append("тесты работоспособности не проводились")
        code = "fail" if "fail" in codes else ("warn" if codes else "ok")
        if self.rep.get("operator_note"):  # комментарий не меняет вердикт, но виден в сводке и акте
            probs.append("Комментарий оператора: " + self.rep["operator_note"])
        self.rep["verdict_code"] = code
        self.rep["agreement"] = extra  # больше заявленного — годен, но нужно допсоглашение
        self.rep["verdict"] = {"ok": "ГОДЕН", "warn": "ГОДЕН С ЗАМЕЧАНИЯМИ", "fail": "НЕ ГОДЕН"}[code] + \
            (" · НУЖНО ДОПСОГЛАШЕНИЕ" if extra and code != "fail" else "")
        self.rep["problems"] = probs
        # полная проверка (все тесты, ничего не пропущено) — этот ПК может быть эталоном позиции
        done = {t["key"] for t in self.rep["tests"] if t["status"] != "skip"}
        self.rep["full_tests"] = bool(self.plan) and not self.rep.get("reference") and \
            all(k in done for k, _t, _f in self.plan)

    def verdict_rows(self):
        """Итог таблицей: (отметка, что проверяли, результат). Сначала сверка по компонентам, потом тесты."""
        out = []
        for t in self.rep["tests"] + self.rep["manual"]:
            det = [d for d in t.get("details") or [] if d and d != t["summary"]]
            if t.get("list") and det:  # накопители: только список по дискам
                out.append((t["status"], t["title"], "\n".join(det), True))
                continue
            out.append((t["status"], t["title"], t["summary"] + ("\n" + "\n".join(det) if det else "")))
        if not any(t["key"] != "disk" for t in self.rep["tests"]) and not self.rep["manual"]:
            out.append(("skip", "Тесты", "не проводились"))
        if self.rep.get("operator_note"):
            out.append(("note", "Комментарий", self.rep["operator_note"]))
        return out

    def finish(self):
        if self._bg_disk_pending(self.finish):
            return
        self._put_disk()
        self.rep["finished"] = storage.now()
        self.verdict()
        self.rep.setdefault("data", {})["usb_events"] = storage.usb_events()  # сбои USB за сеанс — в отчёт
        self.save()
        self._save_log()
        code = self.rep["verdict_code"]
        col = {"ok": C["ok"], "warn": C["warn"], "fail": C["fail"]}[code]
        fr = self.clear(col)
        top = tk.Frame(fr, bg=col)
        top.pack(fill="x")
        self.label(top, self.rep.get("pc_id") or f"№{self.rep['number']:02d}", "big", "#fff").pack(side="left")
        self.label(top, self.rep["verdict"], "big", "#fff").pack(side="left", padx=40)
        self.back_btn(top, lambda: self._keep_serial(self.finish_back)).pack(side="right", anchor="n")
        ok_saved = bool(self.flash) and not (self.batch_warning or "").startswith(("Не удалось", "Флешка недоступна"))
        saved = (f"Отчёт сохранён на флешку: ПРИЁМКА/отчёты/{storage.report_base(self.rep)}.html"
                 if ok_saved else
                 "ОТЧЁТ НЕ СОХРАНЁН: " + (self.batch_warning or "флешка недоступна") +
                 " — выньте и снова вставьте флешку (лучше в другой порт), подождите 5 секунд и нажмите S.")
        # подпись, кнопки и серийный № — первыми и внизу, таблица над ними прокручивается
        self.label(fr, saved + "   Впишите серийный № и Enter — покажу ID для маркера, потом ПК выключится.",
                   "tiny", "#fff", bgc=col, wrap=int(self.W * 0.9)).pack(side="bottom", anchor="w", pady=(8, 0))
        btns = [("Комментарий  [F3]", ["f3", "c"], "#444", lambda: self._keep_serial(self.comment)),
                ("Перезагрузка  [F5]", ["f5", "r"], "#444", lambda: self._keep_serial(self.reboot))]
        if not ok_saved:
            btns.insert(0, ("Сохранить ещё раз  [F4]", ["f4", "s"], "#b00", lambda: self._keep_serial(self.save_again)))
        if self.rep.get("visual_from"):
            btns.append(("Осмотреть  [F6]", ["f6", "o"], "#444", lambda: self._keep_serial(self.reinspect)))
        self.buttons(fr, btns)
        self.serial_box(fr)
        card = tk.Frame(fr, bg=C["bg"], padx=int(16 * self.s), pady=int(10 * self.s))
        card.pack(fill="both", expand=True, pady=(int(12 * self.s), 0))
        tbl = self.scroll_area(card)
        self.verdict_table(tbl)

    def finish_back(self):
        """С итога назад: свой осмотр корпуса — к нему; иначе последняя ручная проверка; иначе сверка."""
        self.rep["finished"] = ""
        vis = self._vis()
        if vis and self.rep.get("visual_done") and not self.rep.get("visual_from"):
            return self.visual_check(vis)
        self.step_back()

    # ------------------------------------------------------------ серийный номер ПК (вводит оператор)
    def _ser_state(self):
        if getattr(self, "_ser", {}).get("uid") != self.rep.get("uid"):
            self._ser = {"uid": self.rep.get("uid"), "kind": self.rep.get("serial_kind") or "pc",
                         "text": self.rep.get("serial_entered", ""), "prefill": ""}
        return self._ser

    def serial_box(self, parent):
        """Обязательное поле: серийный № ПК с коробки/паспорта. Нет его — [F2] S/N материнской платы."""
        st = self._ser_state()
        white = "#fff"
        box = tk.Frame(parent, bg=white, padx=int(18 * self.s), pady=int(12 * self.s),
                       highlightthickness=max(2, int(4 * self.s)), highlightbackground="#222")
        box.pack(side="bottom", fill="x", pady=(int(12 * self.s), 0))
        title = self.label(box, "", "text", C["fg"], white)
        title.pack(anchor="w")
        row = tk.Frame(box, bg=white)
        row.pack(fill="x", pady=(int(8 * self.s), 0))
        var = tk.StringVar(master=row, value=st["text"])
        ent = tk.Entry(row, textvariable=var, font=self.F["title"], bd=2, relief="solid", width=18)
        ent.pack(side="left", fill="y")
        go = self.label(row, "Сохранить и выключить  [Enter]", "btn", white, "#222", padx=int(26 * self.s),
                        pady=int(10 * self.s), cursor="hand2")
        go.pack(side="left", padx=(int(20 * self.s), 0))
        go.bind("<Button-1>", lambda _e: self.serial_poweroff())
        self.keys["return"] = self.serial_poweroff
        row2 = tk.Frame(box, bg=white)
        row2.pack(fill="x", pady=(int(10 * self.s), 0))
        sw = self.label(row2, "", "small", white, "#666", padx=int(16 * self.s), pady=int(6 * self.s), cursor="hand2")
        sw.pack(side="left")
        err = self.label(row2, "", "small", C["fail"], white, wrap=int(self.W * 0.55))
        err.pack(side="left", padx=(int(16 * self.s), 0))
        self._ser_entry, self._ser_err = ent, err

        def paint():
            board = st["kind"] == "board"
            title.configure(text="Серийный № МАТЕРИНСКОЙ ПЛАТЫ (наклейка на плате, проверьте)" if board else
                            "Серийный № ПК — с коробки или паспорта (обязательно)")
            sw.configure(text="Есть серийник ПК  [F2]" if board else "Нет серийника — S/N платы  [F2]")

        def sync(*_a):
            st["text"] = var.get()
            err.configure(text="")
        var.trace_add("write", sync)

        def toggle():
            if st["kind"] == "pc":
                st["kind"] = "board"
                if not var.get().strip():
                    st["prefill"] = hw.board_serial()
                    var.set(st["prefill"])
                    if not st["prefill"]:
                        err.configure(text="Плата свой номер не сообщает — впишите с наклейки на плате.")
            else:
                st["kind"] = "pc"
                if st["prefill"] and var.get().strip() == st["prefill"]:
                    var.set("")
            paint()
            ent.focus_set()
            ent.icursor("end")
        sw.bind("<Button-1>", lambda _e: toggle())
        self.keys["f2"] = toggle
        paint()
        self.root.after(50, lambda: (ent.focus_force(), ent.icursor("end")))

    def _apply_serial(self, required):
        """Записать введённый серийник в отчёт. required — без него дальше нельзя (выключение)."""
        st = self._ser_state()
        raw = " ".join(st["text"].split())
        clean = re.sub(r"[^\w-]", "", raw.replace(" ", "-"))[:40]
        if len(clean) < 3:
            if required:
                self._ser_err.configure(text="Введите серийный номер — без него ПК не выключится. "
                                             "Нет на коробке и в паспорте — кнопка «S/N платы» [F2].")
                self._ser_entry.focus_set()
            return False
        self.rep.setdefault("serial_auto", self.rep.get("serial"))
        self.rep.update(serial=clean, serial_entered=raw, serial_kind=st["kind"])
        return True

    def _keep_serial(self, fn):
        if self._apply_serial(False):
            self.save()
        fn()

    def serial_poweroff(self):
        if not self._apply_serial(True):
            return
        self.save()
        if not self.flash or (self.batch_warning or "").startswith(("Не удалось", "Флешка недоступна")):
            self.finish()  # не записалось — показать итог с кнопкой «Сохранить ещё раз», не выключать
            return
        self._save_log()
        self.mark_screen()

    def mark_screen(self):
        """Последний экран: ID крупно — оператор пишет его маркером на корпусе, Enter — выключить."""
        pid = self.rep.get("pc_id")
        if not pid:
            return self.poweroff()
        fr = self.clear("#111")
        self.label(fr, "Подпишите маркером на корпусе ПК:", "title", "#fff", "#111").pack(anchor="center", pady=(int(30 * self.s), 0))
        self.label(fr, pid, "huge", "#ffd400", "#111").pack(anchor="center")
        if self.rep.get("batch_name"):  # позиция (партия) — тоже на корпус/коробку
            self.label(fr, self.rep["batch_name"], "big", "#fff", "#111",
                       wrap=int(self.W * 0.9)).pack(anchor="center", pady=(0, int(16 * self.s)))
        self.label(fr, f"№{self.rep['number']:02d} · серийный № {self.rep.get('serial_entered', '')}"
                       f"{' (плата)' if self.rep.get('serial_kind') == 'board' else ''} · отчёт сохранён",
                   "text", "#bbb", "#111").pack(anchor="center")
        self.buttons(fr, [("Подписал — выключить  [Enter]", ["return", "p"], "#1a7f37", self.poweroff),
                          ("Назад  [Esc]", ["escape"], "#444", self.finish)])

    def verdict_table(self, tbl):
        """Итог: таблица сверки (компонент · параметр · заявлено · по факту · ✔/✘), под ней — проверки."""
        font, j = "small", 0
        head_bg, red_bg = "#e8e8ed", "#fdecea"
        cell = dict(sticky="nsew", padx=1, pady=1, ipadx=int(8 * self.s), ipady=int(3 * self.s))
        w_par, w_exp, w_act = int(self.W * 0.30), int(self.W * 0.17), int(self.W * 0.27)

        def title(text):
            nonlocal j
            self.label(tbl, text, "text", C["fg"]).grid(row=j, column=0, columnspan=5, sticky="w",
                                                        pady=(int(14 * self.s) if j else 0, int(4 * self.s)))
            j += 1

        def header(cols):
            nonlocal j
            for c, (text, span) in enumerate(cols):
                col = sum(sp for _t, sp in cols[:c])
                self.label(tbl, text, "tiny", C["mut"], head_bg).grid(row=j, column=col, columnspan=span, **cell)
            j += 1

        rows = [r for r in self.rep["compare"] if r["status"] in ("ok", "fail", "extra", "warn", "info")]
        if rows:
            bad = sum(r["status"] in ("fail", "warn") for r in rows)
            ext = sum(r["status"] == "extra" for r in rows)
            n_chk = sum(r["status"] != "info" for r in rows)
            title(("Сверка с контрактом" if self.batch.get("source_kind") == "contract" else
                   "Сверка с ТЗ" if self.rep.get("reqs") else "Сверка характеристик") +
                  (f" — не совпало {bad} из {n_chk}" if bad else " — всё соответствует") +
                  (f" · больше заявленного {ext} — нужно допсоглашение" if ext else ""))
            header([("", 1), ("Компонент", 1), ("Параметр", 1), ("Заявлено", 1), ("По факту", 1)])
            prev = None
            for r in rows:
                st = r["status"]
                bg = BG.get(st, C["bg"])
                fg = C["fail"] if st in ("fail", "warn") else C["extra"] if st == "extra" else C["fg"]
                self.label(tbl, ICON[st], font, C[st], bg).grid(row=j, column=0, **cell)  # справка (info) — без значка
                self.label(tbl, r["section"] if r["section"] != prev else "", font, C["fg"], bg).grid(
                    row=j, column=1, **cell)
                self.label(tbl, r["param"], font, C["mut"], bg, wrap=w_par).grid(row=j, column=2, **cell)
                self.label(tbl, r["expected"], font, C["fg"], bg, wrap=w_exp).grid(row=j, column=3, **cell)
                act = r["actual"] + (f"\n{r['note']}" if r.get("note") else "")
                self.label(tbl, act, font, fg, bg, wrap=w_act).grid(row=j, column=4, **cell)
                prev = r["section"]
                j += 1
        tests = self.verdict_rows()
        if tests:
            title("Проверки")
            header([("", 1), ("Проверка", 1), ("Результат", 3)])
            for st, what, txt, *lst in tests:
                s = "ok" if st == "ok" else ("fail" if st in ("fail", "warn") else "skip" if st == "skip" else "")
                fg = C["ok"] if s == "ok" else (C["fail"] if s == "fail" else C["info"] if st == "note" else C["mut"])
                bg = red_bg if s == "fail" else C["bg"]
                self.label(tbl, ICON.get(s, ""), font, fg, bg).grid(row=j, column=0, **cell)
                self.label(tbl, what, font, C["fg"], bg, wrap=int(self.W * 0.14)).grid(row=j, column=1, **cell)
                self.label(tbl, txt, font, fg if (s == "fail" and not lst) or st == "note" else C["fg"], bg,
                           wrap=w_par + w_exp + w_act).grid(row=j, column=2, columnspan=3, **cell)
                j += 1
        tbl.columnconfigure(1, minsize=int(150 * self.s))
        tbl.columnconfigure(2, minsize=int(150 * self.s))
        tbl.columnconfigure(4, weight=1)

    def save_again(self):
        """Флешку переподключили — найти её заново и записать отчёт, показать итог снова."""
        self.batch_warning = None
        self.flash = storage.flash_root()
        self.finish()

    def _save_log(self):
        """Журнал программы (/run/priemka.log, живёт только в памяти) — на флешку рядом с отчётами."""
        if DEMO or not self.flash:
            return
        try:
            d = os.path.join(self.flash, "журналы")
            os.makedirs(d, exist_ok=True)
            with open("/run/priemka.log", encoding="utf-8", errors="replace") as f:
                log = f.read()[-200000:]
            with open(os.path.join(d, storage.report_base(self.rep) + ".log"), "w", encoding="utf-8") as f:
                f.write(log)
        except Exception:
            traceback.print_exc()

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
        try:
            os.remove(RUN_MARK)  # выключаем сами — это не вылет
        except Exception:
            pass
        fr = self.clear()
        self.label(fr, "Сохраняю и выключаю…", "big").pack(anchor="center", pady=200)
        self.root.update()
        run("sync", timeout=60)
        if DEMO:
            self.root.after(800, self.root.destroy)
            return
        subprocess.Popen(["systemctl", what, "--no-wall"])


def main():
    App.CRASHED = not DEMO and os.path.exists(RUN_MARK)
    if not DEMO:
        try:
            open(RUN_MARK, "w").close()
        except Exception:
            pass
    app = App()
    app.root.after(200, app.start)
    app.root.mainloop()


if __name__ == "__main__":
    main()
