"""Общие мелочи: запуск команд, чтение файлов, демо-режим."""
import json
import os
import re
import subprocess

DEMO = bool(os.environ.get("PRIEMKA_DEMO"))
HERE = os.path.dirname(os.path.abspath(__file__))

JUNK_IDS = {
    "", "none", "not specified", "not applicable", "to be filled by o.e.m.", "default string",
    "system serial number", "base board serial number", "0123456789", "123456789", "n/a",
    "chassis serial number", "o.e.m.", "unknown", "0", "00000000",
    "03000200-0400-0500-0006-000700080009",
    "00000000-0000-0000-0000-000000000000", "ffffffff-ffff-ffff-ffff-ffffffffffff",
}


def is_junk(v):
    return v is None or str(v).strip().lower() in JUNK_IDS


def run(cmd, timeout=30, check=False):
    """Запустить команду, вернуть (код, stdout). Никогда не бросает исключение по таймауту."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8",
                           errors="replace", shell=isinstance(cmd, str))
        return p.returncode, (p.stdout or "") + ("" if p.returncode == 0 else (p.stderr or ""))
    except FileNotFoundError:
        return 127, ""
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
        return 124, out


def run_json(cmd, timeout=30):
    code, out = run(cmd, timeout)
    try:
        return json.loads(out)
    except Exception:
        return None


def read(path, default=""):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except Exception:
        return default


def num(s, default=None):
    m = re.search(r"-?\d+(?:[.,]\d+)?", str(s or ""))
    return float(m.group(0).replace(",", ".")) if m else default


def gb(bytes_):
    return round(bytes_ / 1e9) if bytes_ else 0


def pcie_text(l):
    """{'gen': 4, 'width': 4, ...} -> 'PCIe 4.0 x4'."""
    if not l or not l.get("gen"):
        return ""
    s = f"PCIe {l['gen']}.0 x{l.get('width') or '?'}"
    if l.get("gen_max") and (l["gen_max"], l.get("width_max")) != (l["gen"], l.get("width")):
        s += f" (умеет {l['gen_max']}.0 x{l.get('width_max') or '?'})"
    if l.get("slot_gen") and l.get("gen_max") and l["slot_gen"] < l["gen_max"]:
        s += f", слот PCIe {l['slot_gen']}.0"
    return s


def link_text(d):
    """Интерфейс диска: 'PCIe 4.0 x4' или 'SATA 6.0 Гбит/с'."""
    if d.get("pcie"):
        return pcie_text(d["pcie"])
    s = d.get("sata") or {}
    if not s.get("current"):
        return ""
    g = lambda v: v.replace("Gb/s", "Гбит/с")
    return "SATA " + g(s["current"]) + (f" (умеет {g(s['max'])})" if s.get("max") and s["max"] != s["current"] else "")
