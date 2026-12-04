"""«Приёмка ПК» для Windows: одно окно — флешки, позиции из ТЗ, ответственные, акт, запись флешек.

Интерфейс — тот же, что был в «Программа приёмки.html» (kit/app/app.html), только открыт в окне программы
(WebView2, есть в Windows 10/11), а работа с флешками и дисками идёт через этот модуль:
  * флешки приёмки находятся сами (том с меткой PRIEMKA) — папки выбирать не нужно;
  * запись флешек (стереть / добавить без форматирования / обновить) — kit/tools/flash-tool.ps1
    с правами администратора (Windows спросит разрешение только в этот момент).
"""
import base64
import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
T0 = time.time()

import webview

APP_NAME = "Приёмка ПК"
LABEL = "PRIEMKA"
DIR_NAME = "ПРИЁМКА"
FROZEN = getattr(sys, "frozen", False)
RES = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
EXE_DIR = os.path.dirname(sys.executable if FROZEN else os.path.abspath(__file__))
NOWIN = 0x08000000  # CREATE_NO_WINDOW

k32 = ctypes.windll.kernel32
k32.SetErrorMode(0x0001 | 0x8000)  # без окон «Вставьте диск» при опросе пустых картридеров


def res(*p):
    return os.path.join(RES, *p)


def tool_path():
    """Скрипт записи флешек: внутри программы (.exe) или в kit/tools (запуск из проекта)."""
    p = res("flash-tool.ps1")
    return p if os.path.isfile(p) else os.path.join(os.path.dirname(RES), "tools", "flash-tool.ps1")


def system_dir():
    """Папка с системой флешки: рядом с программой «система», иначе — сборка проекта out/usb."""
    cands = [os.environ.get("PRIEMKA_SYSTEM", ""), os.path.join(EXE_DIR, "система")]
    d = EXE_DIR
    for _ in range(5):
        cands.append(os.path.join(d, "out", "usb"))
        d = os.path.dirname(d)
    for c in cands:
        if c and os.path.isfile(os.path.join(c, "casper", "filesystem.squashfs")):
            return c
    return ""


# ---------------------------------------------------------------- тома
def volumes():
    """Все тома с буквой: [{letter, label, size, free, type}] — через WinAPI, без PowerShell (быстро)."""
    out = []
    mask = k32.GetLogicalDrives()
    for i in range(26):
        if not mask & (1 << i):
            continue
        root = f"{chr(65 + i)}:\\"
        dtype = k32.GetDriveTypeW(root)
        if dtype not in (2, 3):  # съёмный / фиксированный (некоторые флешки — «фиксированные»)
            continue
        lab = ctypes.create_unicode_buffer(261)
        fs = ctypes.create_unicode_buffer(261)
        if not k32.GetVolumeInformationW(root, lab, 261, None, None, None, fs, 261):
            continue
        free, total = ctypes.c_ulonglong(), ctypes.c_ulonglong()
        k32.GetDiskFreeSpaceExW(root, None, ctypes.byref(total), ctypes.byref(free))
        out.append({"letter": chr(65 + i), "label": lab.value, "fs": fs.value, "size": total.value,
                    "free": free.value, "removable": dtype == 2})
    return out


def read_text(p, default=""):
    try:
        with open(p, encoding="utf-8-sig") as f:
            return f.read()
    except Exception:
        return default


def ps(script, timeout=60):
    """PowerShell без окна, вывод — JSON."""
    p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + script],
                       capture_output=True, timeout=timeout, creationflags=NOWIN)
    return p.stdout.decode("utf-8", "replace").strip(), p.stderr.decode("utf-8", "replace").strip()


USB_PS = r"""
$o = foreach ($d in Get-Disk | Where-Object { $_.BusType -in 'USB','SD' } | Sort-Object Number) {
  $parts = foreach ($p in @(Get-Partition -DiskNumber $d.Number -ErrorAction SilentlyContinue | Where-Object { $_.Type -ne 'Reserved' } | Sort-Object Offset)) {
    $v = $p | Get-Volume -ErrorAction SilentlyContinue
    [pscustomobject]@{ num = $p.PartitionNumber; letter = "$(if ($p.DriveLetter -and $p.DriveLetter -ne [char]0) { $p.DriveLetter })";
      fs = "$($v.FileSystem)"; label = "$($v.FileSystemLabel)"; size = $p.Size; free = $(if ($v) { $v.SizeRemaining } else { 0 });
      ext = ($p.MbrType -in 5, 15 -or $p.Type -eq 'Extended') }
  }
  [pscustomobject]@{ number = $d.Number; name = "$($d.FriendlyName)"; size = $d.Size; style = "$($d.PartitionStyle)";
    free = $d.LargestFreeExtent; system = ($d.IsBoot -or $d.IsSystem); parts = @($parts) }
}
ConvertTo-Json -Depth 5 -Compress @($o)
"""


# ---------------------------------------------------------------- запуск с правами администратора
class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("fMask", wt.ULONG), ("hwnd", wt.HWND), ("lpVerb", wt.LPCWSTR),
                ("lpFile", wt.LPCWSTR), ("lpParameters", wt.LPCWSTR), ("lpDirectory", wt.LPCWSTR),
                ("nShow", ctypes.c_int), ("hInstApp", wt.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                ("lpClass", wt.LPCWSTR), ("hkeyClass", wt.HKEY), ("dwHotKey", wt.DWORD),
                ("hIconOrMonitor", wt.HANDLE), ("hProcess", wt.HANDLE)]


def run_elevated(args):
    """Запустить PowerShell от администратора (Windows спросит разрешение). Вернуть дескриптор процесса."""
    params = subprocess.list2cmdline(args)
    sei = SHELLEXECUTEINFOW(cbSize=ctypes.sizeof(SHELLEXECUTEINFOW), fMask=0x40,  # SEE_MASK_NOCLOSEPROCESS
                            lpVerb="runas", lpFile="powershell.exe", lpParameters=params, nShow=0)
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(sei)):
        err = ctypes.GetLastError()
        raise RuntimeError("отменено — без прав администратора записать флешку нельзя" if err == 1223 else f"не удалось запустить (код {err})")
    return sei.hProcess


class Job:
    def __init__(self, args, title, elevated=True):
        self.title = title
        fd, self.log = tempfile.mkstemp(prefix="priemka-job-", suffix=".log")
        os.close(fd)
        self.pos = 0
        self.code = None
        self.h = None
        self.err = ""
        try:
            if not elevated:
                self.p = subprocess.Popen(["powershell"] + args + ["-Log", self.log], creationflags=NOWIN)
                self.h = None
                return
            self.h = run_elevated(args + ["-Log", self.log])
        except Exception as e:
            self.err = str(e)
            self.code = -1

    def poll(self):
        lines = []
        try:
            with open(self.log, encoding="utf-8", errors="replace") as f:
                f.seek(self.pos)
                data = f.read()
            cut = data.rfind("\n") + 1  # только целые строки
            self.pos += len(data[:cut].encode("utf-8"))
            lines = data[:cut].splitlines()
        except Exception:
            pass
        if self.code is None and getattr(self, "p", None) and self.p.poll() is not None:
            time.sleep(0.2)
            self.code = self.p.returncode
            lines += self.poll()["lines"]
        if self.code is None and self.h:
            code = wt.DWORD()
            k32.GetExitCodeProcess(self.h, ctypes.byref(code))
            if code.value != 259:  # STILL_ACTIVE
                time.sleep(0.2)
                k32.CloseHandle(self.h)
                self.h = None
                self.code = code.value
                lines += self.poll()["lines"]  # дочитать хвост
        return {"lines": lines, "done": self.code is not None, "code": self.code, "err": self.err}


# ---------------------------------------------------------------- API для интерфейса (window.pywebview.api)
class Api:
    def __init__(self):
        self._jobs = {}
        self._window = None

    # --- флешки приёмки
    def flashes(self):
        out = []
        fake = [x for x in os.environ.get("PRIEMKA_FAKE_FLASHES", "").split(";") if x]
        if fake:  # проверка программы без настоящих флешек: папки, в каждой — ПРИЁМКА
            vols = [{"letter": os.path.basename(x.rstrip("/\\")), "label": LABEL, "fs": "FAT32", "size": 8 << 30,
                     "free": 6 << 30, "removable": True, "_root": x} for x in fake]
        else:
            vols = volumes()
        for v in vols:
            if v["label"].upper() != LABEL:
                continue
            root = v.get("_root") or f"{v['letter']}:\\"
            d = os.path.join(root, DIR_NAME)
            if not os.path.isdir(d):
                try:
                    os.makedirs(os.path.join(d, "отчёты"), exist_ok=True)
                except Exception:
                    pass
            info = {}
            try:
                info = json.loads(read_text(os.path.join(d, "флешка.json"), "{}") or "{}")
            except Exception:
                pass
            out.append({**v, "root": d, "station": info.get("station"),
                        "version": read_text(os.path.join(root, ".disk", "info")).strip()})
        return out

    def usb_disks(self):
        out, err = ps(USB_PS, 90)
        try:
            disks = json.loads(out or "[]")
        except Exception:
            raise RuntimeError("не удалось получить список дисков: " + (err or out)[:300])
        if isinstance(disks, dict):
            disks = [disks]
        for d in disks:
            if isinstance(d.get("parts"), dict):
                d["parts"] = [d["parts"]]
            d["parts"] = d.get("parts") or []
            for p in d["parts"]:
                if p.get("label") == LABEL and p.get("letter"):
                    d["priemka"] = p["letter"]
                    d["station"] = None
                    try:
                        d["station"] = json.loads(read_text(f"{p['letter']}:\\{DIR_NAME}\\флешка.json", "{}") or "{}").get("station")
                    except Exception:
                        pass
                    d["version"] = read_text(f"{p['letter']}:\\.disk\\info").strip()
        return disks

    def system_info(self):
        d = system_dir()
        size = 0
        if d:
            for dp, _dn, fn in os.walk(d):
                for f in fn:
                    try:
                        size += os.path.getsize(os.path.join(dp, f))
                    except OSError:
                        pass
        return {"dir": d, "version": read_text(os.path.join(d, ".disk", "info")).strip() if d else "", "size": size}

    # --- запись флешек
    def job_start(self, mode, disk=-1, letters=""):
        src = system_dir()
        if not src:
            raise RuntimeError("нет папки «система» рядом с программой — записывать нечего")
        args = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", tool_path(),
                "-Mode", mode, "-Src", src]
        if mode in ("wipe", "add"):
            args += ["-Disk", str(int(disk))]
        else:
            args += ["-Letters", str(letters)]
        jid = str(len(self._jobs) + 1)
        test = os.environ.get("PRIEMKA_TEST_DIR")
        if test:  # проверка: обновление в папку, без прав администратора и без дисков
            args = [a for a in args if a not in ("-WindowStyle", "Hidden")] + ["-TestDir", test]
        self._jobs[jid] = Job(args, mode, elevated=not test)
        return jid

    def job_poll(self, jid):
        return self._jobs[jid].poll()

    # --- файлы (папка ПРИЁМКА на флешках, архив)
    def fs_list(self, path):
        with os.scandir(path) as it:
            return [[e.name, e.is_dir()] for e in it]

    def fs_kind(self, path):
        return "dir" if os.path.isdir(path) else "file" if os.path.isfile(path) else ""

    def fs_read(self, path):
        with open(path, "rb") as f:
            return base64.b64encode(f.read()).decode()

    def fs_read_texts(self, path, ext=".json"):
        """Все файлы *.ext папки одним вызовом (отчёты): {имя: текст}."""
        out = {}
        for e in os.scandir(path):
            if e.is_file() and e.name.lower().endswith(ext):
                try:
                    with open(e.path, encoding="utf-8") as f:
                        out[e.name] = f.read()
                except Exception:
                    pass
        return out

    def fs_write(self, path, b64):
        data = base64.b64decode(b64)
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        return True

    def fs_mkdir(self, path):
        os.makedirs(path, exist_ok=True)
        return True

    def fs_remove(self, path):
        if os.path.isdir(path):
            shutil.rmtree(path)
        elif os.path.exists(path):
            os.remove(path)
        return True

    # --- окна выбора, открыть файл
    def pick_folder(self):
        r = self._window.create_file_dialog(webview.FOLDER_DIALOG)
        return (r[0] if isinstance(r, (list, tuple)) else r) if r else ""

    def save_file(self, name, b64):
        r = self._window.create_file_dialog(webview.SAVE_DIALOG, save_filename=name,
                                           directory=os.path.join(os.path.expanduser("~"), "Documents"))
        if not r:
            return ""
        p = r[0] if isinstance(r, (list, tuple)) else r
        with open(p, "wb") as f:
            f.write(base64.b64decode(b64))
        return p

    def act_xlsx(self, payload, name):
        """Акт в Excel с оформлением (kit/desktop/act_xlsx.py): спросить, куда сохранить, и записать."""
        p = os.environ.get("PRIEMKA_SAVE_TO")  # для проверок: без окна выбора
        if p:
            p = os.path.join(p, name)
        else:
            r = self._window.create_file_dialog(webview.SAVE_DIALOG, save_filename=name,
                                               directory=os.path.join(os.path.expanduser("~"), "Documents"))
            if not r:
                return ""
            p = r[0] if isinstance(r, (list, tuple)) else r
        import act_xlsx
        return act_xlsx.build(json.loads(payload), p)

    def open_path(self, path):
        # через Проводник: иначе Excel унаследует от программы путь поиска библиотек, подхватит их из папки
        # «программа» и не даст её обновить, пока открыт
        subprocess.Popen(["explorer", path])
        return True

    def show_in_folder(self, path):
        subprocess.Popen(["explorer", "/select,", path])
        return True


def main():
    api = Api()
    html = res("ui.html")
    win = webview.create_window(APP_NAME, url=html, js_api=api, width=1440, height=920, min_size=(1000, 640),
                                text_select=True)
    api._window = win
    tlog = os.environ.get("PRIEMKA_TIMING")  # замер запуска (для разработчика): время до загрузки страницы — в файл
    if tlog:
        def loaded():
            time.sleep(1.5)
            st = win.evaluate_js('document.getElementById("flashState").textContent + " · акт: " + (typeof posShort === "function" ? "новый" : "СТАРЫЙ")')
            with open(tlog, "w", encoding="utf-8") as f:
                f.write(f"loaded {loaded.t:.2f} s; через 1,5 с: {st}")
            win.destroy()
        win.events.loaded += lambda: (setattr(loaded, "t", time.time() - T0), loaded())
    store = os.path.join(os.environ.get("LOCALAPPDATA", tempfile.gettempdir()), "PriemkaPC")
    os.makedirs(store, exist_ok=True)
    # кеш страницы — долой: иначе после обновления программы окно показывает старую версию интерфейса
    # (так 04.12 выгрузился акт старого вида). Настройки (Local Storage) не трогаем.
    for d in ("Cache", "Code Cache", "Service Worker"):
        shutil.rmtree(os.path.join(store, "EBWebView", "Default", d), ignore_errors=True)
    webview.start(private_mode=False, storage_path=store, debug=bool(os.environ.get("PRIEMKA_DEBUG")))


if __name__ == "__main__":
    main()
