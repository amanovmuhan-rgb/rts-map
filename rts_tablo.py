#!/usr/bin/env python3
"""Обновление табло «Груз СДЭК на поездах РТС» (data.json) по онлайн-табло КТЖ.

Запуск:
  python3 rts_tablo.py                      обновить опоздания и позиции поездов
  python3 rts_tablo.py --add "2026-12-11;Алматы → Актау;50170;77-78"
                                            добавить вагон из сводки РТС (дата;направление;вагон;поезда РТС)
  python3 rts_tablo.py --link 50170 <id рейса> <станция выгрузки>
                                            привязать вагон к рейсу из списка «кандидаты»
  python3 rts_tablo.py --check              только показать, ничего не записывать

Что делает сам: по каждому вагону с привязанным поездом берёт рейс с tablo-railways.kz,
пишет последнюю пройденную станцию, опоздание, состояние, GPS. Для вагонов без поезда
печатает кандидатов, но сам не привязывает: какой поезд, подтверждает РТС.
Только стандартная библиотека Python 3.8+.
"""
import json, sys, re, datetime as dt, urllib.request, urllib.parse
from pathlib import Path

API = 'https://tablo-railways.kz/api/'
DIR = Path(__file__).resolve().parent
T0 = dt.datetime(2026, 12, 1)          # точка отсчёта минут, Алматы (GMT+5), как в index.html
ALIAS = {'Актау': ['Мангыстау'], 'Алматы': ['Алматы 1', 'Алматы 2'], 'Астана': ['Астана-1', 'Нурлы жол'],
         'Актобе': ['Актобе'], 'Петропавловск': ['Петропавловск'], 'Атырау': ['Атырау'], 'Уральск': ['Уральск']}


def get(path, **params):
    url = API + path + ('?' + urllib.parse.urlencode(params) if params else '')
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.load(r)


def mins(s, gmt='GMT+5'):
    """ISO-время станции -> минуты от T0 по времени Алматы."""
    if not s:
        return None
    off = int(gmt[3:] or 0) if gmt and gmt.startswith('GMT') else 5
    t = dt.datetime.fromisoformat(s[:19])
    return int((t - T0).total_seconds() // 60) + (5 - off) * 60


def alm_now():
    return dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=5)


def norm(code):
    return code.lstrip('0') or '0'


class Tablo:
    def __init__(self):
        self.st = {s['title']: s['id'] for s in get('stations2')['content']}
        self.cache = {}

    def trips_at(self, name):
        if name not in self.cache:
            sid = self.st.get(name)
            try:
                self.cache[name] = get('trips-new', stId=sid) if sid else []
            except Exception as e:
                print(f'  ! станция {name}: {e}')
                self.cache[name] = []
        return self.cache[name]


def key_of(t):
    return f"{t['code']}|{t['startStation']} — {t['finishStation']}"


def ensure_route(B, trip):
    """Добавить в base.json маршрут и станции, если такого поезда там ещё нет."""
    k = key_of(trip)
    if k in B['routes']:
        return False
    idx = {s[0]: i for i, s in enumerate(B['S'])}
    st = trip['stations']
    s0 = mins(st[0].get('departurePlan'), st[0].get('gmt'))
    seq = []
    for s in st:
        if s.get('latitude') is None:
            continue                      # без координат станцию не рисуем, как в старых маршрутах
        if s['name'] not in idx:
            B['S'].append([s['name'], round(s['latitude'], 2), round(s['longitude'], 2)])
            idx[s['name']] = len(B['S']) - 1
        a = mins(s.get('arrivePlan'), s.get('gmt'))
        d = mins(s.get('departurePlan'), s.get('gmt'))
        seq.append([idx[s['name']], None if a is None else a - s0, None if d is None else d - s0])
    edges = {tuple(sorted(e)) for e in B['E']}
    for x, y in zip(seq, seq[1:]):
        edges.add(tuple(sorted((x[0], y[0]))))
    B['E'] = [list(e) for e in sorted(edges)]
    B['routes'][k] = [trip['code'], f"{trip['startStation']} — {trip['finishStation']}", [], seq]
    return True


def trip_row(B, trip, tracker):
    """Строка trips для data.json по ответу /api/trip-new."""
    idx = {s[0]: i for i, s in enumerate(B['S'])}
    st = trip['stations']
    start = mins(st[0].get('departurePlan'), st[0].get('gmt'))
    last, delay = -1, 0
    for s in st:
        if s.get('state') == 'traversed':   # у конечной бывает arriveFact = прогноз, state=following
            if s['name'] in idx:
                last = idx[s['name']]
                delay = s.get('delayDeparture') if s.get('departureFact') else s.get('delay')
                delay = delay or 0
    gps = None
    if tracker:
        try:
            c = get('track', id=trip['id'])['content']['features'][-1]['geometry']['coordinates'][-1]
            gps = [round(c[0], 3), round(c[1], 3)]
        except Exception:
            pass
    return {'k': key_of(trip), 'start': start, 'st': trip['state'], 'last': last, 'delay': delay,
            'gps': gps, 'at': alm_now().strftime('%m-%dT%H:%M'), 'trk': int(bool(tracker)), 'id': trip['id']}


def find_trip(tb, B, k, start, now_m, extra=()):
    """Найти рейс по ключу маршрута и минуте отправления.
    Табло станции отдаёт лишь ближайшие поезда, поэтому смотрим станции,
    к которым поезд подходит сейчас по графику, затем конец, начало и выгрузку."""
    code, title = k.split('|', 1)
    a, b = title.split(' — ')
    names = []
    route = B['routes'].get(k)
    if route:
        ahead = [B['S'][x[0]][0] for x in route[3] if (x[1] if x[1] is not None else x[2]) + start >= now_m - 60]
        names += [n for n in ahead if n in tb.st][:4]
    names += [b, a, *extra]
    for name in dict.fromkeys(names):
        for t in tb.trips_at(name):
            if key_of(t) == k and mins(t['startDt'], t.get('startGmt')) == start:
                return t
    return None


def candidates(tb, w):
    codes = {norm(c) for c in re.findall(r'\d+', w.get('rts') or '')}
    if not codes:
        return []
    cities = [c.strip() for c in re.split(r'→|–|—|\+|-', w['dir']) if c.strip()]
    names = [n for c in cities for n in ALIAS.get(c, [c])]
    day = dt.date.fromisoformat(w['date'])
    seen, out = set(), []
    for n in names:
        for t in tb.trips_at(n):
            d0 = dt.date.fromisoformat(t['startDt'][:10])
            if norm(t['code']) in codes and -1 <= (d0 - day).days <= 1 and t['id'] not in seen:
                seen.add(t['id'])
                out.append(t)
    return out


def main(argv):
    check = '--check' in argv
    D = json.loads((DIR / 'data.json').read_text('utf-8'))
    B = json.loads((DIR / 'base.json').read_text('utf-8'))
    base_changed = False

    if '--add' in argv:
        date, d, wagon, rts = argv[argv.index('--add') + 1].split(';')
        D['wagons'].append({'date': date.strip(), 'dir': d.strip(), 'wagon': wagon.strip(), 'rts': rts.strip(),
                            'k': None, 'start': None, 'stop': None, 'status': 'по сводке РТС',
                            'flag': 'уточняется', 'note': '', 'awb': None, 'plan_arr': None})
        print(f'+ вагон {wagon.strip()} добавлен')

    tb = Tablo()

    if '--link' in argv:
        i = argv.index('--link')
        wagon, tid, stop = argv[i + 1], argv[i + 2], argv[i + 3]
        trip = get('trip-new', id=tid)
        base_changed |= ensure_route(B, trip)
        for w in D['wagons']:
            if w['wagon'] == wagon:
                w['k'], w['start'], w['stop'] = key_of(trip), mins(trip['stations'][0]['departurePlan'], trip['stations'][0].get('gmt')), stop
                print(f"= вагон {wagon} -> {w['k']}, отправление {trip['startDt'][:16]}, выгрузка {stop}")

    old = {(t['k'], t['start']): t for t in D['trips']}
    new, fail, notes = [], 0, []
    need = []
    for w in D['wagons']:
        if w.get('k') and w.get('start') is not None and (w['k'], w['start']) not in need:
            need.append((w['k'], w['start']))
    now_m = mins(alm_now().strftime('%Y-%m-%dT%H:%M:%S'))
    for k, start in need:
        o = old.get((k, start), {})
        stop = next((w['stop'] for w in D['wagons'] if w.get('k') == k and w.get('start') == start), None)
        try:
            tid = o.get('id') or (find_trip(tb, B, k, start, now_m, [stop] if stop else []) or {}).get('id')
            if not tid:
                raise LookupError('рейс не найден на табло')
            trip = get('trip-new', id=tid)
            base_changed |= ensure_route(B, trip)
            row = trip_row(B, trip, trip.get('trackerExists'))
            new.append(row)
            print(f"  {k} {trip['startDt'][:16]}: {row['st']}, опоздание {row['delay']} мин")
        except Exception as e:
            route = B['routes'].get(k)
            end = start + (route[3][-1][1] or 0) if route else None
            if o:
                new.append(o)                 # оставляем прежние данные
            if end is not None and end < now_m:
                print(f'  {k} старт {start}: по графику уже прибыл, табло его не отдаёт — данные оставлены прежние')
            else:
                fail += 1
                notes.append(f'{k}: {e}')
                print(f'  ! {k} старт {start}: {e}')

    print('\nВагоны без поезда (привязать: --link ВАГОН ID СТАНЦИЯ_ВЫГРУЗКИ):')
    for w in D['wagons']:
        if not w.get('k') and not w.get('plan_arr'):
            c = candidates(tb, w)
            print(f"  {w['wagon']} {w['date']} {w['dir']} (РТС: {w['rts']}): " + ('на ближайших отправлениях табло кандидатов нет' if not c else ''))
            for t in c:
                print(f"     {t['id']}  {t['code']} {t['startStation']} → {t['finishStation']}, отпр. {t['startDt'][:16]}, {t['state']}")

    D['trips'], D['fail'], D['notes'] = new, fail, notes
    D['made'] = dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%MZ')
    print(f'\nРейсов в табло: {len(new)}, не найдено в пути: {fail}')
    if check:
        print('--check: файлы не записаны')
        return
    (DIR / 'data.json').write_text(json.dumps(D, ensure_ascii=False, indent=0), 'utf-8')
    if base_changed:
        (DIR / 'base.json').write_text(json.dumps(B, ensure_ascii=False, separators=(',', ':')), 'utf-8')
        print('base.json: добавлен новый маршрут')
    print('data.json записан')


if __name__ == '__main__':
    main(sys.argv[1:])
