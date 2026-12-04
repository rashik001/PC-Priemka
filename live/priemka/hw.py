"""Сбор характеристик железа (Linux). В демо-режиме — фиктивный ПК."""
import copy
import functools
import glob
import json
import os
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

from util import DEMO, gb, is_junk, num, read, run, run_json


# ---------------------------------------------------------------- CPU
def cpu():
    info = {"model": "", "cores": 0, "threads": 0, "sockets": 1, "max_mhz": 0}
    lj = run_json(["lscpu", "-J"]) or {}
    rows = {r["field"].rstrip(":"): r.get("data", "") for r in _flatten_lscpu(lj.get("lscpu", []))}
    info["model"] = rows.get("Model name", "") or _cpuinfo_model()
    info["threads"] = int(num(rows.get("CPU(s)"), 0))
    tpc = int(num(rows.get("Thread(s) per core"), 1)) or 1
    cps = int(num(rows.get("Core(s) per socket"), 0))
    info["sockets"] = int(num(rows.get("Socket(s)"), 1)) or 1
    info["cores"] = cps * info["sockets"] if cps else info["threads"] // tpc
    info["max_mhz"] = int(num(rows.get("CPU max MHz"), 0) or 0)
    # гибридные Intel (P+E ядра): lscpu может врать про cores — считаем уникальные core_id
    ids = set()
    for p in glob.glob("/sys/devices/system/cpu/cpu[0-9]*/topology"):
        ids.add((read(p + "/physical_package_id"), read(p + "/core_id")))
    if ids:
        info["cores"] = len(ids)
    info["model"] = re.sub(r"\s+", " ", info["model"]).strip()
    if not info["max_mhz"]:
        khz = [num(read(f), 0) for f in glob.glob("/sys/devices/system/cpu/cpu[0-9]*/cpufreq/cpuinfo_max_freq")]
        info["max_mhz"] = int(max(khz or [0]) / 1000)
    info["l3_mb"] = _l3_mb() or _cache_mb(rows.get("L3 cache") or rows.get("L3"))
    info["base_mhz"] = _base_mhz(info["model"])
    return info


def _base_mhz(model):
    """Базовая частота (в ТЗ «частота процессора базовая»). У гибридных Intel — P-ядер, т.е. наибольшая."""
    khz = [num(read(f), 0) for f in glob.glob("/sys/devices/system/cpu/cpu[0-9]*/cpufreq/base_frequency")]
    if max(khz or [0]):
        return int(max(khz) / 1000)
    mhz = [num(read(f), 0) for f in glob.glob("/sys/devices/system/cpu/cpu[0-9]*/acpi_cppc/nominal_freq")]
    if max(mhz or [0]):
        return int(max(mhz))
    m = re.search(r"@ ?([\d.]+) ?GHz", model or "")
    if m:
        return int(float(m.group(1)) * 1000)
    m = re.search(r"Current Speed:\s*(\d+) MHz", run(["dmidecode", "-t", "4"])[1])
    return int(m.group(1)) if m else 0


def _cache_mb(s):
    m = re.match(r"\s*([\d.]+)\s*([KMG]?)", str(s or ""))
    if not m:
        return 0
    v = float(m.group(1))
    return round({"K": v / 1024, "G": v * 1024}.get(m.group(2), v), 1)


def _l3_mb():
    """Весь L3 процессора: сумма уникальных кешей index3 (у Ryzen с двумя CCD их два)."""
    seen = {}
    for d in glob.glob("/sys/devices/system/cpu/cpu[0-9]*/cache/index[0-9]*"):
        if read(d + "/level") == "3":
            seen[read(d + "/shared_cpu_list")] = _cache_mb(read(d + "/size"))
    return round(sum(seen.values()), 1)


def _flatten_lscpu(rows):
    for r in rows:
        yield r
        yield from _flatten_lscpu(r.get("children", []))


def _cpuinfo_model():
    m = re.search(r"model name\s*:\s*(.+)", read("/proc/cpuinfo"))
    return m.group(1) if m else ""


# ---------------------------------------------------------------- RAM
def ram():
    code, out = run(["dmidecode", "-t", "17"])
    modules = []
    for block in out.split("\n\n"):
        if "Memory Device" not in block:
            continue
        f = dict(re.findall(r"^[ \t]*([^:\n]+):[ \t]*(.*)$", block, re.M))  # пустое значение не захватывает следующую строку
        size = f.get("Size", "")
        if not size or "No Module" in size or "Not Installed" in size:
            continue
        mb = num(size, 0)
        if "GB" in size:
            mb *= 1024
        elif "TB" in size:
            mb *= 1024 * 1024
        modules.append({
            "slot": f.get("Locator", ""),
            "size_gb": round(mb / 1024, 1),
            "type": f.get("Type", ""),
            "speed": int(num(f.get("Speed"), 0) or 0),
            "configured_speed": int(num(f.get("Configured Memory Speed"), 0) or 0),
            "vendor": f.get("Manufacturer", "").strip(),
            "part": f.get("Part Number", "").strip(),
            "serial": f.get("Serial Number", "").strip(),
        })
    total_kb = num(re.search(r"MemTotal:\s*(\d+)", read("/proc/meminfo") or "MemTotal: 0").group(1), 0)
    total = sum(m["size_gb"] for m in modules) or round(total_kb / 1024 / 1024)
    types = sorted({m["type"] for m in modules if m["type"] and m["type"] != "Unknown"})
    return {
        "total_gb": total,
        "visible_gb": round(total_kb / 1024 / 1024, 1),
        "modules": modules,
        "type": "/".join(types),
        "speed": min([m["speed"] for m in modules if m["speed"]] or [0]),
        "configured_speed": min([m["configured_speed"] for m in modules if m["configured_speed"]] or [0]),
        "vendors": sorted({m["vendor"] for m in modules if not is_junk(m["vendor"])}),
    }


# ---------------------------------------------------------------- GPU
# Встроенная графика Ryzen (APU) сидит не на шине 00, а за внутренним мостом (04:00.0 и т.п.) —
# узнаём её по кодовому имени ядра из pci.ids / Vulkan
AMD_APU = re.compile(r"Renoir|Cezanne|Lucienne|Barcelo|Rembrandt|Phoenix|Raphael|Picasso|Raven|Mendocino|"
                     r"Granite Ridge|Strix|Krackan|Hawk Point|Dragon Range|Vega (Series|Mobile)|"
                     r"Radeon \d{3}M\b|^(AMD )?Radeon( \(TM\))? Graphics|Radeon Vega \d+ Graphics", re.I)


def gpus():
    out = []
    code, txt = run(["lspci", "-Dnnmm"])
    for line in txt.splitlines():
        parts = re.findall(r'"([^"]*)"', line)
        addr = line.split(" ", 1)[0]
        if len(parts) < 3 or not re.search(r"\[(0300|0302|0380)\]", parts[0]):
            continue
        vendor, device = parts[1], parts[2]
        vid = (re.search(r"\[([0-9a-f]{4})\]$", vendor) or [None, ""])[1]
        did = (re.search(r"\[([0-9a-f]{4})\]$", device) or [None, ""])[1]
        g = {
            "pci": addr, "vendor_id": vid, "device_id": did,
            "vendor": re.sub(r"\s*\[[0-9a-f]{4}\]$", "", vendor),
            "name": _bracket_name(re.sub(r"\s*\[[0-9a-f]{4}\]$", "", device)),
            "driver": os.path.basename(os.path.realpath(f"/sys/bus/pci/devices/{addr}/driver"))
                      if os.path.exists(f"/sys/bus/pci/devices/{addr}/driver") else "",
            "vram_gb": 0, "integrated": False,
            "pcie_width_max": read(f"/sys/bus/pci/devices/{addr}/max_link_width"),
            "pcie_speed_max": read(f"/sys/bus/pci/devices/{addr}/max_link_speed"),
            "pcie": pcie_link(f"/sys/bus/pci/devices/{addr}"),
        }
        vram = read(f"/sys/bus/pci/devices/{addr}/mem_info_vram_total")  # amdgpu
        if vram.isdigit():
            g["vram_gb"] = round(int(vram) / 2**30)
        if vid == "1002":  # amdgpu пишет в журнал «RAM width 128bits GDDR6»
            m = re.search(r"RAM width (\d+)bits (\w+)", kernel_log())
            if m and not g.get("integrated"):
                g["mem_type"] = m.group(2).upper()
                g["bus_bits"] = int(m.group(1))
        # встроенная графика: на шине 0 и Intel/AMD без своей памяти
        # базовые адаптеры (ASPEED на серверных платах, QEMU и т.п.) тоже считаем «встроенными»
        g["integrated"] = (addr.split(":")[1] == "00" and vid in ("8086", "1002")) or \
            vid not in ("10de", "1002", "8086") or (vid == "1002" and bool(AMD_APU.search(g["name"])))
        out.append(g)
    # без драйвера NVIDIA и со старой базой pci.ids имя бывает «Device 2d05» — спросим Vulkan
    if any(not re.search(r"\d{3}", g["name"]) or g["name"].startswith("Device") for g in out):
        vk = vulkan_names()
        for g in out:
            hit = vk.get((g["vendor_id"], g["device_id"]))
            if hit and (not re.search(r"\d{3}", g["name"]) or g["name"].startswith("Device")):
                g["name"] = hit
    for g in out:
        if g["name"].startswith("Device") or not g["name"]:
            g["name"] = f"неизвестная модель (PCI {g['vendor_id']}:{g['device_id']})"
        if g["vendor_id"] == "1002" and AMD_APU.search(g["name"]):  # имя могло прийти из Vulkan
            g["integrated"] = True
    nv = nvidia_query()
    for g in out:
        if g["vendor_id"] == "10de":
            q = next((x for x in nv if x["pci"].lower().endswith(g["pci"][-7:].lower())), None)
            if q:
                g["name"] = q["name"]
                g["vram_gb"] = round(q["memory_mb"] / 1024)
                g["driver_version"] = q["driver"]
                g["vbios"] = q.get("vbios", "")
                g["serial"] = q.get("serial", "")
    bw = nvml_bus_widths()
    for g in out:
        g["outputs"] = drm_outputs(g["pci"])
        if g["vendor_id"] == "10de" and bw.get(g["pci"][-7:].lower()):
            g["bus_bits"] = bw[g["pci"][-7:].lower()]
        if not g.get("bus_bits") and not g["integrated"]:
            b = GPU_BUS.get(gpu_model_key(g["name"]))
            if b:
                g["bus_bits"], g["bus_src"] = b, "по модели карты"
    return out


def drm_outputs(pci):
    """Разъёмы карты из DRM: {"DP": 3, "HDMI": 1, "DVI": 0, …, "connected": ["HDMI"]}."""
    res, conn = {}, []
    for c in glob.glob("/sys/class/drm/card*-*"):
        name = os.path.basename(c).split("-", 1)[1]
        card = os.path.basename(c).split("-", 1)[0]
        dev = os.path.realpath(f"/sys/class/drm/{card}/device")
        if not dev.endswith(pci):
            continue
        t = re.sub(r"-\d+$", "", name)
        t = {"HDMI-A": "HDMI", "HDMI-B": "HDMI", "DVI-D": "DVI", "DVI-I": "DVI", "DVI-A": "DVI", "eDP": "eDP"}.get(t, t)
        if t in ("Writeback", "Virtual", "Unknown"):
            continue
        res[t] = res.get(t, 0) + 1
        if read(c + "/status") == "connected":
            conn.append(t)
    if res:
        res["connected"] = conn
    return res


def nvml_bus_widths():
    """Разрядность шины видеопамяти карт NVIDIA через NVML: {"01:00.0": 128}."""
    out = {}
    try:
        import ctypes
        nv = ctypes.CDLL("libnvidia-ml.so.1")
        if nv.nvmlInit_v2() != 0:
            return out
        n = ctypes.c_uint(0)
        nv.nvmlDeviceGetCount_v2(ctypes.byref(n))
        for i in range(n.value):
            h = ctypes.c_void_p()
            if nv.nvmlDeviceGetHandleByIndex_v2(i, ctypes.byref(h)) != 0:
                continue

            class Pci(ctypes.Structure):
                _fields_ = [("busIdLegacy", ctypes.c_char * 16), ("domain", ctypes.c_uint), ("bus", ctypes.c_uint),
                            ("device", ctypes.c_uint), ("pciDeviceId", ctypes.c_uint), ("pciSubSystemId", ctypes.c_uint),
                            ("busId", ctypes.c_char * 32)]
            pci, w = Pci(), ctypes.c_uint(0)
            if nv.nvmlDeviceGetPciInfo_v3(h, ctypes.byref(pci)) != 0:
                continue
            if nv.nvmlDeviceGetMemoryBusWidth(h, ctypes.byref(w)) == 0 and w.value:
                out[f"{pci.bus:02x}:{pci.device:02x}.0"] = int(w.value)
        nv.nvmlShutdown()
    except Exception:
        pass
    return out


def gpu_model_key(name):
    m = re.search(r"\b(rtx|gtx|gt|rx|arc)\s?([a-z]?\d{3,4}[a-z]?)((\s(ti|super|xtx|xt|gre))*)\b", str(name).lower())
    return re.sub(r"\s+", " ", m.group(0)).strip() if m else ""


# Разрядность шины видеопамяти по модели (когда драйвер её не сообщает)
GPU_BUS = {gpu_model_key(m): int(b) for m, b in (x.split("|") for x in (
    "GT 1030|64;GTX 1650|128;RTX 3050|128;RTX 3060|192;RTX 4060|128;RTX 4060 Ti|128;RTX 4070|192;"
    "RTX 4070 SUPER|192;RTX 4070 Ti SUPER|256;RTX 4080 SUPER|256;RTX 4090|384;RTX 5050|128;RTX 5060|128;"
    "RTX 5060 Ti|128;RTX 5070|192;RTX 5070 Ti|256;RTX 5080|256;RTX 5090|512;RX 6600|128;RX 7600|128;"
    "RX 7600 XT|128;RX 7700 XT|192;RX 7800 XT|256;RX 9060 XT|128;RX 9070|256;RX 9070 XT|256;"
    "Arc A380|96;Arc A750|256;Arc A770|256;Arc B570|160;Arc B580|192").split(";"))}


def vulkan_names():
    """{(vendor_id, device_id): имя} из vulkaninfo — для карт, которых нет в pci.ids."""
    code, txt = run(["vulkaninfo", "--summary"], 30)
    res = {}
    for block in re.split(r"\n(?=GPU\d+:)", txt):
        v = re.search(r"vendorID\s*=\s*0x([0-9a-f]+)", block)
        d = re.search(r"deviceID\s*=\s*0x([0-9a-f]+)", block)
        n = re.search(r"deviceName\s*=\s*(.+)", block)
        if v and d and n and "llvmpipe" not in n.group(1):
            res[(v.group(1).zfill(4), d.group(1).zfill(4))] = re.sub(r"\s*\((RADV|ANV|NVK)[^)]*\)", "", n.group(1)).strip()
    return res


def _bracket_name(name):
    """lspci: 'GB206 [GeForce RTX 5060]' -> 'GeForce RTX 5060'."""
    m = re.search(r"\[([^\]]+)\]\s*$", name)
    return m.group(1) if m else name


NV_FIELDS = ("pci.bus_id,name,memory.total,driver_version,vbios_version,serial,temperature.gpu,"
             "fan.speed,power.draw,pcie.link.gen.current,pcie.link.gen.max,pcie.link.width.current,"
             "pcie.link.width.max,clocks.sm,clocks_event_reasons.active,utilization.gpu")


def nvidia_query():
    code, txt = run(["nvidia-smi", f"--query-gpu={NV_FIELDS}", "--format=csv,noheader,nounits"], 15)
    res = []
    if code != 0:
        return res
    for line in txt.strip().splitlines():
        c = [x.strip() for x in line.split(",")]
        if len(c) < 16:
            continue
        res.append({
            "pci": c[0], "name": c[1], "memory_mb": num(c[2], 0), "driver": c[3], "vbios": c[4],
            "serial": c[5], "temp": num(c[6]), "fan": num(c[7]), "power": num(c[8]),
            "gen": num(c[9]), "gen_max": num(c[10]), "width": num(c[11]), "width_max": num(c[12]),
            "clock": num(c[13]), "reasons": c[14], "util": num(c[15]),
        })
    return res


# Не ошибки драйвера видеокарты: контроллер USB-C на картах RTX 20xx (функция .3, модуль i2c-nvidia-gpu,
# ucsi_ccg) часто пишет i2c timeout — карта и драйвер при этом в порядке.
BENIGN_NV = re.compile(r"nvidia-gpu [0-9a-f:.]+\.[1-9]:|i2c-nvidia-gpu|ucsi_ccg|nvidia-gpu.*i2c", re.I)


def nvidia_driver_state():
    """(загружен ли, версия, строки ошибок из журнала ядра)."""
    ver = read("/proc/driver/nvidia/version")
    code, log = run("journalctl -k -b --no-pager -o cat 2>/dev/null | grep -iE 'NVRM|nvidia' | "
                    "grep -iE 'fail|error|xid|fallen|timeout|unable|not supported|mismatch' | tail -8")
    errors = [l for l in log.splitlines() if l.strip() and not BENIGN_NV.search(l)]
    m = re.search(r"Kernel Module(?: for x86_64)?\s+([\d.]+)", ver)
    return bool(ver), (m.group(1) if m else ""), errors


# ---------------------------------------------------------------- диски
@functools.lru_cache(maxsize=1)
def boot_device():
    """Блочное устройство флешки, с которой загрузились (её не тестируем)."""
    for mnt in ("/cdrom", "/run/live/medium", "/media/cdrom"):
        code, src = run(["findmnt", "-n", "-o", "SOURCE", mnt])
        if code == 0 and src.strip():
            code, pk = run(["lsblk", "-n", "-o", "PKNAME", src.strip()])
            return (pk.strip() or os.path.basename(src.strip())).splitlines()[0]
    return ""


def disks():
    boot = boot_device()
    lj = run_json(["lsblk", "-J", "-b", "-d", "-o", "NAME,SIZE,MODEL,SERIAL,ROTA,TRAN,TYPE,RM,VENDOR"]) or {}
    out = []
    for d in lj.get("blockdevices", []):
        if d.get("type") != "disk" or d["name"] == boot or d["name"].startswith(("loop", "zram", "sr", "ram")):
            continue
        if d.get("tran") == "usb":
            continue  # внешние флешки/диски не часть ПК
        name = d["name"]
        kind = "NVMe" if name.startswith("nvme") else ("HDD" if str(d.get("rota")) in ("1", "True", "true") else "SSD")
        smart = run_json(["smartctl", "-j", "-a", f"/dev/{name}"], 30) or {}
        link = pcie_link(f"/sys/block/{name}/device/device") if kind == "NVMe" else {}
        out.append({
            "dev": name, "kind": kind,
            "size_gb": gb(int(d.get("size") or 0)),
            "model": (d.get("model") or smart.get("model_name") or "").strip(),
            "serial": (d.get("serial") or smart.get("serial_number") or "").strip(),
            "firmware": smart.get("firmware_version", ""),
            "transport": d.get("tran") or "",
            "smart": _smart_summary(smart),
            "pcie": link, "sata": sata_link(smart) if not link else {},
        })
    return out


def _smart_summary(s):
    if not s:
        return {"available": False}
    r = {"available": True,
         "passed": (s.get("smart_status") or {}).get("passed"),
         "hours": (s.get("power_on_time") or {}).get("hours"),
         "temp": (s.get("temperature") or {}).get("current")}
    nv = s.get("nvme_smart_health_information_log")
    if nv:
        r["percentage_used"] = nv.get("percentage_used")
        r["media_errors"] = nv.get("media_errors")
        r["critical_warning"] = nv.get("critical_warning")
        r["written_gb"] = round((nv.get("data_units_written") or 0) * 512000 / 1e9)
    for a in (s.get("ata_smart_attributes") or {}).get("table", []):
        key = {5: "reallocated", 197: "pending", 198: "uncorrectable", 241: "lba_written"}.get(a.get("id"))
        if key:
            r[key] = (a.get("raw") or {}).get("value")
    if "lba_written" in r and r["lba_written"] is not None:
        r["written_gb"] = round(r.pop("lba_written") * 512 / 1e9)
    return r


# ---------------------------------------------------------------- плата, сеть, прочее
def board():
    d = lambda k: read(f"/sys/class/dmi/id/{k}")
    return {
        # серийный номер материнской платы не собираем (по требованию заказчика)
        "vendor": d("board_vendor"), "model": d("board_name"),
        "system_vendor": d("sys_vendor"), "system_model": d("product_name"),
        "system_serial": d("product_serial"), "uuid": d("product_uuid").lower(),
        "bios": d("bios_version"), "bios_date": d("bios_date"),
        "chassis_serial": d("chassis_serial"),
    }


def _pci_names():
    """{адрес PCI: (класс, имя)} — все устройства из lspci."""
    res = {}
    for line in run(["lspci", "-Dnnmm"])[1].splitlines():
        parts = re.findall(r'"([^"]*)"', line)
        if len(parts) >= 3:
            cls = (re.search(r"\[([0-9a-f]{4})\]$", parts[0]) or [None, ""])[1]
            vendor = re.sub(r"\s*\[[0-9a-f]{4}\]$", "", parts[1])
            dev = _bracket_name(re.sub(r"\s*\[[0-9a-f]{4}\]$", "", parts[2]))
            res[line.split(" ", 1)[0]] = (cls, f"{_short_vendor(vendor)} {dev}".strip())
    return res


def _short_vendor(v):
    return re.sub(r",? (Corporation|Corp\.|Semiconductor Co\., Ltd\.|Technology Co\., Ltd\.|Inc\.|Co\., Ltd\.)$", "",
                  v.strip())


def network():
    """Сетевые адаптеры: Ethernet и Wi-Fi отдельно. Wi-Fi без драйвера находим по шине PCI (класс 0280)."""
    out, pci, seen = [], _pci_names(), set()
    for p in sorted(glob.glob("/sys/class/net/*")):
        n = os.path.basename(p)
        if n == "lo" or not os.path.exists(p + "/device"):
            continue  # только физические
        dev = os.path.realpath(p + "/device")
        addr = os.path.basename(dev)
        usb = "/usb" in dev
        wifi = os.path.exists(p + "/wireless") or os.path.exists(p + "/phy80211")
        model = pci.get(addr, ("", ""))[1] if addr in pci else             " ".join(x for x in (read(dev + "/../manufacturer"), read(dev + "/../product")) if x)
        seen.add(addr)
        out.append({
            "name": n, "mac": read(p + "/address"), "kind": "Wi-Fi" if wifi else "Ethernet", "model": model,
            "usb": usb, "link": read(p + "/carrier") == "1",
            "speed": int(num(read(p + "/speed"), 0) or 0) if read(p + "/carrier") == "1" else 0,
            "wifi": wifi,
            "driver": os.path.basename(os.path.realpath(p + "/device/driver")),
        })
    for addr, (cls, model) in pci.items():  # адаптер есть, а интерфейса нет — не загрузился драйвер/прошивка
        if cls in ("0200", "0280") and addr not in seen:
            out.append({"name": "", "mac": "", "kind": "Wi-Fi" if cls == "0280" else "Ethernet", "model": model,
                        "usb": False, "link": False, "speed": 0, "wifi": cls == "0280", "driver": "",
                        "no_driver": True})
    return out


def audio():
    """Звуковые контроллеры по шине PCI. hdmi=True — звук видеовыхода (видеокарты), не встроенный звук платы."""
    out = []
    for addr, (cls, model) in _pci_names().items():
        if cls in ("0403", "0401"):
            vid = read(f"/sys/bus/pci/devices/{addr}/vendor").lower()
            hdmi = vid == "0x10de" or bool(re.search(r"hdmi|displayport|\bdp\b|radeon high definition|navi", model, re.I))
            out.append({"pci": addr, "model": model, "hdmi": hdmi})
    return out


def secure_boot():
    for f in glob.glob("/sys/firmware/efi/efivars/SecureBoot-*"):
        try:
            with open(f, "rb") as fh:
                return fh.read()[-1] == 1
        except Exception:
            pass
    return None


def inventory():
    if DEMO:
        import demo
        return demo.inventory()
    # всё собираем параллельно: самое долгое (nvidia-smi, smartctl, SPD) не ждёт друг друга
    timing, t0 = {}, time.time()

    empty = {"cpu": {"model": "не определён", "cores": 0, "threads": 0, "sockets": 1, "max_mhz": 0, "l3_mb": 0},
             "ram": {"total_gb": 0, "visible_gb": 0, "modules": [], "type": "", "speed": 0, "configured_speed": 0,
                     "vendors": [], "spd": []},
             "board": {k: "" for k in ("vendor", "model", "system_vendor", "system_model",
                                       "system_serial", "uuid", "bios", "bios_date", "chassis_serial")},
             "nvidia": (False, "", []), "kernel": "", "secure_boot": None}
    errors = {}

    def timed(name, fn):
        """Ошибка в одном пункте не роняет весь сбор: пункт будет пустым, остальное соберётся."""
        s = time.time()
        try:
            return fn()
        except Exception as e:
            errors[name] = f"{type(e).__name__}: {e}"
            return copy.deepcopy(empty.get(name, []))
        finally:
            timing[name] = round(time.time() - s, 2)

    jobs = {"cpu": cpu, "ram": ram_full, "gpus": gpus, "disks": disks, "optical": optical, "board": board,
            "network": network, "audio": audio, "secure_boot": secure_boot, "nvidia": nvidia_driver_state,
            "kernel": lambda: run(["uname", "-r"])[1].strip(),
            "nv_persist": lambda: run(["nvidia-smi", "-pm", "1"], 15)}  # дальше nvidia-smi отвечает мгновенно
    with ThreadPoolExecutor(len(jobs)) as ex:
        fut = {k: ex.submit(timed, k, fn) for k, fn in jobs.items()}
        res = {k: f.result() for k, f in fut.items()}
    inv = {k: res[k] for k in ("cpu", "ram", "gpus", "disks", "optical", "board", "network", "audio", "secure_boot", "kernel")}
    timing["всего"] = round(time.time() - t0, 2)
    inv["timing"] = timing
    if errors:
        inv["collect_errors"] = errors
    loaded, ver, errs = res["nvidia"]
    inv["nvidia_driver"] = {"loaded": loaded, "version": ver, "errors": errs,
                            "needed": any(g["vendor_id"] == "10de" for g in inv["gpus"])}
    return inv


def ram_full():
    r = ram()
    try:
        r["spd"] = spd(r["type"], len(r["modules"]))
        if not r["spd"]:
            r["spd_error"] = spd_problem()
        merge_spd(r)
    except Exception as e:  # SPD — сведения, приёмку из-за него не роняем
        r["spd"], r["spd_error"] = [], str(e)
    return r


@functools.lru_cache(maxsize=1)
def kernel_log():
    return run("journalctl -k -b --no-pager -o cat 2>/dev/null || dmesg", 20)[1]


def identity(inv):
    """Набор заводских идентификаторов, по которым ПК узнаётся повторно."""
    ids = set()
    b = inv.get("board", {})
    for k in ("uuid", "system_serial", "chassis_serial"):
        if not is_junk(b.get(k)):
            ids.add(f"{k}:{b[k].lower()}")
    for d in inv.get("disks", []):
        if not is_junk(d.get("serial")):
            ids.add(f"disk:{d['serial'].lower()}")
    for n in inv.get("network", []):
        if n.get("mac") and n["mac"] != "00:00:00:00:00:00":
            ids.add(f"mac:{n['mac'].lower()}")
    return sorted(ids)


def board_serial():
    """S/N материнской платы — только по кнопке оператора «нет серийника ПК» (в инвентаризацию не собираем)."""
    if DEMO:
        return "BSN-DEMO-0042"
    v = read("/sys/class/dmi/id/board_serial")
    return "" if is_junk(v) else v.strip()


def primary_mac(inv):
    """MAC встроенной сетевой карты (проводной), иначе любой — в реестр рядом с серийным номером."""
    net = [n for n in inv.get("network", []) if n.get("mac") and n["mac"] != "00:00:00:00:00:00"]
    net.sort(key=lambda n: (bool(n.get("usb")), bool(n.get("wifi"))))
    return net[0]["mac"].upper() if net else ""


def short_serial(inv):
    b = inv.get("board", {})
    for v in (b.get("system_serial"), b.get("chassis_serial")):
        if not is_junk(v):
            return re.sub(r"[^A-Za-z0-9-]", "", v)[:20]
    for n in inv.get("network", []):
        if n.get("mac"):
            return "MAC-" + n["mac"].replace(":", "")[-6:].upper()
    return "без-серийника"


# ---------------------------------------------------------------- SPD памяти
# Сам дамп SPD с планок (через SMBus): производитель модуля и чипов, дата, тайминги, XMP/EXPO.
# dmidecode показывает только то, что BIOS решил пересказать; здесь — первоисточник.
JEDEC = {  # (банк-1, код с битом чётности) -> имя
    (0, 0xCE): "Samsung", (0, 0x2C): "Micron", (0, 0xAD): "SK hynix", (0, 0x7A): "Apacer",
    (0, 0x4F): "Transcend", (0, 0x94): "Smart Modular", (1, 0x98): "Kingston", (2, 0x9E): "Corsair",
    (4, 0xCD): "G.Skill", (4, 0xCB): "ADATA", (4, 0xEF): "Team Group", (4, 0x43): "Ramaxel",
    (5, 0x9B): "Crucial", (9, 0xF7): "Netac",
}
STD_MTS = (1600, 1866, 2133, 2400, 2666, 2933, 3200, 3600, 4000, 4400, 4800, 5200, 5600, 6000, 6400,
           6800, 7200, 7600, 8000, 8400, 8800)


def jedec_name(b0, b1):
    if b1 in (0, 0xFF):
        return ""
    return JEDEC.get((b0 & 0x7F, b1)) or f"JEDEC {b0 & 0x7F:02X}{b1:02X}"


def _s8(x):
    return x - 256 if x > 127 else x


def _bcd(x):
    return (x >> 4) * 10 + (x & 0xF) if (x >> 4) < 10 and (x & 0xF) < 10 else None


def decode_spd(b):
    """Разобрать дамп SPD DDR4/DDR5 (JEDEC). Возвращает dict или None."""
    if len(b) < 384:
        return None
    if b[2] == 0x0C and len(b) >= 512:      # DDR4
        typ = "DDR4"
        tck = b[18] * 125 + _s8(b[125])
        taa = b[24] * 125 + _s8(b[123])
        mod, dram, dt, ser, part = b[320:322], b[350:352], b[323:325], b[325:329], b[329:349]
        xmp, expo = b[384:386] == b"\x0c\x4a", False
    elif b[2] == 0x12 and len(b) >= 640:    # DDR5
        typ = "DDR5"
        tck = b[20] | b[21] << 8
        taa = b[30] | b[31] << 8
        mod, dram, dt, ser, part = b[512:514], b[552:554], b[515:517], b[517:521], b[521:551]
        xmp = len(b) >= 642 and b[640:642] == b"\x0c\x4a"
        expo = b"EXPO" in b[640:]
    else:
        return None
    mts = round(2e6 / tck) if tck > 0 else 0
    mts = next((s for s in STD_MTS if abs(s - mts) <= s * 0.01), mts)
    y, w = _bcd(dt[0]), _bcd(dt[1])
    return {
        "type": typ, "speed": mts,
        "cl": int((taa * 1000 / tck + 974) // 1000) if tck > 0 and taa > 0 else None,
        "vendor": jedec_name(*mod), "dram_vendor": jedec_name(*dram),
        "part": bytes(part).decode("ascii", "replace").strip(" \x00�"),
        "serial": bytes(ser).hex().upper(),
        "date": f"{2000 + y} г., неделя {w}" if y is not None and w and w <= 53 else "",
        "xmp": xmp, "expo": expo,
        "hex": bytes(b).hex(),
    }


def _spd_files():
    files = []
    for drv in ("ee1004", "spd5118"):
        for dev in sorted(glob.glob(f"/sys/bus/i2c/drivers/{drv}/*-00[5][0-7]")):
            f = next(iter(glob.glob(dev + "/eeprom") + glob.glob(dev + "/*/nvmem") + glob.glob(dev + "/*/*/nvmem")), "")
            if f:
                files.append((os.path.basename(dev), f))
    return files


def _spd_instantiate(ram_type):
    """Если ядро само не завело устройства SPD — заводим на SMBus-контроллере (только чтение)."""
    drv = "spd5118" if "DDR5" in ram_type else ("ee1004" if "DDR4" in ram_type else "")
    if not drv:
        return
    for ad in glob.glob("/sys/bus/i2c/devices/i2c-*"):
        if not re.search(r"SMBus (I801|PIIX4)", read(ad + "/name")):
            continue
        bus = ad.rsplit("-", 1)[1]
        for addr in range(0x50, 0x58):
            dev = f"{ad}/{bus}-00{addr:02x}"
            if os.path.exists(dev):
                continue
            try:
                with open(ad + "/new_device", "w") as f:
                    f.write(f"{drv} 0x{addr:02x}")
            except OSError:
                continue
            if not os.path.exists(dev + "/driver"):  # пустой слот — убрать
                try:
                    with open(ad + "/delete_device", "w") as f:
                        f.write(f"0x{addr:02x}")
                except OSError:
                    pass


def spd(ram_type="", modules=0):
    """Прочитать SPD планок с шины SMBus — только если ядро само получило эту шину.
    Обычная загрузка безопасная: если BIOS держит SMBus за собой, ядро её не трогает и мы тоже — тогда работаем по
    dmidecode. Пункт меню «как CPU-Z» добавляет acpi_enforce_resources=lax и забирает шину принудительно."""
    run(["modprobe", "-a", "i2c-i801", "i2c-piix4", "ee1004", "spd5118"])
    files = _spd_files()
    if len(files) < max(1, modules):  # ядро завело не все планки — доводим вручную
        _spd_instantiate(ram_type)
        files = _spd_files()
    out = []
    for addr, f in files:
        try:
            with open(f, "rb") as fh:
                d = decode_spd(fh.read())
        except OSError:
            continue
        if d:
            d["addr"] = addr
            out.append(d)
    return out


def _hexid(s):
    return re.sub(r"[^0-9A-F]", "", str(s or "").upper()).lstrip("0")


def merge_spd(ram):
    """Свести dmidecode и SPD: SPD дополняет и уточняет, без SPD остаётся dmidecode."""
    mods, spds = ram.get("modules") or [], list(ram.get("spd") or [])
    pairs = {}
    for i, m in enumerate(mods):
        hit = next((s for s in spds if _hexid(s["serial"]) and _hexid(s["serial"]) == _hexid(m.get("serial"))), None)
        if hit:
            pairs[i] = hit
            spds.remove(hit)
    rest = [i for i in range(len(mods)) if i not in pairs]
    if spds and len(spds) == len(rest):  # серийники не совпали (BIOS пишет их по-своему) — по порядку слотов
        pairs.update(zip(rest, spds))
        spds = []
    for i, m in enumerate(mods):
        s = pairs.get(i)
        if not s:
            m["source"] = "BIOS (dmidecode)"
            continue
        m["source"] = "SPD + BIOS"
        if is_junk(m.get("vendor")) or re.fullmatch(r"(0x)?[0-9A-Fa-f]{2,8}|unknown.*", m.get("vendor") or "", re.I):
            m["vendor"] = s["vendor"]
        if is_junk(m.get("part")):
            m["part"] = s["part"]
        if not m.get("type"):
            m["type"] = s["type"]
        m.update(spd_addr=s["addr"], dram_vendor=s["dram_vendor"], date=s["date"], cl=s["cl"],
                 jedec_speed=s["speed"], xmp=s["xmp"], expo=s["expo"])
    ram["spd_unmatched"] = spds
    ram["vendors"] = sorted({m["vendor"] for m in mods if not is_junk(m.get("vendor"))})
    return ram


def spd_problem():
    """Почему SPD не прочитался — по журналу ядра."""
    if not glob.glob("/sys/bus/i2c/devices/i2c-*/name") or not any(
            re.search(r"SMBus", read(f)) for f in glob.glob("/sys/bus/i2c/devices/i2c-*/name")):
        code, log = run("journalctl -k -b --no-pager -o cat 2>/dev/null | grep -iE 'i801|piix4|smbus' | tail -3")
        return "контроллер SMBus не запустился" + (f": {log.strip().splitlines()[-1]}" if log.strip() else "")
    return "SMBus есть, но SPD на ней не отвечает (плата закрыла доступ или SPD за мультиплексором)"


# ---------------------------------------------------------------- дисководы
def optical():
    out = []
    boot = boot_device()
    for p in sorted(glob.glob("/sys/block/sr*")):
        n = os.path.basename(p)
        if n == boot:
            continue
        out.append({"dev": n, "vendor": read(p + "/device/vendor"), "model": read(p + "/device/model"),
                    "firmware": read(p + "/device/rev"), "usb": "/usb" in os.path.realpath(p)})
    return out


# ---------------------------------------------------------------- линк PCIe / SATA
PCIE_GEN = {2.5: 1, 5.0: 2, 8.0: 3, 16.0: 4, 32.0: 5, 64.0: 6}


def pcie_gen(speed):
    v = num(speed)
    return PCIE_GEN.get(v) if v else None


def pcie_link(dev_path):
    """Линк PCIe устройства и порта, в который оно вставлено."""
    p = os.path.realpath(dev_path)
    if not os.path.exists(p + "/current_link_speed"):
        return {}
    i = lambda s: int(s) if s.isdigit() else None
    r = {"gen": pcie_gen(read(p + "/current_link_speed")), "width": i(read(p + "/current_link_width")),
         "gen_max": pcie_gen(read(p + "/max_link_speed")), "width_max": i(read(p + "/max_link_width"))}
    up = os.path.dirname(p)
    if os.path.exists(up + "/max_link_speed"):
        r["slot_gen"] = pcie_gen(read(up + "/max_link_speed"))
        r["slot_width"] = i(read(up + "/max_link_width"))
    return r


def sata_link(smart):
    s = smart.get("interface_speed") or {}
    cur, mx = s.get("current") or {}, s.get("max") or {}
    if not cur and not mx:
        return {}
    return {"current": cur.get("string", ""), "max": mx.get("string", ""),
            "current_u": cur.get("units_per_second"), "max_u": mx.get("units_per_second")}


# ---------------------------------------------------------------- пустой диск → GPT
def _zeros(fh, off, n=1 << 20):
    fh.seek(off)
    return not fh.read(n).strip(b"\x00")


def disk_unused(dev):
    """На диске нет разделов, файловых систем и других сигнатур — пользовательских данных нет.
    Новые SSD после заводской проверки такие: внутри остаток тестовой записи (не нули), но ни разметки, ни ФС.
    На таком диске можно проверить скорость записи."""
    lj = run_json(["lsblk", "-J", "-b", "-o", "NAME,PTTYPE,FSTYPE,SIZE", f"/dev/{dev}"]) or {}
    bd = (lj.get("blockdevices") or [{}])[0]
    if bd.get("pttype") or bd.get("fstype") or bd.get("children"):
        return False
    code, out = run(["wipefs", "-n", "-J", f"/dev/{dev}"])
    return code == 0 and not json.loads(out or '{"signatures": []}').get("signatures")


def disk_blank(dev):
    """Диск полностью чистый: нет разделов и сигнатур, первый и последний МБ — нули."""
    lj = run_json(["lsblk", "-J", "-b", "-o", "NAME,PTTYPE,FSTYPE,SIZE", f"/dev/{dev}"]) or {}
    bd = (lj.get("blockdevices") or [{}])[0]
    if bd.get("pttype") or bd.get("fstype") or bd.get("children"):
        return False
    code, out = run(["wipefs", "-n", "-J", f"/dev/{dev}"])
    if code != 0 or json.loads(out or '{"signatures": []}').get("signatures"):
        return False
    try:
        with open(f"/dev/{dev}", "rb") as fh:
            size = fh.seek(0, 2)
            return size > (4 << 20) and _zeros(fh, 0) and _zeros(fh, size - (1 << 20))
    except OSError:
        return False


def gpt_image(sectors, lbs=512, disk_guid=None):
    """Пустая таблица GPT по спецификации UEFI 2.x: {номер сектора: байты}.
    Защитный MBR (LBA 0), основной заголовок (LBA 1) и массив записей (LBA 2…), копия в конце диска."""
    import struct
    import uuid
    import zlib
    ents = 128 * 128                       # 128 записей по 128 байт
    es = (ents + lbs - 1) // lbs           # секторов под массив записей
    last = sectors - 1
    first_use, last_use = 2 + es, last - es - 1
    guid = disk_guid or uuid.uuid4().bytes_le
    ecrc = zlib.crc32(bytes(ents)) & 0xFFFFFFFF

    def header(my, alt, entries_lba):
        h = struct.pack("<8sIIIIQQQQ16sQIII", b"EFI PART", 0x00010000, 92, 0, 0, my, alt, first_use, last_use,
                        guid, entries_lba, 128, 128, ecrc)
        h = h[:16] + struct.pack("<I", zlib.crc32(h) & 0xFFFFFFFF) + h[20:]
        return h + bytes(lbs - 92)

    mbr = bytearray(lbs)
    mbr[446:462] = struct.pack("<B3sB3sII", 0, b"\x00\x02\x00", 0xEE, b"\xff\xff\xff", 1, min(last, 0xFFFFFFFF))
    mbr[510:512] = b"\x55\xaa"
    out = {0: bytes(mbr), 1: header(1, last, 2), last: header(last, 1, last - es)}
    for i in range(es):                    # массивы записей — нули (разделов нет)
        out[2 + i] = bytes(lbs)
        out[last - es + i] = bytes(lbs)
    return out


def _write_gpt(dev):
    """Записать пустую GPT без внешних программ (если в образе нет sfdisk)."""
    lbs = int(read(f"/sys/block/{dev}/queue/logical_block_size") or 512)
    fd = os.open(f"/dev/{dev}", os.O_RDWR | os.O_SYNC)
    try:
        sectors = os.lseek(fd, 0, os.SEEK_END) // lbs
        if sectors < 128:
            raise OSError("слишком маленький диск")
        for lba, data in sorted(gpt_image(sectors, lbs).items()):
            os.lseek(fd, lba * lbs, os.SEEK_SET)
            os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)


def init_gpt(dev):
    """Создать пустую таблицу разделов GPT. Только для дисков, где disk_blank() == True."""
    if not disk_blank(dev):
        return False, "диск не пустой — не трогаем"
    try:
        p = subprocess.run(["sfdisk", "--quiet", "--wipe", "never", f"/dev/{dev}"], input="label: gpt\n",
                           capture_output=True, text=True, timeout=60)
        if p.returncode != 0:
            return False, (p.stderr or p.stdout).strip()[:200]
    except FileNotFoundError:  # в образе нет sfdisk — пишем таблицу сами
        try:
            _write_gpt(dev)
        except OSError as e:
            return False, f"запись GPT: {e}"
    except subprocess.TimeoutExpired as e:
        return False, f"sfdisk: {e}"
    run(["blockdev", "--rereadpt", f"/dev/{dev}"])
    pt = (run_json(["lsblk", "-J", "-o", "PTTYPE", f"/dev/{dev}"]) or {}).get("blockdevices", [{}])[0].get("pttype")
    return (True, "") if pt in (None, "gpt") else (False, f"после разметки таблица: {pt}")
