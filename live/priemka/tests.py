"""Автоматические тесты. Каждый: fn(cfg, progress, stop) -> результат.

progress(доля 0..1, строка-состояние); stop — threading.Event, выставляется кнопкой «Пропустить».
Результат: {"key", "title", "status": ok/fail/warn/skip, "summary", "details": [...строки...], "data": {...}}
"""
import glob
import os
import re
import signal
import subprocess
import time

import hw
from util import DEMO, num, read, run

OK, FAIL, WARN, SKIP = "ok", "fail", "warn", "skip"


def _res(key, title, status, summary, details=None, data=None):
    return {"key": key, "title": title, "status": status, "summary": summary,
            "details": details or [], "data": data or {}}


def _worst(*st):
    for s in (FAIL, WARN, SKIP, OK):
        if s in st:
            return s
    return OK


def _spawn(cmd, **kw):
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            start_new_session=True, **kw)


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
    summ = f"{sec} с полной нагрузки, " + ("ошибок нет" if st != FAIL else "ЕСТЬ ОШИБКИ")
    if tmax:
        summ += f" · макс. {tmax:.0f} °C"
    if fav:
        summ += f" · {fav / 1000:.1f} ГГц"
    return _res("cpu", "Процессор", st, summ, notes, {"temp_max": tmax, "mhz_avg": fav, "throttled": throttled})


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
def test_disks(cfg, progress, stop, inv):
    sec = int(cfg.get("disk_s", 15))
    if DEMO:
        return _demo("disk", "Накопители", sec, progress, stop,
                     _res("disk", "Накопители", OK, "nvme0n1: SMART норма · 0 ч наработки · чтение 3410 МБ/с"))
    disks = inv["disks"]
    if not disks:
        return _res("disk", "Накопители", FAIL, "дисков не найдено")
    lines, st, data = [], OK, {}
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
            if (s.get("written_gb") or 0) > 200:
                notes.append(f"записано {s['written_gb']} ГБ — диск, похоже, не новый")
                st = _worst(st, WARN)
        # скорость последовательного чтения (только чтение, данные не трогаем)
        p = _spawn(["fio", "--name=read", f"--filename=/dev/{d['dev']}", "--readonly", "--rw=read",
                    "--bs=1M", "--iodepth=32", "--ioengine=libaio", "--direct=1", f"--runtime={sec}",
                    "--time_based", "--output-format=json"])
        skipped, out = _timed(p, sec, lambda f, t: progress((i + f) / len(disks), f"{d['dev']}: {t}"), stop,
                              f"Чтение {d['dev']}")
        if skipped:
            return _res("disk", "Накопители", SKIP, "пропущено оператором")
        mbps = None
        m = re.search(r'"bw_bytes"\s*:\s*(\d+)', out)
        if m:
            mbps = round(int(m.group(1)) / 1e6)
        low = {"NVMe": 1000, "SSD": 300, "HDD": 60}.get(d["kind"], 0)
        if mbps is not None and mbps < low:
            notes.append(f"низкая скорость чтения {mbps} МБ/с (ожидается от {low})")
            st = _worst(st, WARN)
        if mbps is None:
            notes.append("не удалось прочитать диск")
            st = FAIL
        data[d["dev"]] = {"read_mbps": mbps, "hours": s.get("hours")}
        line = f"{d['dev']} ({d['kind']} {d['size_gb']} ГБ): SMART " + \
               ("норма" if s.get("passed") else "—") + \
               (f" · {s['hours']} ч наработки" if s.get("hours") is not None else "") + \
               (f" · чтение {mbps} МБ/с" if mbps else "")
        lines.append(line + ("; " + "; ".join(notes) if notes else ""))
    return _res("disk", "Накопители", st, lines[0] if len(lines) == 1 else f"{len(lines)} диска проверено",
                lines if len(lines) > 1 or st != OK else [], data)


# ---------------------------------------------------------------- видеокарта
def test_gpu(cfg, progress, stop, inv):
    sec = int(cfg.get("gpu_s", 60))
    if DEMO:
        return _demo("gpu", "Видеокарта", sec, progress, stop,
                     _res("gpu", "Видеокарта", OK, "видеопамять без ошибок · 71 °C · PCIe 5.0 x8 · 145 Вт"))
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
