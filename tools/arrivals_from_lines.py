#!/usr/bin/env python3
"""Строки из tools/superset_arrivals.js → arrivals.json в корне репозитория.

  python tools/arrivals_from_lines.py lines.txt 2026-12-14T03:50Z

Формат строки: awb|hand;ГГГГ-ММ-ДДTчч:мм;офис;n;found;tot;sh(0/1);days
"""
import sys, json
from pathlib import Path

rows = {}
for l in Path(sys.argv[1]).read_text('utf-8').splitlines():
    l = l.strip()
    if not l:
        continue
    k, t, of, n, f, tot, sh, days = l.split(';')
    if len(t) == 11:                                    # старый формат ММ-ДДTчч:мм
        t = k.split('|')[1][:5] + t
    rows[k] = {'t': t, 'of': of, 'n': int(n), 'found': int(f), 'tot': int(tot) or None, 'sh': sh == '1', 'days': int(days)}
d = {'made': sys.argv[2],
     'src': 'Superset датасет 2141 (f_warehouse_intime_distributed): income_datetime (время Алматы) на складе офиса в городе назначения, '
            'по номерам заказов и SH из реестра РТС. t — первая приёмка в день, когда принято больше всего заказов накладной; '
            'n — заказов в этот день; found — всего принято; tot — заказов в реестре; sh — совпал входящий SH.',
     'rows': rows}
out = Path(__file__).resolve().parent.parent / 'arrivals.json'
out.write_text(json.dumps(d, ensure_ascii=False, separators=(',', ':')), 'utf-8')
print(f'arrivals.json: {len(rows)} накладных')
