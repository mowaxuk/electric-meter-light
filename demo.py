#!/usr/bin/env python3
"""See the dashboard with made-up figures, no parts needed. Run it and the page opens in your browser."""
import asyncio, math, os, random, sys, tempfile, threading, time, webbrowser, zoneinfo
from datetime import datetime, timedelta

os.environ['POWER_DB'] = os.path.join(tempfile.mkdtemp(), 'demo.db')
try:
    import app
except zoneinfo.ZoneInfoNotFoundError:
    sys.exit('Windows needs one extra bit first. Run:  py -m pip install tzdata')

PLUGS = [('02:00:00:00:00:01', 'Computer', 110), ('02:00:00:00:00:02', 'Fridge', 40), ('02:00:00:00:00:03', 'TV', 35)]
now = datetime.now(app.TZ)
day = lambda n: (now - timedelta(days=n)).strftime('%Y-%m-%d')
SETTINGS = {
    'supplier': 'Demo Energy', 'prices': [{'from': '2020-01-01', 'unit_p': 25.0, 'standing_p': 55.0}], 'free': [],
    'bill': {'start': day(16), 'start_kwh': 12000.0, 'next': day(-15)},
    'readings': [{'at': day(1) + ' 12:00', 'kwh': 12129.0}],
    'meter': {'url': 'demo'}, 'plugs': [{'mac': m, 'ip': ''} for m, _, _ in PLUGS]}
app.settings = lambda: SETTINGS
rnd = random.Random(1)


def watts(ts):
    """A believable home: quiet at night, busier at breakfast and in the evening."""
    h = datetime.fromtimestamp(ts, app.TZ)
    h = h.hour + h.minute / 60
    busy = math.exp(-((h - 8) / 1.3) ** 2) * .7 + math.exp(-((h - 18.5) / 2.2) ** 2)
    plugs = [base * (1 if i == 1 else .15 + busy) * rnd.uniform(.85, 1.15) for i, (_, _, base) in enumerate(PLUGS)]
    return plugs, sum(plugs) + 110 + 650 * busy * rnd.uniform(.6, 1.4)


def fill():
    c, end = app.db(), int(time.time()) // 60 * 60
    for m in range(end - 30 * 86400, end, 60):
        plugs, total = watts(m)
        for src, w in [('meter', total)] + [(p[0], w) for p, w in zip(PLUGS, plugs)]:
            c.execute('INSERT INTO hour VALUES(?,?,?) ON CONFLICT(src,ts) DO UPDATE SET wh=wh+excluded.wh', (src, m // 3600 * 3600, w / 60))
            c.execute('INSERT INTO minute VALUES(?,?,?,?)', (src, m, w / 60, w))
    c.commit(); c.close()


async def fake_plug(mac, ip):
    name = next(p[1] for p in PLUGS if p[0] == mac)
    i = [p[0] for p in PLUGS].index(mac)
    while True:
        app.live[mac] = dict(name=name, on=True, w=watts(time.time())[0][i], ts=time.time())
        await asyncio.sleep(15)


async def fake_meter():
    while True:
        app.live['meter'] = dict(name='Whole home', on=True, w=watts(time.time())[1], ts=time.time())
        await asyncio.sleep(15)

app.watch_plug, app.watch_meter = fake_plug, fake_meter
fill()
url = f'http://localhost:{app.PORT}'
print(f'Made-up figures at {url}  (Ctrl+C to stop)', flush=True)
threading.Timer(1.5, webbrowser.open, [url]).start()
try:
    asyncio.run(app.main())
except KeyboardInterrupt:
    pass
