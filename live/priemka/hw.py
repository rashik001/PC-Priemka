"""Сбор характеристик железа (Linux). В демо-режиме — фиктивный ПК."""
import glob
import os
import re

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
    return info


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
        f = dict(re.findall(r"^\s*([^:\n]+):\s*(.*)$", block, re.M))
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
        }
        vram = read(f"/sys/bus/pci/devices/{addr}/mem_info_vram_total")  # amdgpu
        if vram.isdigit():
            g["vram_gb"] = round(int(vram) / 2**30)
        # встроенная графика: на шине 0 и Intel/AMD без своей памяти
        # базовые адаптеры (ASPEED на серверных платах, QEMU и т.п.) тоже считаем «встроенными»
        g["integrated"] = (addr.split(":")[1] == "00" and vid in ("8086", "1002")) or \
            vid not in ("10de", "1002", "8086")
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
    return out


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
        out.append({
            "dev": name, "kind": kind,
            "size_gb": gb(int(d.get("size") or 0)),
            "model": (d.get("model") or smart.get("model_name") or "").strip(),
            "serial": (d.get("serial") or smart.get("serial_number") or "").strip(),
            "firmware": smart.get("firmware_version", ""),
            "transport": d.get("tran") or "",
            "smart": _smart_summary(smart),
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
        "vendor": d("board_vendor"), "model": d("board_name"), "serial": d("board_serial"),
        "system_vendor": d("sys_vendor"), "system_model": d("product_name"),
        "system_serial": d("product_serial"), "uuid": d("product_uuid").lower(),
        "bios": d("bios_version"), "bios_date": d("bios_date"),
        "chassis_serial": d("chassis_serial"),
    }


def network():
    out = []
    for p in sorted(glob.glob("/sys/class/net/*")):
        n = os.path.basename(p)
        if n == "lo" or not os.path.exists(p + "/device"):
            continue  # только физические
        out.append({
            "name": n, "mac": read(p + "/address"),
            "link": read(p + "/carrier") == "1",
            "speed": int(num(read(p + "/speed"), 0) or 0) if read(p + "/carrier") == "1" else 0,
            "wifi": os.path.exists(p + "/wireless") or os.path.exists(p + "/phy80211"),
            "driver": os.path.basename(os.path.realpath(p + "/device/driver")),
        })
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
    inv = {"cpu": cpu(), "ram": ram(), "gpus": gpus(), "disks": disks(),
           "board": board(), "network": network(), "secure_boot": secure_boot(),
           "kernel": run(["uname", "-r"])[1].strip()}
    loaded, ver, errs = nvidia_driver_state()
    inv["nvidia_driver"] = {"loaded": loaded, "version": ver, "errors": errs,
                            "needed": any(g["vendor_id"] == "10de" for g in inv["gpus"])}
    return inv


def identity(inv):
    """Набор заводских идентификаторов, по которым ПК узнаётся повторно."""
    ids = set()
    b = inv.get("board", {})
    for k in ("uuid", "serial", "system_serial", "chassis_serial"):
        if not is_junk(b.get(k)):
            ids.add(f"{k}:{b[k].lower()}")
    for d in inv.get("disks", []):
        if not is_junk(d.get("serial")):
            ids.add(f"disk:{d['serial'].lower()}")
    for n in inv.get("network", []):
        if n.get("mac") and n["mac"] != "00:00:00:00:00:00":
            ids.add(f"mac:{n['mac'].lower()}")
    return sorted(ids)


def short_serial(inv):
    b = inv.get("board", {})
    for v in (b.get("system_serial"), b.get("serial"), b.get("chassis_serial")):
        if not is_junk(v):
            return re.sub(r"[^A-Za-z0-9-]", "", v)[:20]
    for n in inv.get("network", []):
        if n.get("mac"):
            return "MAC-" + n["mac"].replace(":", "")[-6:].upper()
    return "без-серийника"
