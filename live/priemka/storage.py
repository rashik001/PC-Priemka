"""Флешка: позиции (файл партия.json), нумерация ПК, повторное узнавание, сохранение отчётов и сводки."""
import datetime as dt
import glob
import json
import os
import re
import threading

import report
from util import DEMO, HERE, read, run

DIR_NAME = "ПРИЁМКА"
REPORTS = "отчёты"
MNT = "/run/priemka-flash"


_LOCK = threading.RLock()  # проверка/перемонтирование — из одного потока за раз
LAST_ERROR = ""  # почему флешка недоступна на запись — показывается оператору


def _mounts_of(dev):
    code, out = run(["findmnt", "-rno", "TARGET", "-S", dev], 10)
    return [l for l in out.splitlines() if l.strip()]


def remount_flash():
    with _LOCK:
        return _remount_flash()


def _remount_flash():
    """Флешка отвалилась по USB и вернулась (сброс порта, питание ноутбука) или смонтирована только
    на чтение — смонтировать заново по метке на запись."""
    global LAST_ERROR
    if DEMO:
        return False
    run(["umount", "-l", MNT], 10)
    run(["blkid", "-g"], 10)  # выкинуть из кэша blkid пропавшие устройства
    code, dev = run(["blkid", "-c", "/dev/null", "-L", "PRIEMKA"], 10)
    dev = dev.strip().splitlines()[0] if dev.strip() else ""
    if code != 0 or not dev:
        LAST_ERROR = "флешка с меткой PRIEMKA не видна системе (отвалилась по USB?)"
        return False
    os.makedirs(MNT, exist_ok=True)
    # если это же устройство ещё смонтировано (только чтение, /cdrom) — сначала перевести его на запись,
    # иначе второе монтирование на запись ядро не даст
    for t in _mounts_of(dev):
        run(["mount", "-o", "remount,rw", t], 10)
    code, out = run(["mount", "-t", "vfat", "-o", "rw,utf8,shortname=mixed,flush", dev, MNT], 20)
    if code != 0:
        LAST_ERROR = f"не удалось подключить флешку {dev}: {out.strip()[:160]}"
        return False
    ok = _writable(os.path.join(MNT, DIR_NAME))
    if ok:
        LAST_ERROR = ""
    return ok


def _writable(d):
    """Проверка записью: смонтировано «на запись» ещё не значит, что запись пройдёт."""
    global LAST_ERROR
    if not os.path.isdir(d):
        LAST_ERROR = f"нет папки {DIR_NAME} на флешке"
        return False
    p = os.path.join(d, ".проверка-записи")
    try:
        with open(p, "w") as f:
            f.write("ok")
            f.flush()
            os.fsync(f.fileno())
        os.remove(p)
        return True
    except OSError as e:
        LAST_ERROR = f"флешка не принимает запись: {e.strerror or e}"
        return False


def usb_events():
    """Сообщения ядра о USB-накопителях и ошибках чтения — почему пропала флешка."""
    if DEMO:
        return []
    code, out = run("journalctl -k -b --no-pager -o short-monotonic 2>/dev/null | grep -iE "
                    "'usb .*disconnect|reset .*usb|i/o error|offline device|squashfs error|"
                    "xhci.*(error|died|halt)|device descriptor read|unable to enumerate' | tail -8", 20)
    return [l.strip()[:220] for l in out.splitlines() if l.strip()]


def flash_root():
    """Папка ПРИЁМКА на флешке (смонтированной на запись)."""
    with _LOCK:
        return _flash_root()


def _flash_root():
    if DEMO:
        p = os.environ.get("PRIEMKA_FLASH") or os.path.join(HERE, "..", "..", "out", "demo-flash")
        os.makedirs(os.path.join(p, DIR_NAME, REPORTS), exist_ok=True)
        return os.path.join(p, DIR_NAME)
    # отчёты — только на настоящую флешку (vfat), и только если запись реально проходит. Если там копия
    # в памяти (загрузка «toram»), флешка отвалилась или смонтирована только на чтение — подключить заново
    toram = "toram" in read("/proc/cmdline").split()
    d = os.path.join(MNT, DIR_NAME)
    if run(["findmnt", "-no", "FSTYPE", MNT], 10)[1].strip() == "vfat" and _writable(d):
        os.makedirs(os.path.join(d, REPORTS), exist_ok=True)
        return d
    if remount_flash():
        os.makedirs(os.path.join(d, REPORTS), exist_ok=True)
        return d
    if not toram and _writable(os.path.join("/cdrom", DIR_NAME)):
        d = os.path.join("/cdrom", DIR_NAME)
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


def find_reference(root, batch_id, uid=None, acc=None):
    """Эталон позиции: ПК этой позиции, прошедший полную проверку (все тесты, без «не годен»), самый ранний.
    Сначала — на этой флешке; нет — эталон с другой флешки приёмки (его кладёт в партия.json программа приёмки)."""
    best = _find_reference(root, batch_id, uid)
    if best:
        return best
    r = ((acc or {}).get("references") or {}).get(batch_id)
    if r and r.get("uid") != uid and r.get("inventory"):
        return dict(r, _other_flash=True)
    return None


def _find_reference(root, batch_id, uid=None):
    best = None
    for r in all_reports(root):
        if r.get("batch_id") != batch_id or r.get("uid") == uid or not r.get("full_tests"):
            continue
        if r.get("verdict_code") not in ("ok", "warn") or not r.get("inventory"):
            continue
        if any(t.get("status") == "fail" for t in r.get("tests", []) + r.get("manual", [])):
            continue
        if best is None or r.get("number", 0) < best.get("number", 0):
            best = r
    return best


def find_inspected(root, batch_id, uid=None, acc=None):
    """ПК этой позиции, у которого оператор сам провёл осмотр корпуса (самый ранний; можно с другой флешки)."""
    best = _find_inspected(root, batch_id, uid)
    if best:
        return best
    r = ((acc or {}).get("inspected") or {}).get(batch_id)
    return r if r and r.get("uid") != uid and r.get("visual") else None


def _find_inspected(root, batch_id, uid=None):
    best = None
    for r in all_reports(root):
        if r.get("batch_id") != batch_id or r.get("uid") == uid or not r.get("visual_done") or r.get("visual_from"):
            continue
        if best is None or r.get("number", 0) < best.get("number", 0):
            best = r
    return best


def flash_info(root):
    """ПРИЁМКА/флешка.json: {"station": номер флешки, "id_base": сколько ID флешка уже выдала во ВСЕХ приёмках}.
    Пишет программа приёмки на ПК; файл переживает «Начать новую приёмку» и обновление образа."""
    try:
        with open(os.path.join(root, "флешка.json"), encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def station(root):
    try:
        return max(1, int(flash_info(root).get("station") or 1))
    except Exception:
        return 1


# ID ПК для маркера на корпусе: цифра флешки + 3 знака (без похожих 0/O, 1/I/L, Q).
# Счётчик флешки идёт только вперёд (через все приёмки), код — перестановка счётчика: 27000 разных на флешку.
ID_ABC = "23456789ABCDEFGHJKMNPRSTUVWXYZ"


def id_code(n):
    v = (n * 7919 + 4321) % 27000
    return ID_ABC[v // 900] + ID_ABC[v // 30 % 30] + ID_ABC[v % 30]


def next_pc_id(root):
    """(счётчик, ID) — следующий свободный: больше всех выданных этой флешкой (по отчётам и по флешка.json)."""
    info = flash_info(root)
    try:
        base = int(info.get("id_base") or 0)
    except Exception:
        base = 0
    used = [int(r.get("id_n") or 0) for r in all_reports(root)]
    n = max(used + [base]) + 1
    return n, f"{station(root)}{id_code(n)}"


def next_number(root, acc):
    """Номера сквозные на всю приёмку. Флешек несколько — у каждой свои сотни (1: №1…, 2: №101…, 3: №201…),
    чтобы номера ПК с разных флешек не совпадали."""
    ids = batch_ids(acc)
    aid = (acc or {}).get("acceptance_id")
    base = (station(root) - 1) * 100
    nums = [r.get("number", 0) for r in all_reports(root)
            if (not acc or r.get("batch_id") in ids or (aid and r.get("acceptance_id") == aid))
            and base < r.get("number", 0) <= base + 99]
    return max(nums, default=base) + 1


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
