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
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           shell=isinstance(cmd, str))
        return p.returncode, p.stdout + ("" if p.returncode == 0 else p.stderr)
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
