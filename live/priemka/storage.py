"""Флешка: партия, нумерация ПК, повторное узнавание, сохранение отчётов и сводки."""
import datetime as dt
import glob
import json
import os
import re

import report
from util import DEMO, HERE, run

DIR_NAME = "ПРИЁМКА"
REPORTS = "отчёты"


def flash_root():
    """Папка ПРИЁМКА на флешке (смонтированной на запись)."""
    if DEMO:
        p = os.environ.get("PRIEMKA_FLASH") or os.path.join(HERE, "..", "..", "out", "demo-flash")
        os.makedirs(os.path.join(p, DIR_NAME, REPORTS), exist_ok=True)
        return os.path.join(p, DIR_NAME)
    for base in ("/run/priemka-flash", "/cdrom"):
        d = os.path.join(base, DIR_NAME)
        if os.path.isdir(d):
            os.makedirs(os.path.join(d, REPORTS), exist_ok=True)
            return d
    return None


def load_batch(root):
    """Приёмка с флешки: {"acceptance_id", "name", "created", "batches": [партия, ...]}.

    Старый формат (одна партия в корне файла) превращается в приёмку из одной партии.
    """
    try:
        with open(os.path.join(root, "партия.json"), encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        return None
    except Exception as e:
        return {"error": f"файл партия.json повреждён: {e}"}
    if isinstance(raw.get("batches"), list):
        acc = raw
    else:
        acc = {"acceptance_id": raw.get("batch_id"), "name": raw.get("name", ""),
               "created": raw.get("created", ""), "batches": [raw]}
    acc["batches"] = [b for b in acc["batches"] if isinstance(b, dict) and b.get("batch_id")]
    for b in acc["batches"]:
        b.setdefault("tests", {})
        b.setdefault("spec", {})
    return acc


def batch_ids(acc):
    return {b["batch_id"] for b in (acc or {}).get("batches", [])}


def all_reports(root):
    out = []
    for f in sorted(glob.glob(os.path.join(root, REPORTS, "*.json"))):
        try:
            with open(f, encoding="utf-8") as fh:
                r = json.load(fh)
            r["_file"] = f
            out.append(r)
        except Exception:
            pass
    return out


def find_previous(root, ids):
    """Отчёт об этом же ПК (по заводским идентификаторам), самый свежий."""
    ids = set(ids)
    best = None
    for r in all_reports(root):
        common = ids & set(r.get("identity", []))
        if common and (best is None or r.get("started", "") > best.get("started", "")):
            best = r
    return best


def next_number(root, acc):
    """Номера сквозные на всю приёмку — на складе №07 один, в какой бы партии он ни был."""
    ids = batch_ids(acc)
    aid = (acc or {}).get("acceptance_id")
    nums = [r.get("number", 0) for r in all_reports(root)
            if not acc or r.get("batch_id") in ids or (aid and r.get("acceptance_id") == aid)]
    return max(nums, default=0) + 1


def report_base(rep):
    day = rep["started"][:10]
    return f"{rep['number']:02d}_{day}_{rep['serial']}"


def save(root, rep):
    """Атомарно записать JSON + HTML отчёта и пересобрать сводку."""
    base = os.path.join(root, REPORTS, report_base(rep))
    # при перепроверке номер тот же, но серийник/дата могли поменяться — убрать старые файлы
    for old in glob.glob(os.path.join(root, REPORTS, f"{rep['number']:02d}_*.json")):
        try:
            with open(old, encoding="utf-8") as fh:
                o = json.load(fh)
            if o.get("uid") == rep.get("uid") and \
                    not old.startswith(base):
                os.remove(old)
                h = old[:-5] + ".html"
                if os.path.exists(h):
                    os.remove(h)
        except Exception:
            pass
    _write(base + ".json", json.dumps(rep, ensure_ascii=False, indent=1))
    _write(base + ".html", report.pc_html(rep))
    rebuild_summary(root)
    run("sync", timeout=60)


def rebuild_summary(root):
    reps = all_reports(root)
    acc = load_batch(root)
    if not acc or acc.get("error"):
        acc = {}
    _write(os.path.join(root, "Приёмка.html"), report.summary_html(acc, reps))


def _write(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def now():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def safe(s):
    return re.sub(r"[^\w.-]+", "-", s, flags=re.U).strip("-")
