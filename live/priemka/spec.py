"""Сверка «заявлено» ↔ «по факту». Каждая строка: раздел, параметр, заявлено, факт, статус, пояснение.

Статусы: ok — совпало, fail — не совпало, warn — замечание, info — только для сведения.
"""
import re

OK, FAIL, WARN, INFO, SKIP = "ok", "fail", "warn", "info", "skip"


def norm(s):
    s = str(s or "").lower()
    s = re.sub(r"\((r|tm)\)|®|™", " ", s)
    s = re.sub(r"\b(intel|amd|nvidia|corporation|processor|cpu|core|with radeon graphics|"
               r"\d+(th|st|nd|rd) gen|\d+-core|geforce|radeon|graphics)\b", " ", s)
    return re.sub(r"[\s_]+", " ", s).strip()


# Ключ модели процессора: i5-14400F, Ultra 7 265K, Ryzen 5 7600X, Xeon W-2445, N100, G7400 …
CPU_KEY = [
    r"\bi[3579][- ]?\d{3,5}[a-z]{0,3}\b",
    r"\bultra [3579] \d{3}[a-z]{0,2}\b",
    r"\bryzen (?:threadripper )?(?:pro )?[3579] ?\d{3,4}[a-z0-9]{0,3}\b",
    r"\bryzen ai [0-9 a-z+]+?\b\d{3}\b",
    r"\bxeon [a-z0-9-]+(?: [a-z0-9-]+)?\b",
    r"\b(?:pentium|celeron|athlon)(?: gold| silver)? [a-z]?\d{3,5}[a-z]{0,2}\b",
    r"\b[gn]\d{3,4}[a-z]?\b",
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


def compare(spec, inv):
    rows = []
    spec = spec or {}

    # --- процессор
    c, ec = inv["cpu"], spec.get("cpu") or {}
    if ec.get("model"):
        same = cpu_key(ec["model"]) == cpu_key(c["model"])
        rows.append(_row("Процессор", "Модель", ec["model"], c["model"], OK if same else FAIL))
    else:
        rows.append(_row("Процессор", "Модель", "—", c["model"], INFO))
    rows.append(_row("Процессор", "Ядра / потоки",
                     f"{ec['cores']} / {ec.get('threads', '?')}" if ec.get("cores") else "—",
                     f"{c['cores']} / {c['threads']}",
                     (OK if ec["cores"] == c["cores"] and ec.get("threads", c["threads"]) == c["threads"] else FAIL)
                     if ec.get("cores") else INFO))

    # --- память
    r, er = inv["ram"], spec.get("ram") or {}
    if er.get("total_gb"):
        rows.append(_row("Память", "Объём", f"{er['total_gb']} ГБ", f"{_g(r['total_gb'])} ГБ",
                         OK if abs(r["total_gb"] - er["total_gb"]) < 1 else FAIL))
    else:
        rows.append(_row("Память", "Объём", "—", f"{_g(r['total_gb'])} ГБ", INFO))
    if er.get("type"):
        rows.append(_row("Память", "Тип", er["type"], r["type"] or "не определён",
                         OK if er["type"].upper() in (r["type"] or "").upper() else
                         (WARN if not r["type"] else FAIL)))
    if er.get("speed"):
        sp, cs = r["speed"], r["configured_speed"]
        if not sp:
            st, note = WARN, "частота не определена"
        elif sp < er["speed"]:
            st, note = FAIL, "планки медленнее заявленных"
        elif cs and cs < er["speed"]:
            st, note = WARN, f"планки {sp}, но работают на {cs}: включить XMP/EXPO в BIOS"
        else:
            st, note = OK, ""
        rows.append(_row("Память", "Частота", f"{er['speed']} МТ/с",
                         f"{sp} МТ/с" + (f" (работает {cs})" if cs and cs != sp else ""), st, note))
    if er.get("modules"):
        n = len(r["modules"])
        rows.append(_row("Память", "Планок", str(er["modules"]), str(n),
                         OK if n == er["modules"] else (WARN if not n else FAIL)))
    if er.get("vendor"):
        v = ", ".join(r["vendors"]) or "не определён"
        rows.append(_row("Память", "Производитель", er["vendor"], v,
                         OK if er["vendor"].lower() in v.lower() else WARN))

    # --- видеокарта
    eg = spec.get("gpu") or {}
    discrete = [g for g in inv["gpus"] if not g["integrated"]]
    if eg.get("model"):
        want = gpu_key(eg["model"])
        hit = next((g for g in inv["gpus"] if gpu_key(g["name"]) == want), None)
        got = ", ".join(g["name"] for g in (discrete or inv["gpus"])) or "не найдена"
        rows.append(_row("Видеокарта", "Модель", eg["model"], got, OK if hit else FAIL))
        if eg.get("vram_gb"):
            v = (hit or (discrete or [{}])[0]).get("vram_gb", 0)
            rows.append(_row("Видеокарта", "Видеопамять", f"{eg['vram_gb']} ГБ",
                             f"{v} ГБ" if v else "не определена",
                             OK if v == eg["vram_gb"] else (WARN if not v else FAIL)))
    else:
        rows.append(_row("Видеокарта", "Модель", "встроенная / —",
                         ", ".join(g["name"] for g in inv["gpus"]) or "не найдена",
                         INFO if inv["gpus"] else WARN))
        if discrete and eg.get("none"):
            rows[-1]["status"] = WARN
            rows[-1]["note"] = "найдена дискретная карта, не указанная в спецификации"
    nd = inv.get("nvidia_driver") or {}
    if nd.get("needed"):
        if nd.get("loaded") and not nd.get("errors"):
            rows.append(_row("Видеокарта", "Драйвер NVIDIA", "загружается", f"загружен, {nd['version']}", OK))
        else:
            rows.append(_row("Видеокарта", "Драйвер NVIDIA", "загружается",
                             "загружен с ошибками" if nd.get("loaded") else "НЕ ЗАПУСТИЛСЯ", FAIL,
                             "; ".join(nd.get("errors", [])[-3:])))

    # --- диски
    ed = spec.get("disks") or []
    have = list(inv["disks"])
    for i, want in enumerate(ed, 1):
        lbl = f"Диск {i}" if len(ed) > 1 else "Диск"
        match = _pick_disk(want, have)
        exp = f"{want.get('kind', '')} {want['size_gb']} ГБ".strip()
        if not match:
            rows.append(_row("Накопители", lbl, exp, "не найден", FAIL))
            continue
        have.remove(match)
        act = f"{match['kind']} {match['size_gb']} ГБ · {match['model']}"
        ok_size = _size_ok(want["size_gb"], match["size_gb"])
        ok_kind = not want.get("kind") or want["kind"] == match["kind"]
        ok_model = not want.get("model") or norm(want["model"]) in norm(match["model"])
        st = OK if ok_size and ok_kind else FAIL
        note = "" if ok_model else "модель отличается"
        rows.append(_row("Накопители", lbl, exp + (f" · {want['model']}" if want.get("model") else ""),
                         act, st if ok_model or st == FAIL else WARN, note))
    for extra in have:
        rows.append(_row("Накопители", "Лишний диск", "—",
                         f"{extra['kind']} {extra['size_gb']} ГБ · {extra['model']}",
                         WARN if ed else INFO, "не указан в спецификации" if ed else ""))
    if not inv["disks"] and not ed:
        rows.append(_row("Накопители", "Диск", "—", "не найден", WARN))

    # --- плата
    b, eb = inv["board"], spec.get("board") or {}
    act_b = f"{b['vendor']} {b['model']}".strip()
    if eb.get("model"):
        rows.append(_row("Плата", "Модель", eb["model"], act_b,
                         OK if norm(eb["model"]) in norm(act_b) else FAIL))
    else:
        rows.append(_row("Плата", "Модель", "—", act_b or "не определена", INFO))
    rows.append(_row("Плата", "BIOS", "—", f"{b['bios']} от {b['bios_date']}", INFO))

    # --- сеть
    wired = [n for n in inv["network"] if not n["wifi"]]
    if spec.get("network", True):
        rows.append(_row("Сеть", "Сетевая карта", "есть",
                         ", ".join(f"{n['name']} {n['mac']}" for n in wired) or "не найдена",
                         OK if wired else FAIL))
    if spec.get("wifi"):
        wifi = [n for n in inv["network"] if n["wifi"]]
        rows.append(_row("Сеть", "Wi-Fi", "есть", "есть" if wifi else "не найден", OK if wifi else FAIL))
    return rows


def _g(x):
    return int(x) if float(x).is_integer() else x


def _size_ok(want, have):
    # 512 «маркетинговых» ГБ = 512·10⁹ байт; допускаем ±8% (разные производители)
    return have and abs(have - want) / want <= 0.08


def _pick_disk(want, have):
    cand = [d for d in have if _size_ok(want["size_gb"], d["size_gb"])] or have
    cand = sorted(cand, key=lambda d: (want.get("kind") and d["kind"] != want["kind"],
                                       abs(d["size_gb"] - want["size_gb"])))
    return cand[0] if cand else None
