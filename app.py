#!/usr/bin/env python3
"""Electricity dashboard: reads the meter board (and any Tapo energy plugs) and shows it in pounds.
Read only: nothing here ever switches a plug. No login, so keep it on your home network.
Settings: settings.json, picked up without a restart (restart it if you change the plugs)."""
import asyncio, json, os, sqlite3, statistics, threading, time, urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get('POWER_PORT', 8112))
DB = os.environ.get('POWER_DB', os.path.join(HERE, 'data', 'power.db'))
TZ = ZoneInfo('Europe/London')
POLL, STALE, KEEP_MINUTES = 15, 120, 60 * 86400
live = {}  # source -> name, on, w, ts, error


def settings():
    with open(os.path.join(HERE, 'settings.json'), encoding='utf-8') as f:
        return json.load(f)


def loc(s):
    return datetime.fromisoformat(s).replace(tzinfo=TZ)


def db():
    c = sqlite3.connect(DB, timeout=20)
    c.execute('PRAGMA journal_mode=WAL')
    c.executescript('''CREATE TABLE IF NOT EXISTS minute(src TEXT, ts INTEGER, wh REAL, w REAL, PRIMARY KEY(src, ts)) WITHOUT ROWID;
      CREATE TABLE IF NOT EXISTS hour(src TEXT, ts INTEGER, wh REAL, PRIMARY KEY(src, ts)) WITHOUT ROWID;
      CREATE TABLE IF NOT EXISTS last(src TEXT PRIMARY KEY, counter REAL, ts INTEGER);''')
    return c


# ---------- recording ----------
def record(c, src, counter, watts, ts, monthly):
    """counter = running Wh total. Works out what was used since last time and files it by minute and hour."""
    ts = int(ts)
    row = c.execute('SELECT counter, ts FROM last WHERE src=?', (src,)).fetchone()
    used, since = 0.0, ts
    if row:
        old, since = row
        a, b = datetime.fromtimestamp(since, TZ), datetime.fromtimestamp(ts, TZ)
        restarted = counter < old - 0.5 or (monthly and (a.year, a.month) != (b.year, b.month))
        used = max(0.0, counter if restarted else counter - old)
    # after a gap (server or plug off) share the units over the missed minutes, not all in one lump
    m1 = ts // 60 * 60
    mins = [m1] if ts - since <= 120 else list(range(since // 60 * 60 + 60, m1 + 60, 60))
    each = used / len(mins)
    for m in mins:
        c.execute('INSERT INTO hour VALUES(?,?,?) ON CONFLICT(src,ts) DO UPDATE SET wh=wh+excluded.wh', (src, m // 3600 * 3600, each))
        if len(mins) == 1:  # only real readings go in the minute table
            c.execute('INSERT INTO minute VALUES(?,?,?,?) ON CONFLICT(src,ts) DO UPDATE SET wh=wh+excluded.wh, w=excluded.w', (src, m, each, watts))
    c.execute('INSERT INTO last VALUES(?,?,?) ON CONFLICT(src) DO UPDATE SET counter=excluded.counter, ts=excluded.ts', (src, counter, ts))
    c.commit()


async def watch_plug(mac, ip):
    from kasa import Discover
    c, dev, fails = db(), None, 0
    live[mac] = dict(name=ip, ts=0)
    while True:
        t0 = time.time()
        try:
            if dev is None:
                dev = await asyncio.wait_for(Discover.discover_single(ip, username=os.environ['TAPO_EMAIL'], password=os.environ['TAPO_PASSWORD']), 20)
            await asyncio.wait_for(dev.update(), 20)
            if dev.mac.upper() != mac:
                raise RuntimeError('a different device is at this address')
            e = dev.modules['Energy']
            w = float(e.current_consumption or 0)
            live[mac] = dict(name=dev.alias, on=bool(dev.is_on), w=w, ts=time.time())
            record(c, mac, e.consumption_this_month * 1000, w, time.time(), True)
            fails = 0
        except Exception as ex:
            fails += 1
            live[mac] = dict(live[mac], error=type(ex).__name__)
            if fails in (1, 20):
                print('plug', mac, ip, type(ex).__name__, str(ex)[:120], flush=True)
            if dev is not None:
                try:
                    await dev.disconnect()
                except Exception:
                    pass
                dev = None
        await asyncio.sleep(max(2, (POLL if fails < 5 else 60) - (time.time() - t0)))


def read_meter(url, imp):
    """One flash is 1000/imp Wh. imp is the 'imp/kWh' number printed on the meter."""
    get = lambda n: json.load(urllib.request.urlopen(url.rstrip('/') + '/sensor/' + n, timeout=6))['value']
    return float(get('Flashes') or 0) * 1000 / imp, float(get('Power') or 0)


async def watch_meter():
    c, fails = db(), 0
    while True:
        try:
            m = settings()['meter']
            if m.get('url'):
                wh, w = await asyncio.to_thread(read_meter, m['url'], m.get('imp_per_kwh', 1000))
                record(c, 'meter', wh, w, time.time(), False)
                live['meter'] = dict(name='Whole home', on=True, w=w, ts=time.time())
            fails = 0
        except Exception as ex:
            fails += 1
            if fails in (1, 20):
                print('meter', type(ex).__name__, str(ex)[:120], flush=True)
        await asyncio.sleep(POLL)


async def tidy():
    while True:
        try:
            c = db()
            c.execute('DELETE FROM minute WHERE ts<?', (time.time() - KEEP_MINUTES,))
            c.commit(); c.close()
        except Exception as ex:
            print('tidy', ex, flush=True)
        await asyncio.sleep(86400)


# ---------- sums ----------
class Prices:
    def __init__(self, s):
        self.p = sorted(s['prices'], key=lambda x: x['from'])
        self.free = [(loc(f['start']).timestamp(), loc(f['end']).timestamp()) for f in s['free']]

    def at(self, ts):
        day = datetime.fromtimestamp(ts, TZ).date().isoformat()
        return next((x for x in reversed(self.p) if x['from'] <= day), self.p[0])

    def is_free(self, ts):
        return any(a <= ts < b for a, b in self.free)

    def pence(self, wh, ts):
        return 0.0 if self.is_free(ts) else wh / 1000 * self.at(ts)['unit_p']


def split(rows, plugs):
    """{ts: {src: wh}} -> adds 'other' (meter minus plugs) wherever the meter was recording"""
    for v in rows.values():
        if 'meter' in v:
            v['other'] = max(0.0, v['meter'] - sum(v.get(p, 0) for p in plugs))
    return rows


def load(c, table, start, end):
    out = {}
    for src, ts, wh in c.execute(f'SELECT src, ts, wh FROM {table} WHERE ts>=? AND ts<?', (start, end)):
        out.setdefault(ts, {})[src] = wh
    return out


def month_add(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return d.replace(year=y, month=m + 1, day=1)


def edges(rng, now):
    n = datetime.fromtimestamp(now, TZ)
    if rng == 'hour':
        m = int(now) // 60 * 60
        return [m - 60 * i for i in range(59, -2, -1)]
    if rng == 'day':
        h = int(now) // 3600 * 3600
        return [h - 3600 * i for i in range(23, -2, -1)]
    d0 = n.replace(hour=0, minute=0, second=0, microsecond=0)
    if rng == 'month':
        return [int((d0 + timedelta(days=i)).timestamp()) for i in range(-29, 2)]
    return [int(month_add(d0, i).timestamp()) for i in range(-11, 2)]


def bill(c, s, pr, now):
    b, r = s['bill'], max(s['readings'], key=lambda x: x['at'])
    start, end = loc(b['start']).timestamp() + 43200, loc(b['next']).timestamp() + 43200
    if now > end:
        return dict(old=True, next=b['next'])
    at = loc(r['at']).timestamp()
    m = c.execute("SELECT SUM(wh), MAX(ts) FROM hour WHERE src='meter' AND ts>=?", (at,)).fetchone()
    first = c.execute("SELECT MIN(ts) FROM minute WHERE src='meter' AND ts>=?", (at,)).fetchone()[0]
    kwh, upto, live_now = r['kwh'] - b['start_kwh'], at, False
    if m[0] and first and first - at < 7200:  # only add the sensor's count if it started right after that reading
        kwh, upto, live_now = kwh + m[0] / 1000, min(now, m[1] + 3600), True
    days = (upto - start) / 86400
    if days < 1:
        return dict(early=True, next=b['next'])
    per_day, total, t = kwh / days, 0.0, start
    n = round((end - start) / 86400)
    for i in range(n):
        p = pr.at(start + i * 86400)
        total += per_day * p['unit_p'] + p['standing_p']
    freed = sum(wh / 1000 * pr.at(ts)['unit_p'] for ts, wh in c.execute("SELECT ts, wh FROM hour WHERE src='meter' AND ts>=? AND ts<?", (start, now)) if pr.is_free(ts))
    return dict(start=b['start'], next=b['next'], kwh=kwh, per_day=per_day, days=n, pence=total - freed, upto=upto, live=live_now)


def state(rng):
    s, now, c = settings(), time.time(), db()
    pr, plugs = Prices(s), [p['mac'] for p in s['plugs']]
    fresh = lambda k: k in live and now - live[k].get('ts', 0) < STALE
    has_meter = c.execute("SELECT 1 FROM hour WHERE src='meter' LIMIT 1").fetchone() is not None
    n = datetime.fromtimestamp(now, TZ)
    d0 = n.replace(hour=0, minute=0, second=0, microsecond=0)
    starts = dict(today=d0, week=d0 - timedelta(days=n.weekday()), month=d0.replace(day=1))
    hours = split(load(c, 'hour', min(starts.values()).timestamp(), now + 1), plugs)
    keys = plugs + ['meter', 'other']
    totals = {}
    for name, st in starts.items():
        st = st.timestamp()
        t = {k: dict(wh=0.0, p=0.0) for k in keys}
        seen = [ts for ts, v in hours.items() if ts >= st and (not has_meter or 'meter' in v)]
        for ts, v in hours.items():
            if ts >= st:
                for k, wh in v.items():
                    if k in t:
                        t[k]['wh'] += wh; t[k]['p'] += pr.pence(wh, ts)
        t['all'] = t['meter'] if has_meter else {f: sum(t[k][f] for k in plugs) for f in ('wh', 'p')}
        t['since'] = min(seen) if seen and min(seen) > st + 3600 else None
        totals[name] = t
    # graph
    e = edges(rng, now)
    rows = split(load(c, 'minute' if rng == 'hour' else 'hour', e[0], e[-1]), plugs)
    buckets = [dict(t=a, v={}) for a in e[:-1]]
    i = 0
    for ts in sorted(rows):
        while ts >= e[i + 1]:
            i += 1
        for k, wh in rows[ts].items():
            if k in keys:
                x = buckets[i]['v'].setdefault(k, [0.0, 0.0]); x[0] += wh; x[1] += pr.pence(wh, ts)
    # always on: the hour from 4am, last 7 nights, only nights recorded nearly in full
    nights = []
    for i in range(7):
        a = int((d0 - timedelta(days=i)).replace(hour=4).timestamp())
        if a + 3600 > now:
            continue
        got = dict((r[0], r[1]) for r in c.execute('SELECT src, SUM(wh) FROM minute WHERE ts>=? AND ts<? GROUP BY src HAVING COUNT(*)>=55', (a, a + 3600)))
        val = got.get('meter') if has_meter else (sum(got[p] for p in plugs if p in got) if any(p in got for p in plugs) else None)
        if val is not None:
            nights.append(val)
    p0 = pr.at(now)
    free = [f for f in s['free'] if loc(f['end']).timestamp() > now]
    out = dict(now=now, range=rng, has_meter=has_meter, meter_waiting=None if s['meter'].get('url') else s['meter'].get('waiting'),
               meter_ok=fresh('meter'), meter_w=live['meter']['w'] if fresh('meter') else None,
               plugs=[dict(id=m, name=live.get(m, {}).get('name', m), ok=fresh(m), on=live.get(m, {}).get('on'), w=live[m].get('w') if fresh(m) else None) for m in plugs],
               supplier=s.get('supplier', ''), price=dict(p0, free_now=pr.is_free(now)), next_price=next((x for x in pr.p if x['from'] > n.date().isoformat()), None), free=free,
               totals=totals, buckets=buckets, bill=bill(c, s, pr, now),
               always=dict(w=statistics.median(nights), nights=len(nights)) if nights else None)
    c.close()
    return out


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        u = urlsplit(self.path)
        try:
            if u.path == '/':
                body, ct = open(os.path.join(HERE, 'index.html'), 'rb').read(), 'text/html; charset=utf-8'
            elif u.path == '/api/state':
                r = parse_qs(u.query).get('range', ['day'])[0]
                body, ct = json.dumps(state(r if r in ('hour', 'day', 'month', 'year') else 'day')).encode(), 'application/json'
            else:
                return self.send_error(404)
        except Exception as ex:
            print('page', type(ex).__name__, ex, flush=True)
            return self.send_error(500)
        self.send_response(200)
        for k, v in (('Content-Type', ct), ('Content-Length', str(len(body))), ('Cache-Control', 'no-store')):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


async def main():
    db().close()
    threading.Thread(target=ThreadingHTTPServer(('0.0.0.0', PORT), H).serve_forever, daemon=True).start()
    await asyncio.gather(tidy(), watch_meter(), *(watch_plug(p['mac'], p['ip']) for p in settings()['plugs']))

if __name__ == '__main__':
    asyncio.run(main())
