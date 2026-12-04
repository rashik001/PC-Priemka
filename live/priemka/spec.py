"""Сверка «заявлено» ↔ «по факту». Каждая строка: раздел, параметр, заявлено, факт, статус, пояснение.

Статусы: ok — совпало, fail — не совпало, info — в партии не задано, показан только факт.
"""
import math
import re

from util import link_text

OK, FAIL, WARN, INFO, SKIP = "ok", "fail", "warn", "info", "skip"


def norm(s):
    s = str(s or "").lower()
    s = re.sub(r"\((r|tm)\)|®|™|@ ?[\d.]+ ?ghz", " ", s)
    s = re.sub(r"\b(intel|amd|nvidia|corporation|processor|cpu|core|with radeon graphics|"
               r"\d+(th|st|nd|rd) gen|\d+-core|geforce|radeon|graphics)\b", " ", s)
    return re.sub(r"[\s_]+", " ", s).strip()


# Ключ модели процессора: i5-14400F, Ultra 7 265K, Ryzen 5 7600X, Xeon W-2445, N100, G7400 …
CPU_KEY = [
    r"\bi[3579][- ]?\d{3,5}[a-z]{0,3}\b",
    r"\bultra [3579] \d{3}[a-z]{0,2}\b",
    r"\bryzen (?:threadripper )?(?:pro )?[3579] ?(?:pro )?\d{3,4}[a-z0-9]{0,3}\b",
    r"\bryzen ai [0-9 a-z+]+?\b\d{3}\b",
    r"\bxeon [a-z0-9-]+(?: [a-z0-9-]+)?\b",
    r"\b(?:pentium|celeron|athlon)(?: gold| silver)? [a-z]?\d{3,5}[a-z]{0,2}\b",
    r"\b[gn]\d{2,4}[a-z]?\b",
]


def cpu_key(s):
    n = norm(s)
    for p in CPU_KEY:
        m = re.search(p, n)
        if m:
            return m.group(0).replace("-", " ").replace("  ", " ").strip()
    return n


# Ключ модели видеокарты: RTX 5060 Ti, RTX A2000, RX 7600 XT, Arc B580, GT 1030 …
GPU_KEY = r"\b(rtx|gtx|gt|rx|arc|quadro|t)\s?([a-z]?\d{3,4}[a-z]?)(\s(ti|super|xtx|xt|gre))*\b"


def gpu_key(s):
    n = norm(s)
    m = re.search(GPU_KEY, n)
    return re.sub(r"\s+", " ", m.group(0)).strip() if m else n


def _row(section, param, expected, actual, status, note=""):
    return {"section": section, "param": param, "expected": expected, "actual": actual,
            "status": status, "note": note}


# Тип видеопамяти по модели карты (напрямую на NVIDIA/Intel не читается; AMD — из журнала драйвера)
GPU_MEM = {gpu_key(m): t for m, t in (x.split("|") for x in (
    "GT 1030|GDDR5;GTX 1650|GDDR6;RTX 3050|GDDR6;RTX 3060|GDDR6;RTX 4060|GDDR6;RTX 4060 Ti|GDDR6;"
    "RTX 4070|GDDR6X;RTX 4070 SUPER|GDDR6X;RTX 4070 Ti SUPER|GDDR6X;RTX 4080 SUPER|GDDR6X;RTX 4090|GDDR6X;"
    "RTX 5050|GDDR6;RTX 5060|GDDR7;RTX 5060 Ti|GDDR7;RTX 5070|GDDR7;RTX 5070 Ti|GDDR7;RTX 5080|GDDR7;"
    "RTX 5090|GDDR7;RTX A2000|GDDR6;RTX A4000|GDDR6;RX 6600|GDDR6;RX 7600|GDDR6;RX 7600 XT|GDDR6;"
    "RX 7700 XT|GDDR6;RX 7800 XT|GDDR6;RX 9060 XT|GDDR6;RX 9070|GDDR6;RX 9070 XT|GDDR6;Arc A380|GDDR6;"
    "Arc A750|GDDR6;Arc A770|GDDR6;Arc B570|GDDR6;Arc B580|GDDR6").split(";"))}


def _ghz(v):
    return f"{v:.1f}".replace(".", ",")


def _cmp(section, param, exp, act, ok, note=""):
    """Строка сверки: заявлено пусто → только факт, без отметки."""
    if exp in (None, "", 0):
        return _row(section, param, "—", act, INFO)
    return _row(section, param, exp, act, OK if ok else FAIL, note)


def compare(spec, inv):
    """Сверка по пунктам. Всегда: процессор (модель, частота, ядра, потоки, кеш), память (модель, тип, объём,
    частота), накопитель (интерфейс, объём), видеокарта (модель, видеопамять, тип памяти).
    Остальное — только если задано в партии. Статусы: ok / fail; info — заявлено не было, просто факт."""
    rows = []
    spec = spec or {}

    # --- процессор
    S = "Процессор"
    c, ec = inv["cpu"], spec.get("cpu") or {}
    rows.append(_cmp(S, "Модель", ec.get("model"), c["model"],
                     ec.get("model") and cpu_key(ec["model"]) == cpu_key(c["model"])))
    want = ec.get("boost_ghz") or ec.get("base_ghz")
    have = (c.get("max_mhz") or 0) / 1000
    act = f"до {_ghz(have)} ГГц" if have else "не определена"
    if want and not have:
        rows.append(_row(S, "Частота", f"до {_ghz(want)} ГГц", act, INFO))
    else:
        rows.append(_cmp(S, "Частота", want and f"до {_ghz(want)} ГГц", act, have >= want * 0.97 if want else False,
                         "" if not want or have >= want * 0.97 else "ниже заявленной"))
    rows.append(_cmp(S, "Ядра", ec.get("cores"), str(c["cores"]), ec.get("cores") == c["cores"]))
    rows.append(_cmp(S, "Потоки", ec.get("threads"), str(c["threads"]), ec.get("threads") == c["threads"]))
    l3 = c.get("l3_mb") or 0
    rows.append(_cmp(S, "Кеш L3", ec.get("l3_mb") and f"{_g(ec['l3_mb'])} МБ", f"{_g(l3)} МБ" if l3 else "не определён",
                     bool(l3) and abs(l3 - (ec.get("l3_mb") or 0)) <= 0.5))

    # --- память
    S = "Память"
    r, er = inv["ram"], spec.get("ram") or {}
    models = sorted({f"{m.get('vendor', '')} {m.get('part', '')}".strip() for m in r["modules"]} - {""})
    act = ", ".join(models) or "не определена"
    rows.append(_cmp(S, "Модель", er.get("vendor"), act, bool(er.get("vendor")) and er["vendor"].lower() in act.lower()))
    rows.append(_cmp(S, "Тип", er.get("type"), r["type"] or "не определён",
                     bool(er.get("type")) and er["type"].upper() in (r["type"] or "").upper()))
    rows.append(_cmp(S, "Объём", er.get("total_gb") and f"{_g(er['total_gb'])} ГБ", f"{_g(r['total_gb'])} ГБ",
                     abs(r["total_gb"] - (er.get("total_gb") or 0)) < 1))
    sp, cs = r["speed"], r["configured_speed"]
    act = (f"{sp} МТ/с" if sp else "не определена") + (f" (работает {cs})" if cs and sp and cs != sp else "")
    ok = bool(sp) and sp >= (er.get("speed") or 0)
    rows.append(_cmp(S, "Частота", er.get("speed") and f"{er['speed']} МТ/с", act, ok,
                     ("" if not er.get("speed") else "планки медленнее заявленных" if sp and not ok else
                      "частота не определена" if not sp else
                      "включить XMP/EXPO в BIOS" if cs and cs < er["speed"] else "")))
    if er.get("modules"):
        n = len(r["modules"])
        rows.append(_cmp(S, "Планок", str(er["modules"]), str(n), n == er["modules"]))

    # --- накопители
    S = "Накопитель"
    ed, have = spec.get("disks") or [], list(inv["disks"])
    if not ed:
        for d in have:
            pre = f"{d['dev']}: " if len(have) > 1 else ""
            rows.append(_row(S, pre + "Интерфейс", "—", f"{d['kind']}" + (f" · {link_text(d)}" if link_text(d) else ""), INFO))
            rows.append(_row(S, pre + "Объём", "—", f"{d['size_gb']} ГБ · {d['model']}", INFO))
        if not have:
            rows.append(_row(S, "Диск", "—", "не найден", FAIL))
    for i, want in enumerate(ed, 1):
        pre = f"Диск {i}: " if len(ed) > 1 else ""
        match = _pick_disk(want, have)
        if not match:
            rows.append(_row(S, pre + "Диск", f"{want.get('kind', '')} {want['size_gb']} ГБ".strip(), "не найден", FAIL))
            continue
        have.remove(match)
        rows.append(_cmp(S, pre + "Интерфейс", want.get("kind"),
                         match["kind"] + (f" · {link_text(match)}" if link_text(match) else ""),
                         want.get("kind") == match["kind"]))
        rows.append(_cmp(S, pre + "Объём", f"{want['size_gb']} ГБ", f"{match['size_gb']} ГБ · {match['model']}",
                         _size_ok(want["size_gb"], match["size_gb"])))
        if want.get("model"):
            rows.append(_cmp(S, pre + "Модель", want["model"], match["model"], norm(want["model"]) in norm(match["model"])))

    # --- видеокарта
    S = "Видеокарта"
    eg = spec.get("gpu") or {}
    discrete = [g for g in inv["gpus"] if not g["integrated"]]
    shown = discrete or inv["gpus"]
    got = ", ".join(g["name"] for g in shown) or "не найдена"
    if eg.get("model"):
        want = gpu_key(eg["model"])
        hit = next((g for g in inv["gpus"] if gpu_key(g["name"]) == want), None)
        rows.append(_row(S, "Модель", eg["model"], got, OK if hit else FAIL))
    else:
        hit = None
        exp = "встроенная" if eg.get("none") else "—"
        rows.append(_row(S, "Модель", exp, got, (FAIL if discrete else OK) if eg.get("none") else INFO,
                         "стоит дискретная карта, не указанная в спецификации" if eg.get("none") and discrete else ""))
    card = hit or (discrete[0] if discrete else None)
    if card or eg.get("vram_gb"):
        v = (card or {}).get("vram_gb", 0)
        rows.append(_cmp(S, "Видеопамять", eg.get("vram_gb") and f"{eg['vram_gb']} ГБ",
                         f"{v} ГБ" if v else "не определена", v == eg.get("vram_gb")))
        t = (card or {}).get("mem_type") or GPU_MEM.get(gpu_key((card or {}).get("name", "")), "")
        src = "" if (card or {}).get("mem_type") else " (по модели карты)"
        rows.append(_cmp(S, "Тип памяти", eg.get("mem_type"), (t + src) if t else "не определён",
                         bool(t) and t == eg.get("mem_type")))
    nd = inv.get("nvidia_driver") or {}
    if nd.get("needed") and (not nd.get("loaded") or nd.get("errors")):
        rows.append(_row(S, "Драйвер NVIDIA", "работает", "загружен с ошибками" if nd.get("loaded") else "НЕ ЗАПУСТИЛСЯ",
                         FAIL, "; ".join(nd.get("errors", [])[-3:])))

    # --- по запросу: плата, сеть, дисковод
    b, eb = inv["board"], spec.get("board") or {}
    if eb.get("model"):
        act_b = f"{b['vendor']} {b['model']}".strip()
        rows.append(_row("Плата", "Модель", eb["model"], act_b, OK if norm(eb["model"]) in norm(act_b) else FAIL))
    net = inv["network"]
    if spec.get("lan"):
        wired = [n for n in net if not n["wifi"] and not n.get("usb") and not n.get("no_driver")]
        rows.append(_row("Сеть", "Ethernet", "есть", "; ".join(net_text(n) for n in wired) or "не найден",
                         OK if wired else FAIL))
    if spec.get("wifi"):
        wifi = [n for n in net if n["wifi"]]
        ok_wifi = [n for n in wifi if not n.get("no_driver")]
        rows.append(_row("Сеть", "Wi-Fi", "есть", "; ".join(net_text(n) for n in wifi) or "не найден",
                         OK if ok_wifi else FAIL, "модуль есть, но драйвер не загрузился" if wifi and not ok_wifi else ""))
    if spec.get("optical"):
        opt = inv.get("optical") or []
        inner = [o for o in opt if not o.get("usb")]
        txt = ", ".join(f"{o['vendor']} {o['model']}".strip() + (" (USB, внешний)" if o.get("usb") else "") for o in opt)
        rows.append(_row("Дисковод", "Оптический привод", "есть", txt or "не найден", OK if inner else FAIL,
                         "" if inner or not opt else "найден только внешний USB-привод"))
    return rows


def _g(x):
    return int(x) if float(x).is_integer() else x


def _size_ok(want, have):
    # 512 «маркетинговых» ГБ = 512·10⁹ байт; ±3% покрывает 500/512 и 1000/1024, но не 480 вместо 512
    return have and abs(have - want) / want <= 0.03


def _pick_disk(want, have):
    cand = [d for d in have if _size_ok(want["size_gb"], d["size_gb"])] or have
    cand = sorted(cand, key=lambda d: (want.get("kind") and d["kind"] != want["kind"],
                                       abs(d["size_gb"] - want["size_gb"])))
    return cand[0] if cand else None


def net_text(n):
    """'Realtek RTL8125 2.5GbE · MAC a8:5e:… · линк 1000 Мбит/с'."""
    s = n.get("model") or n.get("name") or "адаптер"
    if n.get("usb"):
        s += " (USB)"
    if n.get("no_driver"):
        return s + " · без драйвера"
    s += f" · MAC {n['mac']}"
    if not n["wifi"]:
        s += f" · линк {n['speed']} Мбит/с" if n.get("link") else " · кабель не подключён"
    return s


# ============================================================== позиции из ТЗ/контракта («≥ 6» / «6», «Да», «DDR5»)
# Требование (его разбирает «Программа приёмки» из .docx):
#   {"id", "name", "raw": "≥ 6 Штука", "conds": [[">=", 6]] | [["yes", True]] | [["eq", "DDR5"]],
#    "unit", "key": "cpu_cores" | "" (пусто — проверяет оператор глазами)}
# Правило заказчика: заявлено «≥ N» (ТЗ) или «N» (контракт) — у нас должно быть РОВНО N. Больше — тоже годится,
# но нужно допсоглашение (статус EXTRA, жёлтый). Меньше — не годен. Замеры (скорость SSD) — только «не ниже».
EXTRA, PENDING = "extra", "pending"
MEASURED = {"ssd_read_mbps", "ssd_write_mbps"}
SECTION = {"cpu": "Процессор", "ram": "Память", "ssd": "Накопители", "m2": "Накопители", "hdd": "Накопители",
           "gpu": "Видеокарта", "video": "Видеокарта", "audio": "Звук", "rj45": "Сеть", "wifi": "Сеть",
           "optical": "Дисковод"}
VISUAL = "Осмотр"
KEYS = {"cpu_cores", "cpu_threads", "cpu_base_ghz", "cpu_boost_ghz", "cpu_l3_mb", "cpu_igpu", "ram_total_gb",
        "ram_module_gb", "ram_modules", "ram_type", "ram_speed", "ssd_read_mbps", "ssd_write_mbps", "ssd_iface",
        "m2_count", "m2_total_gb", "ssd_count", "ssd_total_gb", "hdd_count", "hdd_total_gb", "gpu_discrete",
        "gpu_vram_gb", "gpu_mem_type", "gpu_dp_count", "gpu_hdmi_count", "video_out", "audio", "rj45_count", "wifi",
        "optical"}
# разъёмы видеокарты читаются из драйвера; не прочитались — их проверяет оператор глазами
SOFT = {"gpu_dp_count", "gpu_hdmi_count", "video_out"}
ORDER = ["Процессор", "Память", "Накопители", "Видеокарта", "Звук", "Сеть", "Дисковод", VISUAL]


def _nvme(inv):
    return [d for d in inv.get("disks", []) if d.get("kind") == "NVMe"]


def _ssd(inv):
    return [d for d in inv.get("disks", []) if d.get("kind") in ("NVMe", "SSD")]


def _disks_text(ds):
    return ", ".join(f"{d['kind']} {d['size_gb']} ГБ" for d in ds) or "нет"


UNITS = [  # единицы ТЗ → короткие, как в колонке «По факту»
    (r"мегабайт\w* в секунду", "МБ/с"), (r"гигабайт\w* в секунду", "ГБ/с"), (r"мегатранзакц\w* в секунду", "МТ/с"),
    (r"терабайт\w*", "ТБ"), (r"гигабайт\w*", "ГБ"), (r"мегабайт\w*", "МБ"), (r"килобайт\w*", "КБ"),
    (r"гигагерц\w*", "ГГц"), (r"мегагерц\w*", "МГц"), (r"ватт\w*", "Вт"), (r"штук\w*", "шт."),
]


def short_units(s):
    """«≥ 2.5 Гигагерц» → «≥ 2,5 ГГц», «≥ 6 Штука» → «≥ 6 шт.», «≥ 3900 Мегабайт в секунду» → «≥ 3900 МБ/с»."""
    s = str(s or "")
    for pat, rep in UNITS:
        s = re.sub(r"(?i)\b" + pat, rep, s)
    s = re.sub(r"(\d)\.(\d)", r"\1,\2", s)
    return re.sub(r">=", "≥", re.sub(r"<=", "≤", s)).strip()


def _num(v, unit):
    return f"{_g(round(v, 2))}".replace(".", ",") + f" {unit}"


def _yes(v, detail=""):
    return ("Да" if v else "Нет") + (f" ({detail})" if detail else "")


def _size(gb, tb=False):
    return _num(gb / 1000, "ТБ") if tb else _num(gb, "ГБ")


def cpu_name(c):
    """«12th Gen Intel(R) Core(TM) i5-12400F» → «Intel Core i5-12400F»."""
    s = re.sub(r"\((R|TM|C)\)|®|™", "", str((c or {}).get("model") or ""))
    s = re.sub(r"\b\d+(st|nd|rd|th) Gen ", "", s)
    s = re.sub(r" @ ?[\d.]+ ?GHz| CPU\b| \d+-Core Processor| Processor\b", "", s, flags=re.I)
    return " ".join(s.split())


def gpu_text(g):
    """«NVIDIA GeForce RTX 5060 · 8 ГБ GDDR7 · шина 128 бит · PCIe 4.0 x8»."""
    t = g.get("mem_type") or GPU_MEM.get(gpu_key(g.get("name", "")), "")
    mem = " ".join(x for x in (f"{g['vram_gb']} ГБ" if g.get("vram_gb") else "", t) if x)
    l = g.get("pcie") or {}
    link = f"PCIe {l['gen']}.0 x{l.get('width')}" if l.get("gen") else ""
    return " · ".join(x for x in (g.get("name", ""), mem, f"шина {g['bus_bits']} бит" if g.get("bus_bits") else "", link) if x)


def ram_text(r):
    """«2 × 16 ГБ Kingston KF556C40-8 · DDR5 5600»: планки по моделям (мусорный производитель 0x0000 — не пишем)."""
    by = {}
    for m in r.get("modules") or []:
        v = m.get("vendor", "")
        v = "" if not v or re.fullmatch(r"(0x)?0+|unknown|undefined", v.strip().lower()) else v
        k = (m.get("size_gb") or 0, f"{v} {m.get('part', '')}".strip())
        by[k] = by.get(k, 0) + 1
    mods = ", ".join(f"{n} × {_g(sz)} ГБ" + (f" {name}" if name else "") for (sz, name), n in by.items())
    tail = " ".join(str(x) for x in (r.get("type"), r.get("speed") or "") if x)
    return " · ".join(x for x in (mods, tail) if x)


def _with(txt, detail):
    return f"{txt} ({detail})" if detail else txt


def _outputs(inv, discrete_only):
    gp = [g for g in inv.get("gpus", []) if not (discrete_only and g.get("integrated"))]
    if not gp or not any(g.get("outputs") for g in gp):
        return None
    tot = {}
    for g in gp:
        for k, v in (g.get("outputs") or {}).items():
            if k != "connected":
                tot[k] = tot.get(k, 0) + v
    return tot


def actual(key, inv, measured=None, tb=False):
    """(значение для сравнения, текст «по факту» в тех же единицах, что и «заявлено»). None — не определено.
    В тексте — и конкретная модель: «10 шт. (Intel Core i5-12600KF)», «8 ГБ (NVIDIA GeForce RTX 5060)»."""
    c, r = inv.get("cpu", {}), inv.get("ram", {})
    mods = r.get("modules") or []
    gp = inv.get("gpus", [])
    disc = [g for g in gp if not g.get("integrated")]
    m = measured or {}
    cn = cpu_name(c)
    if key == "cpu_cores":
        return c.get("cores") or None, _with(_num(c.get("cores") or 0, "шт."), cn)
    if key == "cpu_threads":
        return c.get("threads") or None, _with(_num(c.get("threads") or 0, "шт."), cn)
    if key in ("cpu_base_ghz", "cpu_boost_ghz"):
        v = (c.get("base_mhz" if key == "cpu_base_ghz" else "max_mhz") or 0) / 1000
        return (round(v, 2), _with(_num(round(v, 2), "ГГц"), cn)) if v else (None, "не определена")
    if key == "cpu_l3_mb":
        v = c.get("l3_mb") or 0
        return (v, _with(_num(v, "МБ"), cn)) if v else (None, "не определён")
    if key == "cpu_igpu":
        ig = [g for g in gp if g.get("integrated")]
        if ig:
            return True, _yes(True, ig[0]["name"])
        nogfx = re.search(r"\d(k?f)\b", c.get("model", "").lower())
        return False, _yes(False, "процессор без графики" if nogfx else "не найден — отключён в BIOS?")
    if key == "ram_total_gb":
        sizes = [x.get("size_gb") or 0 for x in mods]
        det = (f"{len(sizes)} × {_num(sizes[0], 'ГБ')}" if sizes and len(set(sizes)) == 1 else
               " + ".join(_num(x, "ГБ") for x in sizes))
        parts = sorted({f"{x.get('vendor', '')} {x.get('part', '')}".strip() for x in mods} - {""})
        det = ", ".join(x for x in [det, " ".join(x for x in (r.get("type"), str(r.get("speed") or "")) if x and x != "0")] + parts[:1] if x)
        return r.get("total_gb") or None, _with(_num(r.get("total_gb") or 0, "ГБ"), det)
    if key == "ram_module_gb":
        if not mods:
            return None, "не определён"
        sizes = [x.get("size_gb") or 0 for x in mods]
        txt = _num(min(sizes), "ГБ") if len(set(sizes)) == 1 else "наименьший " + _num(min(sizes), "ГБ")
        return min(sizes), f"{txt} ({len(sizes)} шт.)"
    if key == "ram_modules":
        return len(mods) or None, _num(len(mods), "шт.")
    if key == "ram_type":
        return r.get("type") or None, r.get("type") or "не определён"
    if key == "ram_speed":
        return r.get("speed") or None, _num(r["speed"], "МТ/с") if r.get("speed") else "не определена"
    if key in MEASURED:
        v = m.get(key)
        det = ", ".join(x for x in (m.get("disk"), m.get("src")) if x)
        return (v, _with(_num(v, "МБ/с"), det)) if v else (None, _with("не измерено", m.get("src")))
    if key == "ssd_iface":
        ds = _ssd(inv)
        nv = [d for d in ds if d["kind"] == "NVMe"]
        txt = (link_text(nv[0]) or "PCIe") if nv else (f"SATA ({ds[0]['kind']})" if ds else "нет SSD")
        return ("PCIe NVMe" if nv else "SATA" if ds else None), txt.split(" (")[0] if nv else txt
    models = lambda ds: ", ".join(f"{d['model']} {_size(d['size_gb'], d['size_gb'] >= 2000)}" for d in ds)
    if key == "m2_count":
        return len(_nvme(inv)), _with(_num(len(_nvme(inv)), "шт."), models(_nvme(inv)))
    if key == "m2_total_gb":
        return sum(d["size_gb"] for d in _nvme(inv)), _with(_size(sum(d["size_gb"] for d in _nvme(inv)), tb), models(_nvme(inv)))
    if key == "ssd_count":
        return len(_ssd(inv)), _with(_num(len(_ssd(inv)), "шт."), models(_ssd(inv)))
    if key == "ssd_total_gb":
        return sum(d["size_gb"] for d in _ssd(inv)), _with(_size(sum(d["size_gb"] for d in _ssd(inv)), tb), models(_ssd(inv)))
    if key in ("hdd_count", "hdd_total_gb"):
        h = [d for d in inv.get("disks", []) if d.get("kind") == "HDD"]
        if key == "hdd_count":
            return len(h), _with(_num(len(h), "шт."), models(h))
        return sum(d["size_gb"] for d in h), _with(_size(sum(d["size_gb"] for d in h), tb), models(h))
    card = disc[0]["name"] if disc else ""
    if key == "gpu_discrete":
        return bool(disc), _yes(bool(disc), ", ".join(g["name"] for g in disc))
    if key == "gpu_vram_gb":
        v = max([g.get("vram_gb") or 0 for g in disc] or [0])
        return (v, _with(_num(v, "ГБ"), card)) if v else (None, "не определена" if disc else "нет видеокарты")
    if key == "gpu_mem_type":
        if not disc:
            return None, "нет видеокарты"
        t = disc[0].get("mem_type") or GPU_MEM.get(gpu_key(disc[0]["name"]), "")
        return (t or None), _with(t + ("" if disc[0].get("mem_type") else " — по модели карты"), card) if t else "не определён"
    if key in ("gpu_dp_count", "gpu_hdmi_count"):
        if not disc:
            return 0, "нет видеокарты"
        o = _outputs(inv, True)
        if o is None:
            return None, "драйвер разъёмы не сообщил"
        n = o.get("DP" if key == "gpu_dp_count" else "HDMI", 0)
        allp = ", ".join(f"{v}× {k}" for k, v in sorted(o.items()))
        return n, _with(_num(n, "шт."), f"{card}: {allp}")
    if key == "video_out":
        o = _outputs(inv, False)
        if o is None:
            return None, "драйвер разъёмы не сообщил"
        txt = ", ".join(f"{k} ({v} шт.)" for k, v in sorted(o.items()))
        return txt, txt
    if key == "audio":
        a = [x for x in inv.get("audio", []) if not x.get("hdmi")]
        return bool(a), _yes(bool(a))
    if key == "rj45_count":
        w = [n for n in inv.get("network", []) if not n.get("wifi") and not n.get("usb")]
        return len(w), _num(len(w), "шт.")
    if key == "wifi":
        w = [n for n in inv.get("network", []) if n.get("wifi")]
        return bool(w), _yes(bool(w))
    if key == "optical":
        o = [x for x in inv.get("optical", []) if not x.get("usb")]
        return bool(o), _yes(bool(o))
    return None, ""


def _num_check(conds, v, measured):
    """ok / extra / fail для числа v по условиям [[op, n], …]. «= N» (контракт: конкретное значение) — как «≥ N»:
    меньше — не годен, больше — допсоглашение."""
    st = OK
    for op, n in conds:
        if op not in (">=", ">", "<=", "<", "="):
            continue
        n = float(n)
        tol = max(abs(n) * 0.03, 0.01)  # 16 ГБ ≈ 15,9; 2,5 ГГц ≈ 2,49
        if measured:  # замер: «не ниже», с запасом 10% на погрешность
            if op in (">=", ">", "=") and v < n * 0.9:
                return FAIL
            continue
        if op in (">=", "="):
            if v < n - tol:
                return FAIL
            if v > n + tol:
                st = EXTRA
        elif op == ">" and v <= n:
            return FAIL
        elif op == "<=" and v > n + tol:
            return FAIL
        elif op == "<" and v >= n:
            return FAIL
    return st


def _dist(conds, v):
    """Насколько значение далеко от заявленного (для выбора позиции): |ln(факт/заявлено)|."""
    for op, n in conds:
        if op in (">=", ">", "=", "<=", "<") and float(n) > 0 and v > 0:
            return abs(math.log(v / float(n)))
    return 0.0


def by_eye(q, inv):
    """Требование проверяет оператор глазами: программа его не умеет или (разъёмы) драйвер их не сообщил."""
    key = q.get("key") or ""
    return key not in KEYS or (key in SOFT and actual(key, inv or {})[0] is None)


def eval_req(q, inv, measured=None, visual=None):
    """Строка сверки по одному требованию ТЗ."""
    key, conds = q.get("key") or "", q.get("conds") or []
    row = {"section": VISUAL, "param": q.get("name", ""), "expected": short_units(q.get("raw", "")), "actual": "",
           "status": PENDING, "note": "", "req": q.get("id"), "key": key if key in KEYS else ""}
    if by_eye(q, inv):  # проверяет оператор глазами
        v = (visual or {}).get(q.get("id"))
        row["actual"] = {OK: "как заявлено", EXTRA: "больше заявленного", FAIL: "НЕ соответствует"}.get(
            v, "проверит оператор") + (f" ({visual['_src']})" if v and (visual or {}).get("_src") else "")
        row["status"] = v or PENDING
        if v == EXTRA:
            row["note"] = "больше заявленного — нужно допсоглашение"
        return row
    row["section"] = SECTION.get(key.split("_")[0], VISUAL)
    v, txt = actual(key, inv, measured, "ТБ" in row["expected"])
    row["actual"] = txt
    final = (measured or {}).get("final")
    if v is None:
        if key in MEASURED:
            row["status"] = WARN if final else PENDING
            row["note"] = "тест накопителей не проводился" if final else ""
        else:
            row["status"] = FAIL
        return row
    yes = [cd for cd in conds if cd[0] in ("yes", "no")]
    eq = [cd for cd in conds if cd[0] == "eq"]
    if yes:
        row["status"] = OK if bool(v) == (yes[0][0] == "yes") else FAIL
    elif eq:
        w = str(eq[0][1]).lower().replace(" ", "")
        row["status"] = OK if w and w in str(v).lower().replace(" ", "") else FAIL
    else:
        row["status"] = _num_check(conds, float(v), key in MEASURED)
        row["dist"] = round(_dist(conds, float(v)), 4)
        if key in MEASURED and row["status"] == OK:
            low = [float(n) for op, n in conds if op in (">=", ">", "=") and float(v) < float(n)]
            if low:
                row["note"] = f"на {round((1 - float(v) / low[0]) * 100)}% ниже заявленного — в пределах погрешности замера"
    if row["status"] == EXTRA:
        row["note"] = "больше заявленного — нужно допсоглашение"
    return row


def compare_reqs(reqs, inv, measured=None, visual=None):
    rows = facts(inv, measured) + [eval_req(q, inv, measured, visual) for q in reqs or []]  # «что стоит» — первой строкой раздела
    return sorted(rows, key=lambda r: ORDER.index(r["section"]) if r["section"] in ORDER else 99)


def facts(inv, measured=None):
    """Справочные строки «что стоит» (без отметки): модель процессора, видеокарты с шиной, накопители."""
    out = []
    if (inv.get("cpu") or {}).get("model"):
        out.append(_row("Процессор", "Модель", "—", cpu_name(inv["cpu"]), INFO))
    if (inv.get("ram") or {}).get("modules"):
        out.append(_row("Память", "Модель", "—", ram_text(inv["ram"]), INFO))
    for g in [g for g in inv.get("gpus", []) if not g.get("integrated")] or inv.get("gpus", [])[:1]:
        out.append(_row("Видеокарта", "Модель", "—", gpu_text(g) + (" (встроенная)" if g.get("integrated") else ""), INFO))
        lk = g.get("pcie") or {}
        can = min(lk.get("width_max") or 0, lk.get("slot_width") or 99)
        if not g.get("integrated") and lk.get("width") and can and lk["width"] < can:  # №215 03.12: x2 вместо x8
            out.append(_row("Видеокарта", "Шина PCIe", f"x{can}", f"PCIe {lk.get('gen')}.0 x{lk['width']}", WARN,
                            f"карта работает на x{lk['width']} вместо x{can} — проверьте, до конца ли она вставлена в слот"))
    for d in inv.get("disks", []):
        sp = (measured or {}).get("per_disk", {}).get(d.get("dev"))
        out.append(_row("Накопители", "Диск " + d.get("dev", ""), "—",
                        f"{d.get('model', '')} · {d.get('kind', '')} {_size(d['size_gb'], d['size_gb'] >= 2000)}"
                        + (f" · {link_text(d)}" if link_text(d) else "") + (f" · чтение {sp} МБ/с" if sp else ""), INFO))
    return out


def compare_position(pos, inv, measured=None, visual=None):
    """Позиция из ТЗ — по требованиям; партия старого вида — по спецификации."""
    if pos.get("reqs"):
        return compare_reqs(pos["reqs"], inv, measured, visual)
    return compare(pos.get("spec", {}), inv)


def score(rows):
    """(не совпало, допсоглашений, совпало, проверено) по тому, что видно без тестов и осмотра."""
    auto = [r for r in rows if r["section"] != VISUAL and r["status"] in (OK, FAIL, EXTRA)]
    return (sum(r["status"] == FAIL for r in auto), sum(r["status"] == EXTRA for r in auto),
            sum(r["status"] == OK for r in auto), len(auto))


def closeness(rows):
    """Ключ выбора позиции: меньше несовпадений, потом — ближе значения (диск 980 ГБ ближе к 1000, чем к 480),
    потом — больше совпавших."""
    bad, extra, ok, _total = score(rows)
    return bad, round(sum(r.get("dist", 0) for r in rows if r["status"] in (OK, FAIL, EXTRA)), 3), extra, -ok


def components(inv):
    """Комплектующие — для сравнения с эталонным ПК позиции. Сравниваем по сути: модель процессора и видеокарты,
    объём и тип памяти, тип и объём дисков. Модель SSD и ревизия платы у одинаковых ПК бывают разными —
    это не повод гонять все тесты (отличие SSD проверит только тест накопителей)."""
    r = inv.get("ram", {})
    return {
        "Процессор": cpu_name(inv.get("cpu", {})),
        "Память": " + ".join(sorted(f"{_g(m.get('size_gb', 0))} ГБ" for m in r.get("modules", []))
                             or [f"{_g(r.get('total_gb', 0))} ГБ"]) + (f" {r.get('type')}" if r.get("type") else ""),
        "Видеокарта": ", ".join(sorted(g["name"] for g in inv.get("gpus", []) if not g.get("integrated"))) or "встроенная",
        "Накопители": ", ".join(sorted(f"{d['kind']} {round(d['size_gb'] / 10) * 10} ГБ" for d in inv.get("disks", []))),
    }


def disk_models(inv):
    return sorted(f"{d['model']} {d['size_gb']} ГБ" for d in inv.get("disks", []))


# какой тест нужен, если узел отличается от эталона
DIFF_TEST = {"Процессор": "cpu", "Память": "ram", "Видеокарта": "gpu", "Накопители": "disk", "Модель SSD": "disk"}


def components_diff(a, b):
    """Отличия комплектующих: [(узел, у эталона, у этого ПК)]. «Модель SSD» — отдельно: из-за неё нужен
    только тест накопителей (скорость), остальное берётся у эталона."""
    ca, cb = components(a), components(b)
    out = [(k, ca[k], cb[k]) for k in ca if " ".join(ca[k].lower().split()) != " ".join(cb[k].lower().split())]
    da, db = disk_models(a), disk_models(b)
    if not any(k == "Накопители" for k, _a, _b in out) and [x.lower() for x in da] != [x.lower() for x in db]:
        out.append(("Модель SSD", ", ".join(x for x in da if x not in db), ", ".join(x for x in db if x not in da)))
    return out
