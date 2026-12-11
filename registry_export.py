#!/usr/bin/env python3
"""Выгрузка истории из реестра РТС в registry.json для табло rts-map.

С 11.12.2026 реестр — Google Таблица: registry.json пишет GitHub Action (.github/workflows/registry.yml)
через tools/registry_from_sheet.py, который использует логику этого файла. Запуск с xlsx — только запасной.

Запуск на компьютере, где есть реестр (облако только читается, файл скачивается заранее):
  cloud_dav.py get "/Авиа ЖД/РТС/Реестр РТС 2026.xlsx" reestr.xlsx
  python registry_export.py reestr.xlsx            # пишет registry.json рядом со скриптом
  python registry_export.py reestr.xlsx --check    # только отчёт, без записи
  python registry_export.py reestr.xlsx --force    # записать, даже если норматив не сошёлся с P

Страница публичная. В registry.json попадают ТОЛЬКО: дата сдачи (A), откуда (B), куда (C),
накладная РТС (D), места (E), вес (F), номера отгрузок SH и заказов из G (только сами номера,
текст ячейки не выводится; публиковать разрешил Миша 11.12.2026), приезд вагона (J), забор (K),
план РТС: поезд (X), отправка (Y), прибытие (Z), дата сообщения из AA (без имён), нормативы
в пути и забора. Комментарии (L), стоимость, имена и телефоны не выводятся.

Норматив: лист «Нормативы», столбец G действует для сдач с даты в F, иначе столбец C.
Строка норматива ищется по паре «откуда/куда» в первых столбцах листа. Для сверки читается
и посчитанное реестром значение P: расхождения печатаются в отчёт, на странице показывается
норматив с листа «Нормативы».
Только стандартная библиотека Python 3.8+ (xlsx читается как zip/XML, файл не меняется).
"""
import sys, re, json, zipfile, datetime as dt
import xml.etree.ElementTree as ET
from pathlib import Path

NS = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main',
      'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
      'p': 'http://schemas.openxmlformats.org/package/2006/relationships'}
DIR = Path(__file__).resolve().parent
EPOCH = dt.date(1899, 12, 30)


def col_idx(ref):
    n = 0
    for ch in re.match(r'[A-Z]+', ref).group():
        n = n * 26 + ord(ch) - 64
    return n


def read_sheets(path, names):
    """{имя листа: {номер строки: {буква столбца: значение}}} для нужных листов."""
    z = zipfile.ZipFile(path)
    ss = []
    if 'xl/sharedStrings.xml' in z.namelist():
        for si in ET.fromstring(z.read('xl/sharedStrings.xml')).findall('m:si', NS):
            ss.append(''.join(t.text or '' for t in si.iter('{%s}t' % NS['m'])))
    wb = ET.fromstring(z.read('xl/workbook.xml'))
    rels = {r.get('Id'): r.get('Target') for r in ET.fromstring(z.read('xl/_rels/workbook.xml.rels')).findall('p:Relationship', NS)}
    out = {}
    for sh in wb.find('m:sheets', NS):
        name = sh.get('name')
        if name not in names:
            continue
        target = rels[sh.get('{%s}id' % NS['r'])].lstrip('/')
        target = target if target.startswith('xl/') else 'xl/' + target
        rows = {}
        for row in ET.fromstring(z.read(target)).iter('{%s}row' % NS['m']):
            cells = {}
            for c in row.findall('m:c', NS):
                ref, t = c.get('r'), c.get('t')
                v = c.find('m:v', NS)
                if t == 'inlineStr':
                    val = ''.join(x.text or '' for x in c.iter('{%s}t' % NS['m']))
                elif v is None:
                    continue
                elif t == 's':
                    val = ss[int(v.text)]
                elif t in ('str', 'e'):
                    val = v.text
                elif t == 'b':
                    val = v.text == '1'
                else:
                    try:
                        val = float(v.text)
                    except (TypeError, ValueError):
                        val = v.text
                cells[re.match(r'[A-Z]+', ref).group()] = val
            rows[int(row.get('r'))] = cells
        out[name] = rows
    missing = set(names) - set(out)
    if missing:
        sys.exit(f'ОШИБКА: в файле нет листов: {", ".join(missing)}')
    return out


def as_date(v):
    """Дата из ячейки: число Excel, ISO или ДД.ММ.ГГГГ. Иначе None."""
    if isinstance(v, float) and 30000 < v < 80000:
        return EPOCH + dt.timedelta(days=int(v))
    if isinstance(v, str):
        s = v.strip()
        m = re.fullmatch(r'(\d{1,2})[./](\d{1,2})[./](\d{2,4})(?:\s.*)?', s)
        if m:
            d, mo, y = map(int, m.groups())
            try:
                return dt.date(y + 2000 if y < 100 else y, mo, d)
            except ValueError:
                return None
        m = re.fullmatch(r'(\d{4})-(\d{2})-(\d{2}).*', s)
        if m:
            try:
                return dt.date(*map(int, m.groups()))
            except ValueError:
                return None
    return None


def as_num(v):
    if isinstance(v, float):
        return v
    if isinstance(v, str):
        try:
            return float(v.replace(',', '.').strip())
        except ValueError:
            return None
    return None


def city(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip().lower().replace('ё', 'е')


def load_norms(rows):
    """Строки листа «Нормативы»: (текст первых столбцов, C, F, G)."""
    norms = []
    for r, c in sorted(rows.items()):
        base = as_num(c.get('C'))
        if base is None:
            continue
        keys = [city(c.get(k)) for k in ('A', 'B') if isinstance(c.get(k), str) and c.get(k).strip()]
        if not keys:
            continue
        norms.append({'row': r, 'keys': keys, 'C': base, 'D': as_num(c.get('D')), 'F': as_date(c.get('F')), 'G': as_num(c.get('G'))})
    return norms


def find_norm(norms, frm, to):
    f, t = city(frm), city(to)
    hits = []
    for n in norms:
        k = n['keys']
        if len(k) >= 2 and k[0] == f and k[1] == t:
            hits.append(n)
        elif len(k) == 1 and f in k[0] and t in k[0] and k[0].find(f) < k[0].find(t):
            hits.append(n)                                  # «Алматы → Актау» одной ячейкой
    return hits[0] if len(hits) == 1 else None


SH_RE = re.compile(r'SH\s*/\s*[A-Z]{2,5}\d*\s*/\s*\d+', re.I)
ORD_RE = re.compile(r'(?<!\d)1\d{10}(?!\d)')


def orders(g):
    """Из ячейки G только номера: SH/XXX/NNN и 11-значные заказы СДЭК. Текст не выводится."""
    if g is None:
        return [], []
    s = str(int(g)) if isinstance(g, float) else str(g)
    sh = list(dict.fromkeys(re.sub(r'\s+', '', x).upper() for x in SH_RE.findall(s)))
    od = list(dict.fromkeys(ORD_RE.findall(SH_RE.sub(' ', s))))
    return sh, od


def plan_src(v):
    """Из AA только даты сообщений («РТС, сообщение 10.12.2026»), имена не выводятся."""
    if not v:
        return None
    ds = list(dict.fromkeys(re.findall(r'\d{2}\.\d{2}\.\d{4}', str(v))))
    return 'сообщение РТС ' + ', '.join(ds) if ds else 'РТС'


def main(argv):
    if not argv or argv[0].startswith('--'):
        sys.exit(__doc__)
    check = '--check' in argv
    sh = read_sheets(argv[0], ['Реестр', 'Нормативы'])
    norms = load_norms(sh['Нормативы'])
    bad_k = []
    out, no_norm, diff_p, bad_j, skipped, no_awb, early, seen, dups = [], [], [], [], [], [], [], {}, []
    first = True
    for r, c in sorted(sh['Реестр'].items()):
        a = as_date(c.get('A'))
        if not a or not c.get('B') or not c.get('C'):
            if not first and any(c.get(k) not in (None, '') for k in 'ABCD'):
                skipped.append(r)                           # не заголовок: данные есть, но строка неполная
            if a:
                first = False
            continue
        first = False
        awb = c.get('D')
        awb = str(int(awb)) if isinstance(awb, float) else (str(awb).strip() if awb is not None else '')
        if not awb:
            no_awb.append(r)
        if (awb, a) in seen:
            dups.append(f'{awb} от {a:%d.%m} (строки {seen[(awb, a)]} и {r})')
            continue                                        # дубль накладной+даты не считаем дважды
        seen[(awb, a)] = r
        j = as_date(c.get('J'))
        if j and j < a:
            early.append(f'строка {r}: накладная {awb}, сдача {a:%d.%m}, приезд {j:%d.%m}')
        if c.get('J') not in (None, '') and not j:
            bad_j.append(r)                                 # в J не дата: на странице как «не внесён»
        n = find_norm(norms, c['B'], c['C'])
        if n:
            use_g = n['F'] and n['G'] is not None and a >= n['F']
            norm, src = (n['G'], f'Нормативы G{n["row"]} (с {n["F"]:%d.%m.%Y})') if use_g else (n['C'], f'Нормативы C{n["row"]}')
        else:
            norm, src = None, None
            no_norm.append(f'{r}: {c["B"]} → {c["C"]}')
        p = as_num(c.get('P'))
        if norm is not None and p is not None and abs(norm - p) > 0.01:
            diff_p.append(f'строка {r} ({c["B"]} → {c["C"]}, сдача {a:%d.%m}): Нормативы {norm:g}, P {p:g}')
        k = as_date(c.get('K'))
        if c.get('K') not in (None, '') and not k:
            bad_k.append(r)
        if k and k < a:
            early.append(f'строка {r}: накладная {awb}, сдача {a:%d.%m}, забор {k:%d.%m}')
        sh_l, od_l = orders(c.get('G'))
        y, z = as_date(c.get('Y')), as_date(c.get('Z'))
        x = str(c.get('X') or '').strip()
        if x == 'Поезд РТС (план)':
            continue
        out.append({'row': r, 'hand': a.isoformat(), 'from': str(c['B']).strip(), 'to': str(c['C']).strip(),
                    'awb': awb, 'arr': j.isoformat() if j else None, 'pick': k.isoformat() if k else None,
                    'places': as_num(c.get('E')), 'kg': as_num(c.get('F')), 'sh': sh_l, 'orders': od_l,
                    'train': re.sub(r'\s+', ' ', x) or None, 'dep': y.isoformat() if y else None,
                    'plan': z.isoformat() if z else None, 'plan_src': plan_src(c.get('AA')) if (x or y or z) else None,
                    'norm': norm, 'norm_pick': (n['D'] if n and n['D'] is not None else 1.0) if n else None,
                    'norm_src': src, 'p': p})

    print(f'Строк реестра: {len(out)}, с датой приезда: {sum(1 for x in out if x["arr"])}')
    by_m = {}
    for x in out:
        m = x['hand'][:7]
        by_m.setdefault(m, [0, 0])
        by_m[m][0] += 1
        by_m[m][1] += x['arr'] is None
    for m, (n, e) in sorted(by_m.items()):
        print(f'  сдача {m}: {n} накладных, приезд не внесён {e}')
    if no_norm:
        print(f'! Норматив не найден на листе «Нормативы» ({len(no_norm)}): ' + '; '.join(no_norm[:10]))
    if diff_p:
        print(f'! РАСХОЖДЕНИЕ норматива с P ({len(diff_p)}):')
        for s in diff_p[:20]:
            print('   ' + s)
    if bad_j:
        print(f'! В J не дата, строки: {bad_j[:20]}')
    if bad_k:
        print(f'! В K не дата, строки: {bad_k[:20]}')
    print(f'С SH/заказами: {sum(1 for x in out if x["sh"] or x["orders"])}, с планом РТС (Z): {sum(1 for x in out if x["plan"])}, с забором (K): {sum(1 for x in out if x["pick"])}')
    if skipped:
        print(f'! Строки пропущены (нет даты сдачи в A, откуда или куда): {skipped[:20]}')
    if no_awb:
        print(f'! Без накладной в D, строки: {no_awb[:20]}')
    if dups:
        print(f'! Дубли накладная+дата, взята первая: ' + '; '.join(dups[:10]))
    if early:
        print(f'! Приезд раньше сдачи (на странице — «ошибка дат»): ' + '; '.join(early[:10]))
    have_p = sum(1 for x in out if x['p'] is not None)
    if not have_p:
        print('! В P нет посчитанных значений (файл сохранён не в Excel?): норматив не с чем сверить')
    stop = []
    if diff_p:
        stop.append(f'норматив не сошёлся с P в {len(diff_p)} строках — проверьте разметку листа «Нормативы» (ждём A откуда, B куда, C, F, G)')
    if len(no_norm) > 0.05 * max(len(out), 1):
        stop.append(f'норматив не найден у {len(no_norm)} из {len(out)} строк')
    if stop and '--force' not in argv:
        print('СТОП, registry.json не записан: ' + '; '.join(stop) + '. Записать всё равно: --force')
        sys.exit(2)
    if check:
        print('--check: registry.json не записан')
        return
    data = {'made': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%MZ'),
            'src': 'Реестр РТС 2026.xlsx, лист «Реестр» A–G (номера SH и заказов), J, K, X–AA (даты) и лист «Нормативы» C,D,F,G',
            'rows': out}
    (DIR / 'registry.json').write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')), 'utf-8')
    print('registry.json записан')


if __name__ == '__main__':
    main(sys.argv[1:])
