#!/usr/bin/env python3
"""registry.json для табло из Google Таблицы «Табло РТС — выгрузка» (вместо registry_export.py с ноутбука).

С 11.12.2026 главный реестр РТС — Google Таблица (закрытая). Отдельная Таблица «Табло РТС — выгрузка»
берёт из него через IMPORTRANGE только то, что и так публикуется на табло:
  лист «Реестр»:     row, A, B, C, D, E, F, G (только SH/… и 11-значные заказы), J, K, P, X, Y, Z, AA (только даты)
  лист «Нормативы»:  row, A, B, C, D, F, G
Комментарии (L), стоимость (H, I), имена и телефоны туда не попадают.

Запуск (GitHub Action или руками):
  python3 tools/registry_from_sheet.py                       # скачать CSV по SHEET_ID и записать registry.json
  python3 tools/registry_from_sheet.py --check               # только отчёт
  python3 tools/registry_from_sheet.py --csv reestr.csv norm.csv [--check|--force]   # из готовых CSV
Логика (нормативы, дубли, проверки, СТОП) — та же, что в registry_export.py: скрипт подаёт ему те же
ячейки, только прочитанные из CSV. Код 2 — СТОП, registry.json не записан. Код 3 — не скачалось
или Таблица отдала ошибки (#REF!, нет доступа): registry.json не трогаем.
"""
import csv, io, os, sys, json, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import registry_export as rx  # noqa: E402

SHEET_ID = os.environ.get('SHEET_ID', '1fO9ofUPCKdCs1MbfHDDUh8y3x4ZR5Af8Ev4SKs5RRVU')
GIDS = {'Реестр': 0, 'Нормативы': 1}
MIN_ROWS = int(os.environ.get("MIN_ROWS", 1000))          # в реестре 2026 уже ~1730 строк; меньше — значит, выгрузка сломалась
ERR = ('#REF!', '#N/A', '#VALUE!', '#NAME?', '#ERROR!', '#DIV/0!', '#NUM!', '#NULL!', 'Loading...', 'Загрузка...')
DROP_MAX = 0.02         # строк стало меньше, чем в прошлом registry.json, больше чем на 2% — СТОП


def fail(msg):
    print('СТОП (выгрузка): ' + msg + '. registry.json не изменён.')
    sys.exit(3)


def fetch(gid):
    url = f'https://docs.google.com/spreadsheets/d/{SHEET_ID}/export?format=csv&gid={gid}'
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'rts-map'}), timeout=60) as r:
            body = r.read().decode('utf-8-sig')
    except Exception as e:  # noqa: BLE001
        fail(f'не скачалось gid={gid}: {e}')
    if body.lstrip().startswith('<'):
        fail(f'gid={gid}: вместо CSV пришла страница (нет доступа по ссылке?)')
    return body


def parse(text, name):
    """CSV с шапкой row,A,B,… → {номер строки исходного листа: {буква: значение}}."""
    rd = list(csv.reader(io.StringIO(text)))
    if not rd or not rd[0] or rd[0][0] != 'row':
        fail(f'лист «{name}»: нет шапки row,A,B,…')
    head = rd[0]
    rows, errs = {}, []
    for line in rd[1:]:
        if not line or not line[0].strip():
            continue
        if line[0].strip() in ERR:
            errs.append(line[0])
            continue
        try:
            n = int(float(line[0].replace(',', '.')))
        except ValueError:
            errs.append(line[0])
            continue
        cells = {}
        for h, v in zip(head[1:], line[1:]):
            v = v.strip()
            if v == '':
                continue
            if v in ERR:
                errs.append(f'{h}{n}={v}')
                continue
            cells[h] = v
        rows[n] = cells
    if errs:
        fail(f'лист «{name}»: ошибки формул ({len(errs)}), например {errs[:3]} — IMPORTRANGE без доступа?')
    return rows


def main(argv):
    if '--csv' in argv:
        i = argv.index('--csv')
        texts = [Path(argv[i + 1]).read_text('utf-8-sig'), Path(argv[i + 2]).read_text('utf-8-sig')]
        rest = argv[:i] + argv[i + 3:]
    else:
        texts = [fetch(GIDS['Реестр']), fetch(GIDS['Нормативы'])]
        rest = argv
    data = {'Реестр': parse(texts[0], 'Реестр'), 'Нормативы': parse(texts[1], 'Нормативы')}
    filled = sum(1 for c in data['Реестр'].values() if c.get('A'))
    if filled < MIN_ROWS:
        fail(f'в листе «Реестр» только {filled} строк с датой сдачи (ждём ≥ {MIN_ROWS})')
    out = ROOT / 'registry.json'
    old = json.loads(out.read_text('utf-8')) if out.exists() else None
    rx.read_sheets = lambda path, names: {k: data[k] for k in names}
    try:
        rx.main(['google-sheet'] + rest)
    except SystemExit as e:
        if e.code not in (None, 0):
            raise
    if '--check' in rest or not out.exists():
        return
    j = json.loads(out.read_text('utf-8'))
    if old and old.get('rows'):
        n0, n1 = len(old['rows']), len(j['rows'])
        if n1 < n0 * (1 - DROP_MAX) and '--force' not in rest:
            out.write_text(json.dumps(old, ensure_ascii=False, separators=(',', ':')), 'utf-8')
            fail(f'строк стало {n1}, было {n0} — выгрузка неполная? Записать всё равно: --force')
        if j['rows'] == old['rows']:
            out.write_text(json.dumps(old, ensure_ascii=False, separators=(',', ':')), 'utf-8')
            print('данные не изменились, registry.json оставлен прежним')
            return
    j['src'] = ('Google Таблица «Реестр РТС 2026» через «Табло РТС — выгрузка»: лист «Реестр» A–G '
                '(номера SH и заказов), J, K, X–AA (даты) и лист «Нормативы» C,D,F,G')
    out.write_text(json.dumps(j, ensure_ascii=False, separators=(',', ':')), 'utf-8')


if __name__ == '__main__':
    main(sys.argv[1:])
