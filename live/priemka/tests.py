"""Автоматические тесты. Каждый: fn(cfg, progress, stop) -> результат.

progress(доля 0..1, строка-состояние); stop — threading.Event, выставляется кнопкой «Пропустить».
Результат: {"key", "title", "status": ok/fail/warn/skip, "summary", "details": [...строки...], "data": {...}}
"""
import glob
import json
import os
import re
import signal
import subprocess
import time

import hw
from util import DEMO, link_text, num, read, run

OK, FAIL, WARN, SKIP = "ok", "fail", "warn", "skip"


def _res(key, title, status, summary, details=None, data=None):
    return {"key": key, "title": title, "status": status, "summary": summary,
            "details": details or [], "data": data or {}}


def _worst(*st):
    for s in (FAIL, WARN, SKIP, OK):
        if s in st:
            return s
    return OK


def _oom_first():
    """В процессе теста: при нехватке памяти система убивает его первым, а не программу приёмки и не X."""
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("1000")
    except Exception:
        pass


def _spawn(cmd, **kw):
    # кодировка явно и без падений: странный байт в выводе теста не должен ронять весь тест
    if os.name == "posix":
        kw.setdefault("preexec_fn", _oom_first)
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            errors="replace", start_new_session=True, **kw)


def _kill(p, sig=signal.SIGTERM):
    try:
        os.killpg(p.pid, sig)
    except Exception:
        pass


def _timed(p, seconds, progress, stop, label, sample=None):
    """Ждать процесс seconds секунд (или до конца), дергая progress и sample() раз в секунду.
    Возвращает (пропущен ли, вывод)."""
    t0 = time.time()
    skipped = False
    while p.poll() is None:
        el = time.time() - t0
        if stop.is_set():
            skipped = True
            break
        if el > seconds + 30:
            break
        extra = sample() if sample else ""
        left = f"{int(el)} из {seconds} с" if el <= seconds else "завершаю…"
        progress(min(el / seconds, 1.0), f"{label} · {left}{(' · ' + extra) if extra else ''}")
        time.sleep(1)
    if p.poll() is None:
        _kill(p, signal.SIGINT)
        try:
            p.wait(8)
        except subprocess.TimeoutExpired:
            _kill(p, signal.SIGKILL)
    out = p.stdout.read() if p.stdout else ""
    return skipped, out


# ---------------------------------------------------------------- датчики
def cpu_temp():
    best = None
    for d in glob.glob("/sys/class/hwmon/hwmon*"):
        if read(d + "/name") not in ("coretemp", "k10temp", "zenpower", "cpu_thermal"):
            continue
        for f in glob.glob(d + "/temp*_input"):
            v = num(read(f))
            if v:
                best = max(best or 0, v / 1000)
    return best


def cpu_mhz():
    vals = [num(x) for x in re.findall(r"cpu MHz\s*:\s*([\d.]+)", read("/proc/cpuinfo"))]
    return round(sum(vals) / len(vals)) if vals else None


def throttle_count():
    tot = 0
    for f in glob.glob("/sys/devices/system/cpu/cpu*/thermal_throttle/*_throttle_count"):
        tot += int(num(read(f), 0) or 0)
    return tot


def edac_counts():
    ce = sum(int(num(read(f), 0) or 0) for f in glob.glob("/sys/devices/system/edac/mc/mc*/ce_count"))
    ue = sum(int(num(read(f), 0) or 0) for f in glob.glob("/sys/devices/system/edac/mc/mc*/ue_count"))
    return ce, ue


def _stress_errors(out, rc):
    """Ошибки stress-ng: «fail:»-строки, счётчик failed: N>0, код возврата 2 (стрессор не прошёл проверку)."""
    errs = [l.strip() for l in out.splitlines() if re.search(r"\bfail:|verification failed|corrupt", l, re.I)]
    for n in re.findall(r"failed:\s*(\d+)", out):
        if int(n) > 0:
            errs.append(f"stress-ng: не прошло проверок: {n}")
    if rc == 2 and not errs:
        errs.append("stress-ng завершился с кодом 2 (ошибка проверки)")
    return errs


# ---------------------------------------------------------------- процессор
def test_cpu(cfg, progress, stop):
    sec = int(cfg.get("cpu_s", 60))
    if DEMO:
        return _demo("cpu", "Процессор", sec, progress, stop,
                     _res("cpu", "Процессор", OK, "60 с полной нагрузки, ошибок нет · макс. 78 °C · 4.4 ГГц"))
    thr0 = throttle_count()
    temps, freqs = [], []

    def sample():
        t, f = cpu_temp(), cpu_mhz()
        if t:
            temps.append(t)
        if f:
            freqs.append(f)
        return (f"{t:.0f} °C" if t else "") + (f" · {f / 1000:.1f} ГГц" if f else "")

    p = _spawn(["stress-ng", "--cpu", "0", "--cpu-method", "matrixprod", "--verify",
                "--timeout", f"{sec}s", "--metrics-brief"])
    skipped, out = _timed(p, sec, progress, stop, "Нагрузка на все ядра", sample)
    if skipped:
        return _res("cpu", "Процессор", SKIP, "пропущено оператором")
    errors = _stress_errors(out, p.returncode)
    tmax = max(temps) if temps else None
    fav = round(sum(freqs[len(freqs) // 3:]) / max(1, len(freqs[len(freqs) // 3:]))) if freqs else None
    throttled = throttle_count() - thr0
    st, notes = OK, []
    if errors:
        st = FAIL
        notes.append("ошибки вычислений под нагрузкой: " + "; ".join(errors[:3]))
    if tmax and tmax >= 100:
        st = _worst(st, WARN)
        notes.append(f"перегрев {tmax:.0f} °C — проверить кулер/термопасту")
    if throttled > 0:
        st = _worst(st, WARN)
        notes.append(f"сброс частот от перегрева: {throttled} раз")
    # производительность: bogo ops/s stress-ng — сравнивать между ПК одной партии (одинаковое железо → близкие числа)
    m = re.search(r"\bcpu\s+\d+\s+[\d.]+\s+[\d.]+\s+[\d.]+\s+([\d.]+)", out)
    perf = round(float(m.group(1))) if m else None
    summ = f"{sec} с полной нагрузки на {os.cpu_count()} потоков, " + ("ошибок нет" if st != FAIL else "ЕСТЬ ОШИБКИ")
    if tmax:
        summ += f" · макс. {tmax:.0f} °C"
    if fav:
        summ += f" · {fav / 1000:.1f} ГГц"
    if perf:
        summ += f" · {perf} оп/с"
    return _res("cpu", "Процессор", st, summ, notes,
                {"temp_max": tmax, "mhz_avg": fav, "throttled": throttled, "bogo_ops_s": perf})


# ---------------------------------------------------------------- память
def test_ram(cfg, progress, stop):
    sec = int(cfg.get("ram_s", 120))
    if DEMO:
        return _demo("ram", "Оперативная память", sec, progress, stop,
                     _res("ram", "Оперативная память", OK, "проверено 13.1 ГБ из 16, ошибок нет"))
    avail_kb = num(re.search(r"MemAvailable:\s*(\d+)", read("/proc/meminfo")).group(1), 0)
    test_mb = int(avail_kb / 1024 * 0.85) - 300
    threads = os.cpu_count() or 4
    workers = max(1, min(threads, 8))
    per = max(64, test_mb // workers)
    ce0, ue0 = edac_counts()
    p = _spawn(["stress-ng", "--vm", str(workers), "--vm-bytes", f"{per}M", "--vm-method", "all",
                "--vm-keep", "--verify", "--timeout", f"{sec}s", "--metrics-brief"])
    total = hw.ram()["total_gb"]
    skipped, out = _timed(p, sec, progress, stop, f"Проверка {test_mb / 1024:.1f} ГБ из {total:g} "
                                                  "(остальное занято самой системой и видеоядром)")
    if skipped:
        return _res("ram", "Оперативная память", SKIP, "пропущено оператором")
    ce, ue = edac_counts()
    bad = _stress_errors(out, p.returncode)
    st, notes = OK, []
    if bad:
        st = FAIL
        notes.append("найдены ошибки памяти: " + "; ".join(bad[:3]))
    if ue > ue0 or ce > ce0:
        st = FAIL
        notes.append(f"ECC-ошибки: исправленных {ce - ce0}, неисправимых {ue - ue0}")
    summ = f"проверено {test_mb / 1024:.1f} ГБ из {total:g}, " + ("ошибок нет" if st == OK else "ЕСТЬ ОШИБКИ")
    return _res("ram", "Оперативная память", st, summ, notes, {"tested_mb": test_mb, "workers": workers})


# ---------------------------------------------------------------- диски
WRITE_OFF = 1 << 30  # запись — только с 1 ГиБ от начала и не ближе 1 ГиБ к концу: таблицу GPT не задеваем
WRITE_MAX = 8 << 30  # и не больше 8 ГиБ
# Скорость чтения — как её меряют производитель и CrystalDiskMark (Strelec): последовательно блоками 1 МиБ по участку
# 1 ГиБ, очередь 8 (SEQ1M Q8T1) и очередь 32 × 4 потока — берём лучшее. Раньше читали весь диск подряд одним
# потоком: SSD без своего кэша (DRAM-less, HMB) так выдаёт вдвое меньше паспорта (позиция 5: 3339 вместо ~7000).
SEQ_SPAN = 1 << 30


def _write_span(size_b):
    return min(WRITE_MAX, max(1 << 28, size_b - 2 * WRITE_OFF))


def _fio(dev, rw, bs, sec, size_b=0, depth=32, jobs=1, span=None):
    cmd = ["fio", f"--name={rw}", f"--filename=/dev/{dev}", f"--rw={rw}", f"--bs={bs}", f"--iodepth={depth}",
           "--ioengine=libaio", "--direct=1", f"--runtime={sec}", "--time_based", "--output-format=json"]
    if jobs > 1:
        cmd += [f"--numjobs={jobs}", "--group_reporting"]
    if "write" in rw:
        cmd += [f"--offset={WRITE_OFF}", f"--size={_write_span(size_b)}"]
    else:
        cmd += ["--readonly"]
        if span and size_b > WRITE_OFF + span:
            cmd += [f"--offset={WRITE_OFF}", f"--size={span}"]
    return _spawn(cmd)


def _fio_res(out, op="read"):
    """(МБ/с, IOPS) из json fio."""
    try:
        r = json.loads(out[out.index("{"):])["jobs"][0][op]
        return round(r["bw_bytes"] / 1e6), round(r["iops"])
    except Exception:
        m = re.search(r'"bw_bytes"\s*:\s*(\d+)', out)
        return (round(int(m.group(1)) / 1e6) if m and op == "read" else None), None


def _iops(v):
    return "—" if not v else (f"{v / 1000:.0f} тыс." if v >= 1000 else str(v))


def _min_read(d):
    """Ожидаемый минимум последовательного чтения, МБ/с — по фактическому интерфейсу."""
    if d["kind"] == "HDD":
        return 60
    gen = (d.get("pcie") or {}).get("gen")
    if d["kind"] == "NVMe":
        return {5: 4000, 4: 2000, 3: 1200}.get(gen, 800)
    return 200 if (d.get("sata") or {}).get("current_u") and d["sata"]["current_u"] < 60 else 300


def _link_notes(d):
    """(статус, замечания) по линку PCIe/SATA."""
    l, s = d.get("pcie") or {}, d.get("sata") or {}
    if l.get("gen") and l.get("gen_max"):
        can_gen = min(l["gen_max"], l.get("slot_gen") or l["gen_max"])
        can_w = min(l.get("width_max") or 99, l.get("slot_width") or 99)
        if l["gen"] < can_gen or (l.get("width") and can_w < 99 and l["width"] < can_w):
            return WARN, [f"линк PCIe {l['gen']}.0 x{l.get('width')} ниже возможного {can_gen}.0 x{can_w} — "
                          "проверьте слот M.2 / настройки BIOS"]
        if l.get("slot_gen") and l["slot_gen"] < l["gen_max"]:
            return OK, [f"диск PCIe {l['gen_max']}.0, но слот только PCIe {l['slot_gen']}.0 — скорость ограничена слотом"]
    if s.get("current_u") and s.get("max_u") and s["current_u"] < s["max_u"]:
        return WARN, [f"SATA работает на {s['current']} вместо {s['max']} — проверьте порт и кабель"]
    return OK, []


def test_disks(cfg, progress, stop, inv):
    sec = int(cfg.get("disk_s", 15))
    if DEMO:
        r = _res("disk", "Накопители", OK, "1 диск — норма", [
            "nvme0n1 — Samsung SSD 990 EVO 512GB, NVMe 512 ГБ, PCIe 4.0 x4",
            "    • SMART: норма, наработка 0 ч",
            "    • Чтение: 3410 МБ/с, случайное 4K: 412 тыс. IOPS",
            "    • Запись: 2980 МБ/с, случайная 4K: 365 тыс. IOPS"],
            {"nvme0n1": {"model": "Samsung SSD 990 EVO 512GB", "link": "PCIe 4.0 x4", "read_mbps": 4010,
                         "rand4k_read_iops": 412000, "write_tested": True, "write_mbps": 2980, "rand4k_write_iops": 365000}})
        r["list"] = True
        return _demo("disk", "Накопители", sec, progress, stop, r)
    disks = inv["disks"]
    if not disks:
        return _res("disk", "Накопители", FAIL, "дисков не найдено")
    rsec = max(5, sec // 2)  # случайный доступ 4K
    lines, st, data, all_notes = [], OK, {}, []
    n = len(disks)
    for i, d in enumerate(disks):
        if stop.is_set():
            return _res("disk", "Накопители", SKIP, "пропущено оператором")
        s = d["smart"]
        notes = []
        if not s.get("available"):
            notes.append("SMART недоступен")
            st = _worst(st, WARN)
        else:
            if s.get("passed") is False:
                notes.append("SMART: ДИСК НЕИСПРАВЕН")
                st = FAIL
            if s.get("critical_warning"):
                notes.append(f"NVMe critical warning = {s['critical_warning']}")
                st = FAIL
            for k, t in (("media_errors", "ошибок носителя"), ("reallocated", "переназначенных секторов"),
                         ("pending", "нестабильных секторов"), ("uncorrectable", "неисправимых ошибок")):
                if s.get(k):
                    notes.append(f"{t}: {s[k]}")
                    st = FAIL
            if (s.get("hours") or 0) > 50:
                notes.append(f"наработка {s['hours']} ч — диск, похоже, не новый")
                st = _worst(st, WARN)
            # новый SSD после заводской проверки: записан примерно один раз целиком (03.12: 400–500 ГБ на 512 ГБ при
            # наработке 0–2 ч) — это норма. «Не новый» — если записано заметно больше полутора объёмов диска
            wr = s.get("written_gb") or 0
            if wr > d["size_gb"] * 1.5 + 50:
                notes.append(f"записано {wr} ГБ (больше полутора объёмов диска) — диск, похоже, не новый")
                st = _worst(st, WARN)
        ls, ln = _link_notes(d)
        st, notes = _worst(st, ls), notes + ln

        # чистый (неинициализированный) диск: на нём можно проверить запись и разметить в GPT.
        # Без разметки и ФС (новый, после заводской проверки) — запись тоже проверяем: данных пользователя нет
        blank = hw.disk_blank(d["dev"])
        unused = blank or hw.disk_unused(d["dev"])
        gpt = None
        if cfg.get("gpt_init") and blank:
            progress(i / n, f"{d['dev']}: разметка GPT")
            ok, err = hw.init_gpt(d["dev"])
            gpt = "создана" if ok else "ошибка"
            notes.append("диск был пустой — создана таблица разделов GPT" if ok else f"не удалось разметить в GPT: {err}")
            if not ok:
                st = _worst(st, WARN)

        # скорость. Чтение — всегда (данные не трогаем). Запись — только если диск был чистым.
        size_b = int(d["size_gb"] * 1e9)
        do_write = unused and cfg.get("disk_write", True) and size_b > 4 * WRITE_OFF
        half = max(5, sec // 2)
        # чистый диск: сначала запись (как CrystalDiskMark — пишет тестовый файл), потом чтение записанного участка;
        # с непустого участка чтение честное (не нули), с пустого SSD вернул бы нули без чтения флеш-памяти
        reads = [("read", "1M", half, "Чтение (как CrystalDiskMark, очередь 8)", 8, 1),
                 ("read32", "1M", half, "Чтение (очередь 32 × 4)", 32, 4),
                 ("randread", "4k", rsec, "Случайное чтение 4K", 32, 1)]
        writes = [("write", "1M", sec, "Последовательная запись", 32, 1), ("randwrite", "4k", rsec, "Случайная запись 4K", 32, 1)]
        phases = (writes[:1] + reads + writes[1:]) if do_write else reads
        total = sum(p[2] for p in phases)
        res, done, raw = {}, 0, {}
        for rw, bs, t, label, depth, jobs in phases:
            mode = "read" if rw == "read32" else rw
            skipped, out = _timed(_fio(d["dev"], mode, bs, t, size_b, depth, jobs, SEQ_SPAN if mode == "read" else None), t,
                                  lambda f, tt, b=done, w=t: progress((i + (b + f * w) / total) / n, f"{d['dev']}: {tt}"),
                                  stop, f"{label} {d['dev']}")
            done += t
            res[rw] = _fio_res(out, "write" if "write" in rw else "read")
            raw[rw] = out
            if skipped:
                break
        if do_write and d["kind"] != "HDD":  # отдать SSD записанный участок обратно (TRIM) — диск снова чистый
            run(["blkdiscard", "-f", "-o", str(WRITE_OFF), "-l", str(_write_span(size_b)), f"/dev/{d['dev']}"], 120)
        if stop.is_set():
            return _res("disk", "Накопители", SKIP, "пропущено оператором")
        seq = [x for x in (res.get("read", (None,))[0], res.get("read32", (None,))[0]) if x]
        mbps = max(seq) if seq else None
        _, iops = res.get("randread", (None, None))
        wmbps, _ = res.get("write", (None, None))
        _, wiops = res.get("randwrite", (None, None))

        low = _min_read(d)
        if mbps is not None and mbps < low:
            notes.append(f"низкая скорость чтения {mbps} МБ/с (для {link_text(d) or d['kind']} ожидается от {low})")
            st = _worst(st, WARN)
        if mbps is None:
            why = [l.strip() for l in (raw.get("read") or "").splitlines() if l.strip() and not l.strip().startswith(("{", "}", '"'))]
            notes.append("не удалось прочитать диск" + (f" (fio: {why[-1][:160]})" if why else " (fio ничего не вывел)"))
            st = FAIL
        if do_write and wmbps is None:
            notes.append("не удалось записать на диск")
            st = FAIL
        data[d["dev"]] = {"model": d["model"], "link": link_text(d), "hours": s.get("hours"), "gpt_init": gpt,
                          "read_mbps": mbps, "rand4k_read_iops": iops,
                          "write_tested": bool(do_write), "write_mbps": wmbps, "rand4k_write_iops": wiops}
        # списком: заголовок диска и пункты под ним
        lines.append(f"{d['dev']} — {d['model']}, {d['kind']} {d['size_gb']} ГБ" +
                     (f", {link_text(d)}" if link_text(d) else ""))
        smart = ("норма" if s.get("passed") else "НЕИСПРАВЕН" if s.get("passed") is False else "нет данных") + \
            (f", наработка {s['hours']} ч" if s.get("hours") is not None else "")
        lines.append(f"    • SMART: {smart}")
        lines.append(f"    • Чтение: {mbps or '—'} МБ/с (как CrystalDiskMark: участок 1 ГиБ), случайное 4K: {_iops(iops)} IOPS")
        if do_write:
            lines.append(f"    • Запись: {wmbps or '—'} МБ/с, случайная 4K: {_iops(wiops)} IOPS")
        elif not unused:
            lines.append("    • Запись: не проверялась — на диске есть разделы (установлена система или данные)")
        for nt in notes:
            lines.append(f"    • {nt[:1].upper() + nt[1:]}")
        all_notes += [f"{d['dev']}: {nt}" for nt in notes]
    word = "диск" if n == 1 else "диска" if n < 5 else "дисков"
    summ = f"{n} {word} — норма" if not all_notes else f"{n} {word} · замечания: " + "; ".join(all_notes)
    r = _res("disk", "Накопители", st, summ, lines, data)
    r["list"] = True
    return r


# ---------------------------------------------------------------- видеокарта
def test_gpu(cfg, progress, stop, inv):
    sec = int(cfg.get("gpu_s", 60))
    if DEMO:
        return _demo("gpu", "Видеокарта", sec, progress, stop,
                     _res("gpu", "Видеокарта", OK, "видеопамять без ошибок · 71 °C · PCIe 4.0 x8 · 145 Вт"))
    if not any(not g["integrated"] for g in inv["gpus"]):
        # у встроенной графики своей памяти нет (это ОЗУ — её проверяет тест памяти); memtest_vulkan на ней
        # забирает ОЗУ и вешал ПК. Изображение и 3D встроенной графики проверяются вручную
        return _res("gpu", "Видеокарта", OK, "встроенная графика: изображение и 3D — ручные проверки")
    nvd = inv.get("nvidia_driver") or {}
    if nvd.get("needed") and not nvd.get("loaded"):
        return _res("gpu", "Видеокарта", FAIL, "драйвер NVIDIA не запустился — тест невозможен",
                    nvd.get("errors", []))
    run("dmesg -C")
    samples = []
    nv = any(g["vendor_id"] == "10de" for g in inv["gpus"])

    def sample():
        if not nv:
            return ""
        q = hw.nvidia_query()
        if q:
            samples.append(q[0])
            g = q[0]
            return f"{g['temp'] or 0:.0f} °C · {g['power'] or 0:.0f} Вт · загрузка {g['util'] or 0:.0f}%"
        return ""

    exe = "/opt/memtest_vulkan/memtest_vulkan"
    if not os.path.exists(exe):
        return _res("gpu", "Видеокарта", WARN, "тест видеопамяти отсутствует в образе")
    devs = _mv_devices(exe)
    targets = _mv_targets(devs, inv["gpus"])
    st, notes, data = OK, [], {}
    if not targets and not any(not g["integrated"] for g in inv["gpus"]):
        return _res("gpu", "Видеокарта", WARN, "аппаратного Vulkan нет — тест видеопамяти не применим",
                    [f"устройства Vulkan: {', '.join(d['name'] for d in devs) or 'нет'}"])
    if not targets:
        st = FAIL
        notes.append("видеокарта не видна через Vulkan — драйвер не работает с картой"
                     + (f" (найдено: {', '.join(d['name'] for d in devs)})" if devs else ""))
    per = max(15, sec // max(1, len(targets)))
    for i, d in enumerate(targets):
        p = _spawn([exe, str(d["label"])], stdin=subprocess.DEVNULL)
        skipped, out = _timed(p, per, lambda f, t: progress((i + f) / len(targets), t), stop,
                              f"Тест видеопамяти {d['name']}", sample)
        if skipped:
            return _res("gpu", "Видеокарта", SKIP, "пропущено оператором")
        verdict = _mv_verdict(out)
        data[f"vram_test_{d['label']}"] = verdict
        if verdict == "errors":
            st = FAIL
            bad = [l.strip() for l in out.splitlines() if "Error found" in l][:2]
            notes.append(f"{d['name']}: ОШИБКИ ВИДЕОПАМЯТИ " + "; ".join(bad))
        elif verdict == "runtime":
            st = FAIL
            notes.append(f"{d['name']}: тест видеопамяти упал с ошибкой драйвера/карты")
        elif verdict != "ok":
            st = _worst(st, WARN)
            notes.append(f"{d['name']}: тест видеопамяти не дал результата")
    code, xid = run("dmesg | grep -E 'NVRM: Xid|GPU has fallen|amdgpu.*(ring|timeout|reset)|i915.*GPU HANG'")
    if xid.strip():
        st = FAIL
        notes.append("ошибки драйвера во время нагрузки: " + "; ".join(xid.strip().splitlines()[:3]))
    summ_parts = ["видеопамять без ошибок" if st == OK else ("ЕСТЬ ОШИБКИ" if st == FAIL else "см. замечания")]
    if samples:
        tmax = max((s["temp"] or 0) for s in samples)
        pmax = max((s["power"] or 0) for s in samples)
        last = max(samples, key=lambda s: s["util"] or 0)
        width, wmax = last.get("width"), last.get("width_max")
        gen, gmax = last.get("gen"), last.get("gen_max")
        data.update(temp_max=tmax, power_max=pmax, pcie_width=width, pcie_width_max=wmax, pcie_gen=gen,
                    pcie_gen_max=gmax)
        summ_parts += [f"{tmax:.0f} °C", f"PCIe {gen:.0f}.0 x{width:.0f}" if gen and width else "",
                       f"{pmax:.0f} Вт"]
        if width and wmax and width < wmax:
            st = _worst(st, WARN)
            notes.append(f"карта работает на x{width:.0f} вместо x{wmax:.0f}: проверить, до конца ли она "
                         f"вставлена в слот, и сам слот")
        if tmax >= 90:
            st = _worst(st, WARN)
            notes.append(f"высокая температура {tmax:.0f} °C — проверить вентиляторы")
        fans = [s["fan"] for s in samples if s.get("fan") is not None]
        if fans and max(fans) == 0 and tmax > 70:
            st = _worst(st, WARN)
            notes.append("вентиляторы не крутятся при нагреве")
        reasons = {s["reasons"] for s in samples if s.get("reasons")}
        hexes = [int(r, 16) for r in reasons if re.fullmatch(r"0x[0-9a-fA-F]+", r)]
        flags = 0
        for h in hexes:
            flags |= h
        if flags & 0x80:
            st = _worst(st, WARN)
            notes.append("срабатывала защита по питанию (power brake) — проверить доп. разъёмы питания карты")
        if flags & 0x48:
            st = _worst(st, WARN)
            notes.append("сброс частот из-за перегрева")
    bus = next((g.get("bus_bits") for g in inv["gpus"] if not g["integrated"] and g.get("bus_bits")), None)
    if bus:
        summ_parts.append(f"шина памяти {bus} бит")
        data["bus_bits"] = bus
    return _res("gpu", "Видеокарта", st, " · ".join(x for x in summ_parts if x), notes, data)


def _mv_devices(exe):
    """Список устройств memtest_vulkan: [{label, bus, devid, name}]. Сам тест не запускаем."""
    p = _spawn([exe], stdin=subprocess.PIPE)
    lines, t0 = [], time.time()
    os.set_blocking(p.stdout.fileno(), False)
    buf = ""
    while time.time() - t0 < 15 and p.poll() is None:
        try:
            chunk = p.stdout.read() or ""
        except Exception:
            chunk = ""
        buf += chunk
        if "Override index" in buf or "autoselected" in buf or "runtime error" in buf:
            break
        time.sleep(0.2)
    _kill(p, signal.SIGKILL)
    out = []
    for m in re.finditer(r"^\s*(\d+): Bus=0x([0-9A-Fa-f]+):([0-9A-Fa-f]+) DevId=0x([0-9A-Fa-f]+)\s+\S+\s+(.+)$",
                         buf, re.M):
        out.append({"label": int(m.group(1)), "bus": int(m.group(2), 16), "devid": m.group(4).lower(),
                    "name": m.group(5).strip()})
    return out


def _mv_targets(devs, gpus):
    """Какие устройства тестировать: дискретные карты по DevId, иначе — первое не программное."""
    real = [d for d in devs if "llvmpipe" not in d["name"].lower()]
    disc = [g for g in gpus if not g["integrated"]]
    hits = [d for d in real if any(d["devid"].zfill(4) == g["device_id"] for g in disc)]
    if hits:
        return hits
    if disc:
        return []  # дискретная карта есть, но Vulkan её не видит
    return real[:1]


def _mv_verdict(out):
    if "ERRORS FOUND" in out or "Error found" in out or "test fail - ERRORS" in out:
        return "errors"
    if "runtime error" in out:
        return "runtime"
    if "testing PASSed" in out or "test PASSed" in out or re.search(r"iteration\. Passed", out):
        return "ok"
    return "unknown"


def _demo(key, title, sec, progress, stop, result):
    sec = min(sec, 6)
    for i in range(sec * 4):
        if stop.is_set():
            return _res(key, title, SKIP, "пропущено оператором")
        progress(i / (sec * 4), f"демо · {i // 4} из {sec} с · 63 °C")
        time.sleep(0.25)
    return result
