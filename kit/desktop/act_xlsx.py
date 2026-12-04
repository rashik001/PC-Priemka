"""Акт приёмки в Excel с оформлением (openpyxl).

Форма: в первой строке — названия столбцов, закреплена только она (прокрутка и фильтр по столбцам);
под таблицей — название приёмки, итоги, позиции контракта и строка для подписей. При печати название
приёмки — в колонтитуле, строка заголовков повторяется на каждой странице.

payload = {"title", "acc", "summary", "cols": [...], "rows": [{col: value}], "positions": ["…"],
           "owners": [{"fio", "post", "dept", "req", "pos", "count", "pcs": [{"ID", "№", "Серийный № ПК", "MAC", "Вердикт"}]}]}
"""
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

THIN = Side(style="thin", color="B7B7B7")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEAD = PatternFill("solid", fgColor="DCE6F1")
ALT = PatternFill("solid", fgColor="F3F6FA")
VERD = {  # (заливка, цвет текста)
    "ok": ("E2F0D9", "1E6B34"), "warn": ("FFF2CC", "7F5F00"), "fail": ("FADBD8", "A61B1B"), "none": ("EEEEEE", "666666")}
TOP = Alignment(vertical="top", wrap_text=True)
CEN = Alignment(vertical="top", horizontal="center", wrap_text=True)
WIDTH = {"№": 6, "ID": 7, "Флешка": 8, "Позиция": 16, "Серийный № ПК": 14, "Ответственный": 26, "Отдел": 14,
         "Заявка": 11, "MAC": 19, "Плата": 22, "Процессор": 20, "Память": 30, "Видеокарта": 34, "Накопитель": 22,
         "Накопители": 44,
         "Тип": 7, "Интерфейс": 13, "Объём, ГБ": 9, "Чтение, МБ/с": 12, "Запись, МБ/с": 12, "S/N накопителя": 18,
         "Вердикт": 14, "Допсоглашение": 40, "Замечания": 48, "Дата проверки": 11, "Инв. номер": 12, "Дубли": 26}
CENTER = {"№", "ID", "Флешка", "Тип", "Объём, ГБ", "Позиция ТЗ", "Кол-во по таблице"}


def verdict_kind(v):
    v = str(v or "").upper()
    return "fail" if "НЕ ГОДЕН" in v else "warn" if "ЗАМЕЧАН" in v else "ok" if v.startswith("ГОДЕН") else "none"


def _head(ws, cols, widths):
    for j, h in enumerate(cols, 1):
        c = ws.cell(1, j, h)
        c.font, c.fill, c.border, c.alignment = Font(bold=True), HEAD, BOX, CEN
        ws.column_dimensions[get_column_letter(j)].width = widths.get(h, 12) if isinstance(widths, dict) else widths[j - 1]
    ws.freeze_panes = "A2"  # закреплены только названия столбцов
    ws.print_title_rows = "1:1"


def _page(ws, title):
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.oddHeader.center.text = title.replace("&", "&&")
    ws.oddFooter.right.text = "стр. &P из &N"


def _verdict_cell(c, v):
    fill, color = VERD[verdict_kind(v)]
    c.fill, c.font = PatternFill("solid", fgColor=fill), Font(bold=True, color=color)


def _text_block(ws, row, ncols, lines):
    """Строки текста на всю ширину таблицы (после таблицы)."""
    for text, kind in lines:
        c = ws.cell(row, 1, text)
        c.alignment = Alignment(wrap_text=True, vertical="top")
        c.font = Font(bold=True, size=14) if kind == "title" else Font(bold=True, size=12) if kind == "h" else Font(size=11)
        if ncols > 1:
            ws.merge_cells(start_row=row, end_row=row, start_column=1, end_column=ncols)
        if kind == "p":  # высота под перенос строк: ~ 1 строка на 250 символов ширины листа
            ws.row_dimensions[row].height = 15 * max(1, len(text) // 250 + 1)
        row += 1
    return row


def build(p, path):
    wb = Workbook()
    a = wb.active
    a.title = "Акт"
    cols, rows = p["cols"], p["rows"]
    _head(a, cols, WIDTH)
    for i, r in enumerate(rows, 2):
        for j, h in enumerate(cols, 1):
            v = r.get(h, "")
            c = a.cell(i, j, v)
            c.border, c.alignment = BOX, CEN if h in CENTER else TOP
            if h == "ID":
                c.font = Font(bold=True)
            elif h == "Вердикт":
                _verdict_cell(c, v)
    last = 1 + len(rows)
    if rows:
        a.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{last}"
    n = min(len(cols), 12)  # текст под таблицей — на ширину первых столбцов (иначе строка уезжает за экран)
    lines = [("", "p"), (p.get("title") or "АКТ приёмки компьютерной техники", "title"), (p.get("acc", ""), "h"),
             (p.get("summary", ""), "p")]
    if p.get("positions"):
        lines += [("", "p"), (p.get("positions_title") or "Позиции контракта", "h")] + [(x, "p") for x in p["positions"]]
    lines += [("", "p"), ("Приёмку провели: _______________________ / _______________ /     «___» __________ 20__ г.", "p")]
    _text_block(a, last + 1, n, lines)
    _page(a, f"{p.get('title', 'Акт приёмки')} · {p.get('acc', '')}")

    if p.get("owners"):
        b = wb.create_sheet("По ответственным")
        bc = ["ФИО", "Должность", "Отдел", "Заявка", "Позиция ТЗ", "Кол-во по таблице", "ID", "№", "Серийный № ПК", "MAC", "Вердикт"]
        _head(b, bc, [18, 24, 16, 11, 10, 10, 7, 6, 14, 19, 22])
        i, total, missing = 2, 0, 0
        for k, o in enumerate(p["owners"]):
            fill = ALT if k % 2 else None
            first = i
            pcs = list(o.get("pcs") or [])
            pcs += [{"ID": "— ещё не проверен —"}] * max(0, int(o.get("count") or 0) - len(pcs))
            for r in pcs:
                vals = [o.get("fio"), o.get("post"), o.get("dept"), o.get("req"), o.get("pos"), o.get("count"),
                        r.get("ID"), r.get("№"), r.get("Серийный № ПК"), r.get("MAC"), r.get("Вердикт")]
                for j, v in enumerate(vals, 1):
                    c = b.cell(i, j, v if (j > 6 or i == first) else None)
                    c.border, c.alignment = BOX, CEN if bc[j - 1] in CENTER or j in (7, 8) else TOP
                    if fill:
                        c.fill = fill
                    if (j == 1 and i == first) or j == 7:
                        c.font = Font(bold=True)
                    if j == 11 and v:
                        _verdict_cell(c, v)
                if r.get("№"):
                    total += 1
                else:
                    missing += 1
                i += 1
            for j in range(1, 7):  # ФИО, должность, отдел, заявка, позиция, кол-во — одной ячейкой на строку таблицы
                if i - 1 > first:
                    b.merge_cells(start_row=first, end_row=i - 1, start_column=j, end_column=j)
        b.auto_filter.ref = f"A1:K{i - 1}"
        _text_block(b, i, 11, [
            ("", "p"), ("Распределение ПК по ответственным лицам (таблица ПФО)", "h"),
            (f"Распределено ПК: {total}" + (f" · ещё не проверено: {missing}" if missing else "") +
             f" · строк таблицы: {len(p['owners'])} · лиц: {len({o.get('fio') for o in p['owners']})}", "p")])
        _page(b, f"По ответственным · {p.get('acc', '')}")
    wb.save(path)
    return path
