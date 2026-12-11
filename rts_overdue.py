#!/usr/bin/env python3
"""Сводка просрочек РТС для группы «СДЭК ЦА | РТС ЖД» из registry.json (+ arrivals.json).

  python rts_overdue.py                 # сводка на сегодня (Алматы)
  python rts_overdue.py --today 2026-12-14
  python rts_overdue.py --days 14       # окно по дате сдачи (по умолчанию 14)

Правила те же, что на табло (index.html):
  срок = план РТС (Z), если есть, иначе дата сдачи + норматив (лист «Нормативы»);
  факт = приезд вагона (J), иначе приёмка на складе получателя в ЭК5 (arrivals.json, только уверенные);
  «задерживается» = срок прошёл не больше 7 дней назад, факта и забора нет; сданные до 07.12.2026
  без отметок и просроченные больше 7 дней — «нет отметки», в сводку задержек не идут (данные с 07.12).
Скрипт только печатает текст, ничего не отправляет. В группу — только после «ок» Миши.
Только стандартная библиотека.
"""
import sys, json, math, datetime as dt
from pathlib import Path

DIR = Path(__file__).resolve().parent
DATA_FROM = dt.date(2026, 12, 7)


def d(s):
    return dt.date.fromisoformat(s[:10]) if s else None


def dm(x):
    return f'{x:%d.%m}' if x else '—'


def dn(n):
    n = abs(n)
    return 'день' if n % 10 == 1 and n % 100 != 11 else 'дня' if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else 'дней'


def main(argv):
    today = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=5)).date()
    days = 14
    if '--today' in argv:
        today = dt.date.fromisoformat(argv[argv.index('--today') + 1])
    if '--days' in argv:
        days = int(argv[argv.index('--days') + 1])
    G = json.loads((DIR / 'registry.json').read_text('utf-8'))
    ap = DIR / 'arrivals.json'
    AR = json.loads(ap.read_text('utf-8'))['rows'] if ap.exists() else {}
    late, noplan, done = [], [], []
    for r in G['rows']:
        h = d(r['hand'])
        if (today - h).days > days or h > today:
            continue
        ek = AR.get(f"{r['awb']}|{r['hand']}")
        ek_ok = bool(ek) and (ek['sh'] or ek['n'] >= 3 or (ek.get('tot') and ek['n'] / ek['tot'] >= 0.5))
        fact = d(r['arr']) or (d(ek['t']) if ek_ok else None)
        pick = d(r.get('pick'))
        nexp = h + dt.timedelta(days=math.ceil(r['norm'])) if r.get('norm') is not None else None
        pexp = d(r.get('plan'))
        exp = pexp or nexp
        direc = f"{r['from'].strip().title()} → {r['to'].strip().title()}"
        npk = math.ceil(r['norm_pick']) if r.get('norm_pick') is not None else 1
        if (fact and fact < h) or (pick and pick < h):
            continue                                    # ошибка дат в реестре: не считаем
        if fact or pick:
            if fact:
                f, kind, extra = (fact, 'приезд', 0) if r['arr'] else (fact, 'приёмка на складе ЭК5', npk)
            else:                                   # только забор: сравниваем со сроком + норматив забора
                f, kind, extra = pick, 'забор офисом', npk
            done.append((direc, r['awb'], h, f, (f - nexp).days - extra if nexp else None,
                         (f - pexp).days - extra if pexp else None, kind))
            continue
        if not pexp and h >= DATA_FROM:
            noplan.append((direc, r['awb'], h))
        if r.get('dep') and d(r['dep']) > today:
            continue                                    # ждёт отправки
        if exp and today > exp and h >= DATA_FROM and (today - exp).days <= 7:
            late.append((direc, r['awb'], h, exp, (today - exp).days, 'план РТС' if pexp else 'норматив'))
    out = [f'сводка РТС на {today:%d.%m.%Y}, сдачи за {days} дн. (данные с 07.12)']
    if late:
        out.append(f'\nзадерживаются ({len(late)}): срок прошёл, приезда нет')
        for dr, a, h, e, n, src in sorted(late, key=lambda x: -x[4]):
            out.append(f'- {dr}, накл. {a} от {dm(h)}: срок {dm(e)} ({src}), +{n} {dn(n)}')
    else:
        out.append('\nзадержек нет')
    if noplan:
        out.append(f'\nнет плана прибытия от РТС ({len(noplan)}):')
        by = {}
        for dr, a, h in noplan:
            by.setdefault(dr, []).append(f'{a} от {dm(h)}')
        for dr, l in sorted(by.items()):
            out.append(f'- {dr}: ' + ', '.join(l))
    if done:
        lt = [x for x in done if (x[5] if x[5] is not None else x[4] or 0) > 0]
        out.append(f'\nприехали за период: {len(done)}, из них позже срока {len(lt)}')
        for dr, a, h, f, ln, lp, kind in lt:
            ref = f'плана РТС на {lp} {dn(lp)}' if lp is not None else f'норматива на {ln} {dn(ln)}'
            out.append(f'- {dr}, накл. {a} от {dm(h)}: {kind} {dm(f)}, позже {ref}' + (' (с учётом дня на забор)' if kind != 'приезд' else ''))
    print('\n'.join(out))


if __name__ == '__main__':
    main(sys.argv[1:])
