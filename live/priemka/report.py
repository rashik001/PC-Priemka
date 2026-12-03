"""HTML-отчёты: по одному ПК и сводка по флешке. Самодостаточные файлы, открываются в любом браузере."""
import html

from spec import net_text
from util import link_text, pcie_text

ICON = {"ok": "✅", "fail": "❌", "warn": "❌", "skip": "–", "info": "", "extra": "⚠️", "pending": "?"}
WORD = {"ok": "норма", "fail": "не совпадает / ошибка", "warn": "замечание", "skip": "пропущено", "info": "сведения",
        "extra": "больше заявленного — нужно допсоглашение"}
VERDICT_CLASS = {"ok": "v-ok", "warn": "v-warn", "fail": "v-fail", "progress": "v-prog"}

CSS = """
:root{--fg:#1d1d1f;--mut:#6e6e73;--line:#d9d9de;--bg:#fff;--ok:#1a7f37;--fail:#c62828;--warn:#9a6700;--soft:#f5f5f7}
*{box-sizing:border-box}body{font:15px/1.45 -apple-system,Segoe UI,Roboto,Arial,sans-serif;color:var(--fg);
background:var(--bg);margin:0;padding:24px;max-width:1100px;margin:auto}
h1{font-size:26px;margin:0 0 4px}h2{font-size:18px;margin:28px 0 8px}.mut{color:var(--mut)}
table{border-collapse:collapse;width:100%}td,th{padding:7px 9px;border-bottom:1px solid var(--line);
text-align:left;vertical-align:top}th{font-weight:600;background:var(--soft);font-size:13px}
.st{white-space:nowrap}.note{color:var(--mut);font-size:13px}.r-fail td{background:#fdecea}
.r-warn td{background:#fff8e1}.r-extra td{background:#fff3cd}.agr{color:#8a5a00}.badge{display:inline-block;padding:6px 14px;border-radius:8px;
font-weight:700;font-size:20px;color:#fff}.v-ok{background:var(--ok)}.v-warn{background:var(--warn)}
.v-fail{background:var(--fail)}.v-prog{background:#888}.num{font-size:44px;font-weight:800;margin-right:14px}
.head{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.kv td:first-child{color:var(--mut);width:220px}
a{color:#0a58ca}.cnt span{margin-right:18px}@media print{body{padding:0}a{color:inherit;text-decoration:none}}
"""


def e(s):
    return html.escape(str(s if s is not None else ""))


def verdict_badge(rep):
    code = rep.get("verdict_code", "progress")
    txt = rep.get("verdict") or "ПРОВЕРКА НЕ ЗАВЕРШЕНА"
    return f'<span class="badge {VERDICT_CLASS.get(code, "v-prog")}">{e(txt)}</span>'


def base_name(rep):
    return f"{rep['number']:02d}_{rep['started'][:10]}_{rep['serial']}"


def serial_text(rep):
    """Серийный № для отчёта/реестра: введённый оператором (с коробки/паспорта или S/N платы)."""
    s = rep.get("serial_entered") or rep.get("serial") or ""
    return s + (" (S/N платы)" if rep.get("serial_kind") == "board" else "" if rep.get("serial_entered") else " (авто)")


def _page(title, body):
    return (f'<!doctype html><html lang="ru"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{e(title)}</title><style>{CSS}</style></head><body>{body}</body></html>')


def pc_html(rep):
    inv = rep.get("inventory", {})
    b = inv.get("board", {})
    out = [f'<div class="head"><span class="num">{e(rep.get("pc_id") or "")} №{rep["number"]:02d}</span>{verdict_badge(rep)}</div>',
           f'<h1>{e(rep.get("batch_name", ""))}</h1>',
           f'<div class="mut">Проверка {e(rep.get("started", ""))}'
           f'{" — " + e(rep["finished"][11:16]) if rep.get("finished") else ""}'
           f' · серийный № {e(serial_text(rep))}'
           f'{" · MAC " + e(rep["mac"]) if rep.get("mac") else ""}'
           f'{" · без тестов, как эталон №%02d" % rep["reference"] if rep.get("reference") else ""}'
           f'{" · перепроверка" if rep.get("recheck") else ""}</div>']
    if rep.get("problems"):
        out.append("<h2>Что не так</h2><ul>" + "".join(f"<li>{e(p)}</li>" for p in rep["problems"]) + "</ul>")
    if rep.get("agreement"):
        out.append("<h2 class=agr>⚠️ Больше заявленного — нужно допсоглашение</h2><ul>" +
                   "".join(f"<li>{e(p)}</li>" for p in rep["agreement"]) + "</ul>")

    out.append(f"<h2>{'Сверка с ТЗ' if rep.get('reqs') else 'Сверка характеристик'}</h2>"
               "<table><tr><th>Узел</th><th>Параметр</th><th>Заявлено</th>"
               "<th>По факту</th><th></th></tr>")
    for r in rep.get("compare", []):
        out.append(f'<tr class="r-{r["status"]}"><td>{e(r["section"])}</td><td>{e(r["param"])}</td>'
                   f'<td>{e(r["expected"])}</td><td>{e(r["actual"])}'
                   f'{"<div class=note>" + e(r["note"]) + "</div>" if r.get("note") else ""}</td>'
                   f'<td class="st">{ICON.get(r["status"], "")}</td></tr>')
    out.append("</table>")

    tests = rep.get("tests", []) + rep.get("manual", [])
    if tests:
        out.append("<h2>Проверка работоспособности</h2><table><tr><th>Проверка</th><th>Результат</th><th></th></tr>")
        for t in tests:
            if t.get("list"):  # накопители: диск — заголовком, его пункты списком
                det = "".join(f"<li>{e(d.strip().lstrip('•').strip())}</li>" if d.startswith(" ")
                              else f"<div class=note style='margin-top:6px'><b>{e(d)}</b></div>"
                              for d in t.get("details", []))
                det = det.replace("</b></div><li>", "</b></div><ul style='margin:2px 0'><li>") \
                         .replace("</li><div", "</li></ul><div")
                det += "</ul>" if det.endswith("</li>") else ""
            else:
                det = "".join(f"<div class=note>{e(d)}</div>" for d in t.get("details", []))
            out.append(f'<tr class="r-{t["status"]}"><td>{e(t["title"])}</td><td>{e(t["summary"])}{det}</td>'
                       f'<td class="st">{ICON.get(t["status"], "")}</td></tr>')
        out.append("</table>")
    if rep.get("operator_note"):
        out.append(f"<h2>Комментарий оператора</h2><p>{e(rep['operator_note'])}</p>")

    # подробности и серийные номера
    out.append('<h2>Серийные номера и подробности</h2><table class="kv">')
    kv = [("Система", f"{b.get('system_vendor', '')} {b.get('system_model', '')}"),
          ("Серийный № системы", b.get("system_serial")),
          ("Материнская плата", f"{b.get('vendor', '')} {b.get('model', '')}"),
          ("BIOS", f"{b.get('bios', '')} от {b.get('bios_date', '')}"),
          ("UUID", b.get("uuid")),
          ("Процессор", inv.get("cpu", {}).get("model"))]
    ram = inv.get("ram", {})
    for m in ram.get("modules", []):
        extra = (f" · чипы {m['dram_vendor']}" if m.get("dram_vendor") else "") +                 (f" · JEDEC {m['jedec_speed']} CL{m['cl']}" if m.get("jedec_speed") and m.get("cl") else "") +                 (" · XMP" if m.get("xmp") else "") + (" · EXPO" if m.get("expo") else "") +                 (f" · выпуск {m['date']}" if m.get("date") else "")
        kv.append((f"Память {m['slot']}", f"{m['size_gb']:g} ГБ {m['type']}-{m['speed']} · {m['vendor']} "
                                          f"{m['part']} · S/N {m['serial']}{extra}"
                                          f"{' · данные: ' + m['source'] if m.get('source') else ''}"))
    for m in ram.get("spd_unmatched", []):
        kv.append((f"SPD {m.get('addr', '')}", f"{m['type']}-{m['speed']}" + (f" CL{m['cl']}" if m.get("cl") else "") +
                   f" · {m['vendor'] or '?'} {m['part']} · чипы {m['dram_vendor'] or '?'} · S/N {m['serial']}" +
                   (f" · {m['date']}" if m.get("date") else "") + (" · XMP" if m.get("xmp") else "") +
                   (" · EXPO" if m.get("expo") else "")))
    if "spd" in ram and not ram["spd"]:
        kv.append(("SPD памяти", "не прочитан, данные о памяти — из BIOS (dmidecode)" +
                   (f". Причина: {ram['spd_error']}" if ram.get("spd_error") else "") +
                   ". Для полного чтения загрузите флешку пунктом «как CPU-Z»."))
    for g in inv.get("gpus", []):
        kv.append(("Видео", f"{g['name']} ({g['vendor']}) · PCI {g['vendor_id']}:{g['device_id']}"
                            f"{' · ' + pcie_text(g['pcie']) if pcie_text(g.get('pcie')) else ''}"
                            f"{' · S/N ' + g['serial'] if g.get('serial') and g['serial'] not in ('[N/A]', 'N/A') else ''}"
                            f"{' · драйвер ' + g['driver_version'] if g.get('driver_version') else ''}"))
    for d in inv.get("disks", []):
        s = d.get("smart", {})
        kv.append((f"Диск {d['dev']}", f"{d['model']} · {d['size_gb']} ГБ {d['kind']}"
                                       f"{' · ' + link_text(d) if link_text(d) else ''} · S/N {d['serial']} · "
                                       f"прошивка {d.get('firmware', '')} · наработка {s.get('hours', '?')} ч"))
    for o in inv.get("optical", []):
        kv.append((f"Дисковод {o['dev']}", f"{o['vendor']} {o['model']} · прошивка {o['firmware']}" +
                   (" · внешний USB" if o.get("usb") else "")))
    if "optical" in inv and not inv["optical"]:
        kv.append(("Дисковод", "нет"))
    for n in inv.get("network", []):
        kv.append((f"{n.get('kind') or ('Wi-Fi' if n['wifi'] else 'Ethernet')} {n['name']}".strip(), net_text(n)))
    sb = inv.get("secure_boot")
    kv.append(("Secure Boot", "включён" if sb else ("выключен" if sb is False else "нет данных")))
    for k, v in kv:
        out.append(f"<tr><td>{e(k)}</td><td>{e(v)}</td></tr>")
    out.append("</table>")
    if ram.get("spd"):
        out.append("<h2>Дамп SPD памяти</h2>" + "".join(
            f'<details><summary>{e(m.get("addr", ""))} · {e(m["part"])}</summary>'
            f'<pre style="font-size:11px;white-space:pre-wrap">{_hexdump(m.get("hex", ""))}</pre></details>'
            for m in ram["spd"]))
    out.append(f'<p class="mut">Программа приёмки ПК {e(rep.get("app_version", ""))} · позиция {e(rep.get("batch_id"))}</p>')
    return _page(f"№{rep['number']:02d} {rep.get('batch_name', '')}", "".join(out))


def _stats(reps):
    cnt = {k: sum(1 for r in reps if r.get("verdict_code") == k) for k in ("ok", "warn", "fail")}
    prog = sum(1 for r in reps if r.get("verdict_code") not in ("ok", "warn", "fail"))
    return (f'<p class="cnt"><span>Проверено: <b>{len(reps)}</b></span><span>✅ годен: <b>{cnt["ok"]}</b></span>'
            f'<span>⚠️ с замечаниями: <b>{cnt["warn"]}</b></span><span>❌ не годен: <b>{cnt["fail"]}</b></span>'
            f'{"<span>не завершено: <b>" + str(prog) + "</b></span>" if prog else ""}</p>')


def summary_html(acc, reps):
    batches = (acc or {}).get("batches", [])
    ids = {b["batch_id"] for b in batches}
    by_num = lambda r: r.get("number", 0)
    mine = sorted([r for r in reps if r.get("batch_id") in ids], key=by_num)
    other = sorted([r for r in reps if r.get("batch_id") not in ids], key=lambda r: (r.get("batch_id", ""), by_num(r)))
    cr = acc.get("created", "")
    title = acc.get("name") or ("Приёмка от " + ".".join(reversed(cr.split("-"))) if cr else "Приёмка: позиции не заданы")
    out = [f"<h1>{e(title)}</h1>",
           f'<div class="mut">Позиций: {len(batches)}'
           f'{" · ожидается ПК: " + str(sum(b.get("count") or 0 for b in batches)) if any(b.get("count") for b in batches) else ""}</div>']
    if len(batches) > 1:
        out.append(_stats(mine))
    for b in batches:
        cur = [r for r in mine if r.get("batch_id") == b["batch_id"]]
        out.append(f"<h2>{e(b.get('name', ''))}</h2>" if len(batches) > 1 else "")
        out.append(f'<div class="mut">{e(" · ".join(v for _, v in spec_lines(b.get("spec") or {})) if not b.get("reqs") else str(len(b["reqs"])) + " требований ТЗ")}'
                   f'{" · ожидается ПК: " + str(b["count"]) if b.get("count") else ""}</div>')
        out.append(_stats(cur))
        out.append(_table(cur))
    if other:
        out.append("<h2>Отчёты без позиции этой приёмки (лежат на флешке)</h2>")
        out.append(_table(other, show_batch=True))
    return _page(title, "".join(out))


def _table(reps, show_batch=False):
    if not reps:
        return '<p class="mut">Пока ни одного ПК.</p>'
    rows = ["<table><tr><th>№</th>" + ("<th>Позиция</th>" if show_batch else "") +
            "<th>ID</th><th>Серийный №</th><th>MAC</th><th>Вердикт</th><th>Замечания</th><th>Дата</th></tr>"]
    for r in reps:
        probs = "; ".join(r.get("problems", [])) or "—"
        rows.append(f'<tr class="r-{r.get("verdict_code", "")}"><td><b>{r.get("number", 0):02d}</b></td>' +
                    (f"<td>{e(r.get('batch_name'))}</td>" if show_batch else "") +
                    f'<td><b>{e(r.get("pc_id") or "")}</b></td>'
                    f'<td><a href="отчёты/{e(base_name(r))}.html">{e(serial_text(r))}</a></td>'
                    f'<td class="st">{e(r.get("mac") or _mac(r))}</td>'
                    f'<td class="st">{ICON.get(r.get("verdict_code"), "…")} {e(r.get("verdict") or "не завершена")}</td>'
                    f'<td>{e(probs)}</td><td class="st">{e(r.get("started", "")[:16])}</td></tr>')
    rows.append("</table>")
    return "".join(rows)


def _mac(r):
    net = [n for n in (r.get("inventory") or {}).get("network", []) if n.get("mac")]
    net.sort(key=lambda n: (bool(n.get("usb")), bool(n.get("wifi"))))
    return net[0]["mac"].upper() if net else ""


def spec_lines(sp):
    out = []
    c = sp.get("cpu") or {}
    if c.get("model"):
        out.append(("Процессор", c["model"] + (f" ({c['cores']} ядер)" if c.get("cores") else "")))
    r = sp.get("ram") or {}
    if r.get("total_gb"):
        out.append(("Память", " ".join(x for x in [f"{r['total_gb']} ГБ", r.get("type", ""),
                                                   f"{r['speed']} МТ/с" if r.get("speed") else "",
                                                   f"{r['modules']} планки" if r.get("modules") else "",
                                                   r.get("vendor", "")] if x)))
    g = sp.get("gpu") or {}
    out.append(("Видеокарта", (g.get("model", "") + (f" {g['vram_gb']} ГБ" if g.get("vram_gb") else "")) or "встроенная"))
    for i, d in enumerate(sp.get("disks") or [], 1):
        out.append((f"Диск {i}", f"{d.get('kind', '')} {d['size_gb']} ГБ {d.get('model', '')}".strip()))
    if (sp.get("board") or {}).get("model"):
        out.append(("Плата", sp["board"]["model"]))
    return out


def _hexdump(hx):
    b = bytes.fromhex(hx or "")
    return "\n".join(f"{i:04x}  " + " ".join(f"{x:02x}" for x in b[i:i + 16]) for i in range(0, len(b), 16))
