# PBB al día: actualización automática del clima (2 veces al día, GitHub Actions).
# Escribe live.json con, para cada estación del boletín:
#   - pronóstico de 10 días y hora a hora de 3 días de MET Norway (Yr), por coordenadas;
#   - lluvia observada hasta ayer de la Dirección Meteorológica de Chile (DMC), corregida por estación;
#   - agua en el perfil, agua en los primeros cm, lluvia de los últimos 7 y 60 días (piso por tipo de suelo).
# La página lee live.json al abrir y recalcula alertas, piso, suelo y estados de cultivo con la fecha de hoy.
# Solo usa la biblioteca estándar de Python.
import json, re, datetime as dt, urllib.request, sys
from zoneinfo import ZoneInfo

TZ = ZoneInfo('America/Santiago')
UA = 'PBBalDia/1.0 (+https://pbbchile.github.io/pbb-aldia)'
HOY = dt.datetime.now(TZ).date()

# estación del boletín: (lat, lon, estación DMC, factor de lluvia INIA/DMC)
EST = {
    'remehue':     (-40.52, -73.06, '400009', 1.00),  # Osorno Cañal Bajo
    'lapampa':     (-40.91, -73.16, '400009', 1.00),
    'rucatayo':    (-40.45, -72.70, '400009', 1.00),
    'pichoy':      (-39.65, -73.08, '390006', 1.00),  # Valdivia Pichoy
    'copihue':     (-40.07, -72.87, '390006', 1.00),
    'carillanca':  (-38.69, -72.42, '380013', 1.16),  # Temuco Maquehue
    'providencia': (-38.25, -72.67, '380013', 0.90),
    'human':       (-37.43, -72.42, '370033', 1.06),  # Los Ángeles María Dolores
    'santarosa':   (-36.59, -72.08, '360011', 1.00),  # Chillán Bernardo O'Higgins
    'yungay':      (-37.12, -71.98, '360011', 1.45),
}
DIAS = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom']


def get(url, tries=3):
    err = None
    for _ in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode('utf-8', 'ignore')
        except Exception as e:
            err = e
    raise err


# ---------- lluvia observada (DMC, tabla mensual de agua caída) ----------
def dmc_mes(cod, y, m):
    h = get(f'https://climatologia.meteochile.gob.cl/application/mensual/aguaCaidaMensual/{cod}/{y}/{m}')
    out = {}
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>', h, flags=re.S):
        c = [re.sub(r'<[^>]+>', '', x).strip() for x in re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', row, flags=re.S)]
        if len(c) >= 6 and c[0].isdigit():
            v, k = c[5], dt.date(y, m, int(c[0])).isoformat()
            if v == 's/p':
                out[k] = 0.0
            else:
                try:
                    out[k] = float(v)
                except ValueError:
                    pass  # '.' = día sin dato todavía
    return out


def dmc(cod, desde, hasta):
    out, d = {}, desde.replace(day=1)
    while d <= hasta:
        try:
            out.update(dmc_mes(cod, d.year, d.month))
        except Exception as e:
            print('DMC sin datos', cod, d, e, file=sys.stderr)
        d = (d.replace(day=28) + dt.timedelta(4)).replace(day=1)
    return out


# ---------- pronóstico MET Norway (Yr) ----------
def yr(lat, lon):
    j = json.loads(get(f'https://api.met.no/weatherapi/locationforecast/2.0/compact?lat={lat}&lon={lon}'))
    H = []
    for t in j['properties']['timeseries']:
        tt = dt.datetime.fromisoformat(t['time'].replace('Z', '+00:00')).astimezone(TZ)
        det = t['data']['instant']['details']
        if 'next_1_hours' in t['data']:
            hrs, nx = 1, t['data']['next_1_hours']
        else:
            hrs, nx = 6, t['data'].get('next_6_hours') or {}
        mm = (nx.get('details') or {}).get('precipitation_amount', 0.0)
        H.append(dict(tt=tt, hrs=hrs, mm=mm, t=det.get('air_temperature'), rh=det.get('relative_humidity'), v=(det.get('wind_speed') or 0) * 3.6))
    return H


def diario(H):
    dias = {}
    for h in H:
        x = dias.setdefault(h['tt'].date(), dict(mm=0.0, t=[], v=[]))
        x['mm'] += h['mm']  # horas de 1 h y bloques de 6 h no se traslapan en la serie de MET Norway
        if h['t'] is not None:
            x['t'].append(h['t'])
        if 7 <= h['tt'].hour <= 20:
            x['v'].append(h['v'])
    out = []
    for i in range(10):
        d = HOY + dt.timedelta(i)
        x = dias.get(d)
        if not x or not x['t']:
            break
        mm = x['mm']
        out.append(dict(d=f'{DIAS[d.weekday()]} {d.day}', sky='lluvia' if mm >= 2 else 'nub' if mm >= 0.5 else 'sol',
                        tmax=round(max(x['t'])), tmin=round(min(x['t'])), mm=round(mm) if mm >= 1 else round(mm, 1),
                        v=round(sum(x['v']) / len(x['v'])) if x['v'] else None))
    return out


def horario(H):
    LD = ['lun', 'mar', 'mié', 'jue', 'vie', 'sáb', 'dom']
    FULL = ['Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo']
    out = []
    for i in range(3):
        d = HOY + dt.timedelta(i)
        hs = [h for h in H if h['tt'].date() == d and h['hrs'] == 1]
        if len(hs) < 6:
            break
        if i == 0 and hs[0]['tt'].hour > 0:  # hoy: las horas que ya pasaron se completan con la primera disponible, sin lluvia
            hs = [dict(hs[0], tt=hs[0]['tt'].replace(hour=k), mm=0.0) for k in range(hs[0]['tt'].hour)] + hs
        lab = ['Hoy · ', 'Mañana · '][i] + f'{LD[d.weekday()]} {d.day}' if i < 2 else f'{FULL[d.weekday()]} {d.day}'
        mm = round(sum(h['mm'] for h in hs), 1)
        out.append(dict(d=lab, note=f'{mm} mm' if mm >= 0.1 else 'sin lluvia',
                        hs=[dict(h=h['tt'].hour, r=round(h['mm'], 1), rh=round(h['rh'] or 0), v=round(h['v']), t=round(h['t'])) for h in hs]))
    return out


# ---------- agua en el suelo (mismas reglas que el boletín) ----------
def kc(d):
    m = (d - dt.date(d.year if d.month >= 3 else d.year - 1, 3, 1)).days
    return .3 if m < 75 else .4 if m < 120 else .75 if m < 219 else 1.0 if m < 249 else 1.15 if m < 294 else .7


def main():
    E = json.load(open('estado_base.json'))
    f0 = dt.date.fromisoformat(E['fecha'])
    ayer = HOY - dt.timedelta(1)
    obs = {cod: dmc(cod, f0, ayer) for cod in sorted({v[2] for v in EST.values()})}
    out = dict(hoy=HOY.isoformat(), upd=dt.datetime.now(TZ).strftime('%Y-%m-%d %H:%M'), fuente='MET Norway (Yr)', FCS={}, HR={})
    for key, b in E['base'].items():
        rs = key.split('|')[0]
        lat, lon, cod, fac = EST[rs]
        et = E['et'][rs]
        r, top, h60 = b['res0'], b['top0'] * 20 / 100, [list(x) for x in b['h60']]
        d = f0
        while d < HOY:
            p = obs[cod].get(d.isoformat())
            p = 0.0 if p is None else round(p * fac, 1)
            e = et[d.month - 1]
            r = min(200, max(0, r + p - kc(d) * e))
            top = min(20.0, top + p)
            f = 1.0 if top > 12 else .4 if top > 5 else .15
            top = max(0.0, top - e * f)
            h60.append([p, e])
            d += dt.timedelta(1)
        h60 = h60[-60:]
        fc, hr = None, None
        try:
            H = yr(lat, lon)
            fc = diario(H)
            for i, x in enumerate(fc):
                x['et'] = et[(HOY + dt.timedelta(i)).month - 1]
            hr = horario(H)
        except Exception as e:
            print('Yr sin datos', key, e, file=sys.stderr)
        out['FCS'][key] = dict(fc=fc, res0=round(r, 1), top0=round(100 * top / 20), prev7=[x[0] for x in h60[-7:]], h60=h60)
        if hr:
            out['HR'][key] = hr
    # pronóstico por localidad elegida por el agricultor (lugares.json: nombre, lat, lon), 10 días + hora a hora de 3 días
    out['PL'] = {}
    try:
        L = json.load(open('lugares.json'))
    except Exception:
        L = []
    for nom, lat, lon in L:
        try:
            H = yr(lat, lon)
            fc = diario(H)
            hr = horario(H)
            out['PL'][nom] = dict(fc=fc, hr=[dict(d=x['d'], note=x['note'], h=[[y['h'], y['r'], y['rh'], y['v'], y['t']] for y in x['hs']]) for x in hr])
        except Exception as e:
            print('Yr sin datos', nom, e, file=sys.stderr)
    json.dump(out, open('live.json', 'w'), ensure_ascii=False, separators=(',', ':'))
    for k, v in out['FCS'].items():
        print(k, v['res0'], v['top0'], v['prev7'], [x['mm'] for x in (v['fc'] or [])])


if __name__ == '__main__':
    main()
