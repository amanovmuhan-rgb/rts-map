#!/usr/bin/env python3
"""Обновление табло «Груз СДЭК на поездах РТС» (data.json) по онлайн-табло КТЖ.

Запуск:
  python3 rts_tablo.py                      обновить опоздания и позиции поездов
  python3 rts_tablo.py --add "2026-12-11;Алматы → Актау;50170;77-78"
                                            добавить вагон из сводки РТС (дата;направление;вагон;поезда РТС)
  python3 rts_tablo.py --link 50170 <id рейса> <станция выгрузки>
                                            привязать вагон к рейсу из списка «кандидаты»
  python3 rts_tablo.py --awb 50170 005962,005963 [2026-12-11]
                                            какие накладные РТС едут в вагоне (для истории)
  python3 rts_tablo.py --check              только показать, ничего не записывать

Что делает сам: по каждому вагону с привязанным поездом берёт рейс с tablo-railways.kz,
пишет последнюю пройденную станцию, опоздание, состояние, GPS. Для вагонов без поезда
печатает кандидатов, но сам не привязывает: какой поезд, подтверждает РТС.

Время: берётся как его пишет табло, без поправки на часовой пояс станции (так собран
base.json; у поездов из России пометки gmt в API противоречивы).
Только стандартная библиотека Python 3.8+.
"""
import json, sys, re, datetime as dt, urllib.request, urllib.parse
from pathlib import Path

API = 'https://tablo-railways.kz/api/'
DIR = Path(__file__).resolve().parent
T0 = dt.datetime(2026, 12, 1)          # точка отсчёта минут, как в index.html
ALIAS = {'Актау': ['Мангыстау'], 'Алматы': ['Алматы 1', 'Алматы 2'], 'Астана': ['Астана-1', 'Нурлы жол']}


def get(path, **params):
    url = API + path + ('?' + urllib.parse.urlencode(params) if params else '')
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.load(r)


def mins(s):
    """ISO-время табло -> минуты от T0 (без поправки на gmt, как в base.json)."""
    if not s:
        return None
    return int((dt.datetime.fromisoformat(s[:19]) - T0).total_seconds() // 60)


def alm_now():
    return dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=5)


def now_min():
    return mins(alm_now().strftime('%Y-%m-%dT%H:%M:%S'))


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


def start_of(trip):
    return mins(trip['stations'][0].get('departurePlan') or trip['startDt'])


def build_seq(B, trip, add):
    """seq маршрута по ответу trip-new. add=True: недостающие станции добавить в S."""
    idx = {s[0]: i for i, s in enumerate(B['S'])}
    st = trip['stations']
    s0 = start_of(trip)
    seq = []
    for s in st:
        if s.get('latitude') is None:
            continue                      # без координат станцию не рисуем, как в старых маршрутах
        if s['name'] not in idx:
            if not add:
                continue
            B['S'].append([s['name'], round(s['latitude'], 2), round(s['longitude'], 2)])
            idx[s['name']] = len(B['S']) - 1
        a, d = mins(s.get('arrivePlan')), mins(s.get('departurePlan'))
        seq.append([idx[s['name']], None if a is None else a - s0, None if d is None else d - s0])
    return seq


def ensure_route(B, trip, notes):
    """Добавить маршрут в base.json, если его нет; если есть и график КТЖ изменился — предупредить."""
    k = key_of(trip)
    if k in B['routes']:
        if build_seq(B, trip, add=False) != B['routes'][k][3]:
            msg = f'{k}: график на табло отличается от base.json (смена расписания?) — проверить маршрут'
            if msg not in notes:
                notes.append(msg)
                print('  ! ' + msg)
        return False
    seq = build_seq(B, trip, add=True)
    times = [x for p in seq for x in p[1:] if x is not None]
    if times != sorted(times):
        raise ValueError(f'{k}: время в графике идёт назад, маршрут не добавлен')
    edges = {tuple(sorted(e)) for e in B['E']}
    for x, y in zip(seq, seq[1:]):
        edges.add(tuple(sorted((x[0], y[0]))))
    B['E'] = [list(e) for e in sorted(edges)]
    B['routes'][k] = [trip['code'], f"{trip['startStation']} — {trip['finishStation']}", [], seq]
    return True


def station_delay(s):
    """Опоздание, которое страница прибавит к отправлению со станции.
    delayDeparture у табло бывает мусорным (отправление не зафиксировано, факт = прибытию,
    сильный минус), поэтому: нет отправления или оно совпало с прибытием -> опоздание прибытия;
    иначе отправление, но не раньше, чем позволяет прибытие с опережением."""
    arr = s.get('delay') or 0
    if not s.get('departureFact'):
        return arr
    if s.get('arriveFact'):
        a = dt.datetime.fromisoformat(s['arriveFact'][:19])
        d = dt.datetime.fromisoformat(s['departureFact'][:19])
        if (d - a).total_seconds() < 60:
            return arr
    return max(s.get('delayDeparture') or 0, min(arr, 0))


def trip_row(B, trip):
    """Строка trips для data.json по ответу /api/trip-new."""
    k = key_of(trip)
    idx = {B['S'][p[0]][0]: p[0] for p in B['routes'][k][3]}   # только станции этого маршрута
    last, delay = -1, 0
    for s in trip['stations']:
        if s.get('state') == 'traversed' and (s.get('arriveFact') or s.get('departureFact')) and s['name'] in idx:
            last, delay = idx[s['name']], station_delay(s)
    gps = None
    if trip.get('trackerExists'):
        try:
            c = get('track', id=trip['id'])['content']['features'][-1]['geometry']['coordinates'][-1]
            gps = [round(c[0], 3), round(c[1], 3)]
        except Exception:
            pass
    return {'k': k, 'start': start_of(trip), 'st': trip['state'], 'last': last, 'delay': delay,
            'gps': gps, 'at': alm_now().strftime('%m-%dT%H:%M'), 'trk': int(bool(trip.get('trackerExists'))),
            'id': trip['id']}


def find_trip(tb, B, k, start, now_m, extra=()):
    """Найти рейс по ключу маршрута и минуте отправления.
    Табло станции отдаёт лишь ближайшие поезда, поэтому смотрим станции,
    к которым поезд подходит сейчас по графику, затем конец, начало и выгрузку."""
    a, b = k.split('|', 1)[1].split(' — ')
    names = []
    route = B['routes'].get(k)
    if route:
        ahead = [B['S'][x[0]][0] for x in route[3] if (x[1] if x[1] is not None else x[2]) + start >= now_m - 60]
        names += [n for n in ahead if n in tb.st][:4]
    names += [b, a, *extra]
    for name in dict.fromkeys(names):
        for t in tb.trips_at(name):
            if key_of(t) == k and mins(t['startDt']) == start:
                return t
    return None


def candidates(tb, w):
    codes = {norm(c) for c in re.findall(r'\d+', w.get('rts') or '')}
    if not codes:
        return []
    cities = [c.strip() for c in re.split(r'→|–|—|\+| - ', w['dir']) if c.strip()]
    names = [n for c in cities for n in ALIAS.get(c, [c])]
    day = dt.date.fromisoformat(w['date'])
    seen, out = set(), []
    for n in names:
        for t in tb.trips_at(n):
            d0 = dt.date.fromisoformat(t['startDt'][:10])
            if norm(t['code']) in codes and d0 == day and t['id'] not in seen:   # РТС пишет дату отправления поезда (сверка 11.12)
                seen.add(t['id'])
                out.append(t)
    return out


def stop_facts(trip, stop):
    """Выезд с первой станции и приезд на станцию выгрузки: план и факт (время табло, Алматы)."""
    st = trip['stations']
    first = st[0]
    end = next((s for s in st if s['name'] == stop), st[-1])
    arr_fact = end.get('arriveFact') if end.get('state') == 'traversed' else None   # у конечной бывает прогноз
    if end is st[-1] and trip.get('state') == 'arrived':
        arr_fact = arr_fact or end.get('arriveFact')
    return {'dep_plan': (first.get('departurePlan') or '')[:16] or None,
            'dep_fact': (first.get('departureFact') or '')[:16] or None,
            'arr_plan': (end.get('arrivePlan') or '')[:16] or None,
            'arr_fact': (arr_fact or '')[:16] or None}


def save_history(D, full):
    """history.json: по каждому вагону с поездом копим выезд и приезд, записи не удаляются.
    Публичный файл: только вагон, направление, поезд, накладная РТС и времена."""
    path = DIR / 'history.json'
    try:
        H = json.loads(path.read_text('utf-8')) if path.exists() else {'src': 'rts_tablo.py: сводки РТС + табло КТЖ', 'wagons': {}}
    except ValueError as e:
        print(f'! history.json испорчен ({e}): историю в этот раз не трогаю')
        return None
    for w in D['wagons']:
        if not w.get('k') or w.get('start') is None:
            continue
        key = f"{w['wagon']}|{w['date']}"
        h = H['wagons'].get(key, {})
        if h.get('k') and ((h['k'], h['start']) != (w['k'], w['start']) or h.get('stop') != w.get('stop')):
            h = {'awbs': h.get('awbs', [])}            # перепривязали: старые времена не от этого рейса/станции
        awbs = list(dict.fromkeys((h.get('awbs') or []) + (w.get('awbs') or []) + ([w['awb']] if w.get('awb') else [])))
        h.update({'wagon': w['wagon'], 'date': w['date'], 'dir': w['dir'], 'awbs': awbs,
                  'k': w['k'], 'train': w['k'].split('|')[0], 'start': w['start'], 'stop': w.get('stop'),
                  'flag': w.get('flag')})
        trip = full.get((w['k'], w['start']))
        if trip:
            for f, v in stop_facts(trip, w.get('stop')).items():
                if v or not h.get(f):
                    h[f] = v
            h['seen'] = alm_now().strftime('%Y-%m-%dT%H:%M')
        H['wagons'][key] = h
    H['made'] = dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%MZ')
    return H


def schedule_row(k, start, o, tid=None):
    """Строка без свежих данных: прежняя, а если её нет — только по графику. Известный id сохраняем."""
    if o:
        if tid and not o.get('id'):
            o['id'] = tid
        return o
    return {'k': k, 'start': start, 'st': 'schedule', 'last': -1, 'delay': 0, 'gps': None,
            'at': None, 'trk': 0, 'id': tid}


def die(msg):
    print('ОШИБКА: ' + msg)
    sys.exit(1)


def main(argv):
    check = '--check' in argv
    D = json.loads((DIR / 'data.json').read_text('utf-8'))
    B = json.loads((DIR / 'base.json').read_text('utf-8'))
    base_changed, notes = False, []

    if '--add' in argv:
        parts = [p.strip() for p in argv[argv.index('--add') + 1].split(';')]
        if len(parts) != 4:
            die('--add ждёт "дата;направление;вагон;поезда РТС"')
        date, d, wagon, rts = parts
        try:
            dt.date.fromisoformat(date)
        except ValueError:
            die(f'дата {date!r}: нужен формат ГГГГ-ММ-ДД')
        if any(w['wagon'] == wagon and w['date'] == date for w in D['wagons']):
            die(f'вагон {wagon} от {date} уже есть')
        D['wagons'].append({'date': date, 'dir': d, 'wagon': wagon, 'rts': rts,
                            'k': None, 'start': None, 'stop': None, 'status': 'по сводке РТС',
                            'flag': 'уточняется', 'note': '', 'awb': None, 'plan_arr': None})
        print(f'+ вагон {wagon} от {date}')

    if '--awb' in argv:
        i = argv.index('--awb')
        if len(argv) < i + 3:
            die('--awb ждёт: ВАГОН НАКЛАДНАЯ[,НАКЛАДНАЯ...] [ДАТА ГГГГ-ММ-ДД]')
        wagon, nums = argv[i + 1], [x.strip() for x in argv[i + 2].split(',') if x.strip()]
        date = argv[i + 3] if len(argv) > i + 3 and re.fullmatch(r'\d{4}-\d{2}-\d{2}', argv[i + 3]) else None
        ws = [w for w in D['wagons'] if w['wagon'] == wagon and (date is None or w['date'] == date)]
        if len(ws) != 1:
            die(f'вагон {wagon}: найдено {len(ws)}, нужно ровно один (уточните датой)')
        ws[0]['awbs'] = list(dict.fromkeys((ws[0].get('awbs') or []) + nums))
        print(f"= вагон {wagon}: накладные РТС {', '.join(ws[0]['awbs'])}")

    tb = Tablo()
    ids = {}                                  # (k, start) -> id рейса, известный из --link

    if '--link' in argv:
        i = argv.index('--link')
        if len(argv) < i + 4:
            die('--link ждёт: ВАГОН ID_РЕЙСА СТАНЦИЯ_ВЫГРУЗКИ')
        wagon, tid, stop = argv[i + 1], argv[i + 2], argv[i + 3]
        ws = [w for w in D['wagons'] if w['wagon'] == wagon]
        if len(ws) != 1:
            die(f'вагон {wagon}: найдено {len(ws)}, нужно ровно один')
        try:
            trip = get('trip-new', id=tid)
        except Exception as e:
            die(f'рейс {tid} не загрузился: {e}')
        names = [s['name'] for s in trip['stations']]
        if stop not in names:
            die(f'станции {stop!r} нет в рейсе {key_of(trip)}. Станции: ' + ', '.join(names))
        try:
            base_changed |= ensure_route(B, trip, notes)
        except ValueError as e:
            die(str(e))
        w = ws[0]
        w['k'], w['start'], w['stop'], w['flag'] = key_of(trip), start_of(trip), stop, None
        ids[(w['k'], w['start'])] = tid
        print(f"= вагон {wagon} -> {w['k']}, отправление {trip['startDt'][:16]}, выгрузка {stop}")
        print(f"  проверьте направление: в сводке РТС «{w['dir']}»")

    old = {(t['k'], t['start']): t for t in D['trips']}
    new, fail = [], 0
    need = list(dict.fromkeys((w['k'], w['start']) for w in D['wagons'] if w.get('k') and w.get('start') is not None))
    now_m = now_min()
    full = {}                                 # (k, start) -> ответ trip-new, для истории
    for k, start in need:
        o = old.get((k, start), {})
        stop = next((w['stop'] for w in D['wagons'] if w.get('k') == k and w.get('start') == start), None)
        try:
            tid = ids.get((k, start)) or o.get('id') or (find_trip(tb, B, k, start, now_m, [stop] if stop else []) or {}).get('id')
            if not tid:
                raise LookupError('рейс не найден на табло')
            trip = get('trip-new', id=tid)
            if key_of(trip) != k or start_of(trip) != start:
                raise LookupError(f'id {tid} ведёт на другой рейс')
            base_changed |= ensure_route(B, trip, notes)
            full[(k, start)] = trip
            row = trip_row(B, trip)
            new.append(row)
            print(f"  {k} {trip['startDt'][:16]}: {row['st']}, опоздание {row['delay']} мин")
        except Exception as e:
            new.append(schedule_row(k, start, o, ids.get((k, start))))
            route = B['routes'].get(k)
            end = start + (route[3][-1][1] or 0) + max(o.get('delay', 0), 0) if route else None
            if end is not None and end < now_m:
                print(f'  {k} старт {start}: по графику уже прибыл, табло его не отдаёт — данные прежние')
            else:
                fail += 1
                notes.append(f'{k} старт {start}: {e}')
                print(f'  ! {k} старт {start}: {e}')

    print('\nВагоны без поезда (привязать: --link ВАГОН ID СТАНЦИЯ_ВЫГРУЗКИ):')
    for w in D['wagons']:
        if not w.get('k') and not w.get('plan_arr'):
            try:
                c = candidates(tb, w)
            except ValueError as e:
                print(f"  {w['wagon']}: плохие данные вагона ({e})")
                continue
            print(f"  {w['wagon']} {w['date']} {w['dir']} (РТС: {w['rts']}): " + ('на ближайших отправлениях табло кандидатов нет' if not c else ''))
            for t in c:
                print(f"     {t['id']}  {t['code']} {t['startStation']} → {t['finishStation']}, отпр. {t['startDt'][:16]}, {t['state']}")

    D['trips'], D['fail'], D['notes'] = new, fail, notes
    H = save_history(D, full)
    D['made'] = dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%MZ')
    print(f'\nРейсов в табло: {len(new)}, не обновлено по поездам в пути: {fail}, предупреждений: {len(notes)}')
    if check:
        print('--check: файлы не записаны')
        return
    (DIR / 'data.json').write_text(json.dumps(D, ensure_ascii=False, indent=0), 'utf-8')
    if H is not None:
        (DIR / 'history.json').write_text(json.dumps(H, ensure_ascii=False, indent=0), 'utf-8')
        print(f"history.json: вагонов в истории {len(H['wagons'])}")
    if base_changed:
        (DIR / 'base.json').write_text(json.dumps(B, ensure_ascii=False, separators=(',', ':')), 'utf-8')
        print('base.json: добавлен новый маршрут')
    print('data.json записан')


if __name__ == '__main__':
    main(sys.argv[1:])
