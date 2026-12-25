#!/usr/bin/env python3
"""Wylicza wysokie punkty dostępne drogą (przełęcze, końce dróg, szczyty) i zapisuje punkty.json.

Dane: drogi, szczyty i przełęcze z kafelków OpenFreeMap (OpenStreetMap), wysokości z Terrain Tiles,
dodatkowe przełęcze z GeoNames przez Open-Meteo (część przełęczy jest w OSM oznaczona tylko na drodze i nie trafia do kafelków).
Użycie: pip install numpy scipy pillow mapbox-vector-tile
        python3 tools/punkty.py KATALOG_ROBOCZY [lon_min lat_min lon_max lat_max]
Kafelki zostają w katalogu roboczym, więc kolejne uruchomienie niczego nie pobiera drugi raz.
"""
import gzip, json, math, os, sys, threading, time, urllib.parse, urllib.request
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import dijkstra

WORK = sys.argv[1]
BBOX = [float(v) for v in sys.argv[2:6]] or [14.75, 48.9, 22.95, 51.1]
Z, PX = 13, 160                 # kafelki dróg i rozdzielczość siatki: ok. 20 m na komórkę w Polsce
CHUNK, PAD = 8, 3               # liczymy blokami 8x8 kafelków z zakładką 3 kafelków (ok. 9 km)
MIN_CLIMB = 100                 # najmniejsze przewyższenie podjazdu [m]
MIN_GRADE = .03                 # podjazd musi mieć średnio co najmniej 3%
MAX_DIST = 9000                 # jak daleko w dół drogą szukamy początku podjazdu [m]
PEAK_R = 700                    # punkt musi być najwyższy na drogach w tym promieniu [m]
SPACING = 900                   # najmniejszy odstęp między punktami [m]
ROADS = {'motorway', 'trunk', 'primary', 'secondary', 'tertiary', 'minor', 'service', 'track'}

def fetch(url, path):
    if os.path.exists(path): return
    for k in range(5):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (podjazdy)'})
            data = urllib.request.urlopen(req, timeout=30).read()
            break
        except urllib.error.HTTPError as e:
            if e.code in (404, 204): data = b''; break
            if k == 4: raise
        except OSError:
            if k == 4: raise
        time.sleep(1 + 2 * k)
    if data[:2] == b'\x1f\x8b': data = gzip.decompress(data)
    tmp = f'{path}.{threading.get_ident()}'
    open(tmp, 'wb').write(data)
    os.replace(tmp, path)

def tx(lon, z): return (lon + 180) / 360 * 2 ** z
def ty(lat, z): return (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2 ** z
def lon_of(x, z): return x / 2 ** z * 360 - 180
def lat_of(y, z): return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / 2 ** z))))
def dem_url(z, x, y): return f'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png'
def vec(z, x, y): return f'{WORK}/v{z}_{x}_{y}.pbf'
def dem(z, x, y): return f'{WORK}/d{z}_{x}_{y}.png'
def read_dem(z, x, y):
    a = np.asarray(Image.open(dem(z, x, y)).convert('RGB')).astype(np.float32)
    return a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768
def decode(path, *layers):
    """Czyta tylko potrzebne warstwy: kafelek to ciąg rekordów (tag 0x1a, długość, warstwa), a warstwa zawiera nazwę (tag 0x0a)."""
    import mapbox_vector_tile
    data = open(path, 'rb').read(); i, keep = 0, b''
    while i < len(data):
        j, size, shift = i + 1, 0, 0
        while True:
            size |= (data[j] & 127) << shift; shift += 7; j += 1
            if data[j - 1] < 128: break
        body = data[j:j + size]
        if data[i] != 0x1a: raise ValueError(path)
        if any(b'\x0a' + bytes([len(l)]) + l.encode() in body[:40] for l in layers): keep += data[i:j + size]
        i = j + size
    return mapbox_vector_tile.decode(keep, default_options={'y_coord_down': True}) if keep else {}
def lines(g):
    return [g['coordinates']] if g['type'] == 'LineString' else g['coordinates'] if g['type'] == 'MultiLineString' else []

def usable(p):
    c = p.get('class')
    if c not in ROADS or p.get('access') == 'no' or p.get('bicycle') == 'no' or p.get('surface') == 'unpaved': return False
    if c == 'track': return p.get('surface') == 'paved'
    return p.get('service') not in ('driveway', 'parking_aisle', 'drive-through')

def road_tile(args):
    """Drogi jednego kafelka narysowane na siatce PX x PX. Zwraca nazwane przełęcze z tego kafelka."""
    x, y = args
    out, sad = f'{WORK}/r_{x}_{y}.npy', f'{WORK}/s_{x}_{y}.json'
    if os.path.exists(sad): return json.load(open(sad))
    im = Image.new('1', (PX, PX)); dr = ImageDraw.Draw(im)
    tile = decode(vec(Z, x, y), 'transportation', 'mountain_peak'); layer = tile.get('transportation')
    if layer:
        k = PX / layer['extent']
        for f in layer['features']:
            if usable(f['properties']):
                for l in lines(f['geometry']): dr.line([(a * k, b * k) for a, b in l], fill=1)
    np.save(out, np.packbits(np.asarray(im)))
    L, saddles = tile.get('mountain_peak'), []
    for f in L['features'] if L else []:
        p, g = f['properties'], f['geometry']
        if p.get('class') != 'saddle' or g['type'] != 'Point' or not p.get('name'): continue
        a, b = g['coordinates'][0] / L['extent'], g['coordinates'][1] / L['extent']
        if 0 <= a < 1 and 0 <= b < 1: saddles.append([x + a, y + b, p.get('name:pl') or p['name'], p.get('ele')])
    json.dump(saddles, open(sad, 'w'))
    return saddles

def chunk(args):
    """Najwyższe punkty dróg w bloku kafelków, z długością i wysokością najlepszego podjazdu."""
    cx, cy, have, saddles = args
    x0, y0, n = cx - PAD, cy - PAD, CHUNK + 2 * PAD
    road = np.zeros((n * PX, n * PX), bool)
    for j in range(n):
        for i in range(n):
            if (x0 + i, y0 + j) in have:
                road[j * PX:(j + 1) * PX, i * PX:(i + 1) * PX] = np.unpackbits(np.load(f'{WORK}/r_{x0 + i}_{y0 + j}.npy'))[:PX * PX].reshape(PX, PX)
    if not road.any(): return []
    # wysokości z kafelków z12
    dx0, dy0, dx1, dy1 = x0 >> 1, y0 >> 1, (x0 + n - 1) >> 1, (y0 + n - 1) >> 1
    big = np.zeros(((dy1 - dy0 + 1) * 256, (dx1 - dx0 + 1) * 256), np.float32)
    for v in range(dy0, dy1 + 1):
        for u in range(dx0, dx1 + 1):
            if os.path.exists(dem(12, u, v)): big[(v - dy0) * 256:(v - dy0 + 1) * 256, (u - dx0) * 256:(u - dx0 + 1) * 256] = read_dem(12, u, v)
    ry, rx = np.nonzero(road)
    ele = ndimage.map_coordinates(big, [((ry + .5) / PX + y0 - 2 * dy0) * 128 - .5, ((rx + .5) / PX + x0 - 2 * dx0) * 128 - .5], order=1, mode='nearest')
    cell = 40075016.7 / 2 ** Z / PX * math.cos(math.radians(lat_of(cy + CHUNK / 2, Z)))
    grid = np.full(road.shape, -9999, np.float32); grid[ry, rx] = ele
    r = round(PEAK_R / cell); yy, xx = np.ogrid[-r:r + 1, -r:r + 1]
    # szybkie maksimum po kwadracie, potem dokładnie po kole
    sq = ndimage.maximum_filter(grid, size=2 * round(r * .7) + 1)
    lo, hi = PAD * PX, (PAD + CHUNK) * PX
    cand = np.nonzero((ele >= sq[ry, rx]) & (ry >= lo) & (ry < hi) & (rx >= lo) & (rx < hi))[0]
    idx = np.full(road.shape, -1, np.int32); idx[ry, rx] = np.arange(len(ry))
    disk = yy ** 2 + xx ** 2 <= r * r
    good = []
    w = round(5000 / cell)
    for c in cand:
        a, b = ry[c], rx[c]
        if grid[a - r:a + r + 1, b - r:b + r + 1][disk].max() > ele[c]: continue
        win = grid[max(0, a - w):a + w, max(0, b - w):b + w]
        if ele[c] - win[win > -9000].min() >= MIN_CLIMB: good.append(c)
    good = [(c, None) for c in good]
    # przełęcze liczą się zawsze, nawet gdy obok jest wyższa droga
    for sx, sy, name, h, exact in saddles:
        a, b = int((sy - y0) * PX), int((sx - x0) * PX); s = round((130 if exact else 450) / cell)
        qy, qx = np.nonzero(road[a - s:a + s + 1, b - s:b + s + 1])
        if not len(qy): continue
        cells = idx[a - s + qy, b - s + qx]; far = np.hypot(qy - s, qx - s) * cell
        # GeoNames podaje położenie z dokładnością do kilkuset metrów, więc dopasowujemy też wysokość
        k = far.argmin() if exact or h is None else (far + 5 * np.abs(ele[cells] - h)).argmin()
        if not exact and h is not None and abs(ele[cells[k]] - h) > 40: continue
        good.append((cells[k], (name, h if exact else None)))
    if not good: return []
    # graf komórek drogi: sąsiedzi w 8 kierunkach
    I, J, W = [], [], []
    for dy, dx in ((0, 1), (1, 0), (1, 1), (1, -1)):
        a = idx[:road.shape[0] - dy, max(0, -dx):road.shape[1] - max(0, dx)]; b = idx[dy:, max(0, dx):road.shape[1] + min(0, dx)]
        m = (a >= 0) & (b >= 0); I.append(a[m]); J.append(b[m]); W.append(np.full(m.sum(), cell * math.hypot(dx, dy) * 1.02))
    G = coo_matrix((np.concatenate(W), (np.concatenate(I), np.concatenate(J))), shape=(len(ry),) * 2).tocsr()
    out = []
    for c, saddle in good:
        d = dijkstra(G, directed=False, indices=c, limit=MAX_DIST)
        ok = np.isfinite(d) & (d > 0)
        drop = np.where(ok & (ele[c] - ele >= MIN_GRADE * d), ele[c] - ele, 0)
        k = drop.argmax()
        if drop[k] < MIN_CLIMB: continue
        # koniec drogi: w pierścieniu 80-130 m od punktu droga odchodzi tylko w jedną stronę
        ring = np.nonzero(ok & (d > 80) & (d < 130))[0]
        lab = np.zeros((2 * 12 + 1,) * 2, bool); q = (np.abs(ry[ring] - ry[c]) <= 12) & (np.abs(rx[ring] - rx[c]) <= 12)
        lab[ry[ring][q] - ry[c] + 12, rx[ring][q] - rx[c] + 12] = True
        arms = ndimage.label(lab, np.ones((3, 3)))[1]
        out.append((x0 + (rx[c] + .5) / PX, y0 + (ry[c] + .5) / PX, float(ele[c]), float(drop[k]), float(d[k]), int(arms), saddle))
    return out

def geonames(net):
    """Przełęcze z GeoNames. API oddaje najwyżej 100 wyników, więc pytamy kolejnymi literami."""
    path = f'{WORK}/geonames.json'
    if os.path.exists(path): return json.load(open(path))
    def ask(a):
        word, country = a
        u = 'https://geocoding-api.open-meteo.com/v1/search?' + urllib.parse.urlencode({'name': word, 'count': 100, 'language': 'pl', 'format': 'json', 'countryCode': country})
        for k in range(4):
            try: return a, json.load(urllib.request.urlopen(u, timeout=30)).get('results', [])
            except OSError: time.sleep(2 + 3 * k)
        return a, []
    found, todo = {}, [('Przełęcz', 'PL'), ('Sedlo', 'SK'), ('Sedlo', 'CZ')] + [(w + ' ' + l, c) for w, c in (('Przełęcz', 'PL'), ('Sedlo', 'SK'), ('Sedlo', 'CZ')) for l in 'ABCDEFGHIJKLMNOPRSTUWZŁŚŻČŠŽ']
    while todo:
        nxt = []
        for (word, c), res in net.map(ask, todo):
            for q in res:
                if q.get('feature_code') == 'PASS': found[q['id']] = [q['longitude'], q['latitude'], q['name'], q.get('elevation')]
            if len(res) == 100 and len(word.split()) == 2 and len(word.split()[1]) == 1: nxt += [(word + l, c) for l in 'aeiouyrlnłó']
        todo = nxt
    json.dump(list(found.values()), open(path, 'w'), ensure_ascii=False)
    return list(found.values())

def names(args):
    """Nazwane szczyty, przełęcze i miejscowości z kafelka z14."""
    x, y = args; out = []
    t = decode(vec(14, x, y), 'mountain_peak', 'place', 'poi')
    for layer in ('mountain_peak', 'place', 'poi'):
        L = t.get(layer)
        for f in L['features'] if L else []:
            p, g = f['properties'], f['geometry']
            if g['type'] != 'Point': continue
            kind = {'mountain_peak': p.get('class'), 'place': 'place', 'poi': p.get('subclass')}[layer]
            if kind not in ('peak', 'saddle', 'volcano', 'place', 'alpine_hut', 'viewpoint', 'wilderness_hut'): continue
            if layer == 'place' and p.get('class') not in ('town', 'village', 'hamlet', 'suburb', 'quarter', 'neighbourhood', 'isolated_dwelling', 'locality'): continue
            a, b = g['coordinates']
            if 0 <= a < L['extent'] and 0 <= b < L['extent']:
                out.append(((x + a / L['extent']) / 2, (y + b / L['extent']) / 2, kind, p.get('name:pl') or p.get('name'), p.get('ele')))
    return out

def main():
    os.makedirs(WORK, exist_ok=True)
    x0, x1 = int(tx(BBOX[0], Z)), int(tx(BBOX[2], Z)); y0, y1 = int(ty(BBOX[3], Z)), int(ty(BBOX[1], Z))
    url = json.load(urllib.request.urlopen(urllib.request.Request('https://tiles.openfreemap.org/planet', headers={'User-Agent': 'Mozilla/5.0 (podjazdy)'})))['tiles'][0]
    vurl = lambda z, x, y: url.replace('{z}', str(z)).replace('{x}', str(x)).replace('{y}', str(y))
    t = time.time(); log = lambda *a: print(f'[{time.time() - t:5.0f} s]', *a, flush=True)
    with ThreadPoolExecutor(24) as net, ProcessPoolExecutor() as cpu:
        # 1. płaskie okolice odpadają na podstawie zgrubnego modelu terenu
        co = [(x, y) for x in range(x0 >> 3, (x1 >> 3) + 1) for y in range(y0 >> 3, (y1 >> 3) + 1)]
        list(net.map(lambda c: fetch(dem_url(10, *c), dem(10, *c)), co))
        relief = {}
        for u, v in co:
            a = read_dem(10, u, v).reshape(8, 32, 8, 32); lo, hi = a.min((1, 3)), a.max((1, 3))
            for j in range(8):
                for i in range(8): relief[u * 8 + i, v * 8 + j] = (lo[j, i], hi[j, i])
        want = set()
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                near = [relief[x + i, y + j] for i in (-1, 0, 1) for j in (-1, 0, 1) if (x + i, y + j) in relief]
                if max(n[1] for n in near) - min(n[0] for n in near) >= MIN_CLIMB + 20: want.add((x, y))
        log('kafelki z drogami:', len(want), 'z', (x1 - x0 + 1) * (y1 - y0 + 1))
        # 2. pobieranie
        d12 = {(x >> 1, y >> 1) for x, y in want}
        list(net.map(lambda c: fetch(vurl(Z, *c), vec(Z, *c)), want)); log('drogi pobrane')
        list(net.map(lambda c: fetch(dem_url(12, *c), dem(12, *c)), d12)); log('wysokości pobrane:', len(d12))
        # 3. obliczenia
        saddles = [q for r in cpu.map(road_tile, want, chunksize=64) for q in r]; 
        saddles = [[*q, True] for q in saddles]
        extra = [[tx(lon, Z), ty(lat, Z), n, h, False] for lon, lat, n, h in geonames(net)]
        k = 1 / (40075016.7 / 2 ** Z * math.cos(math.radians(50)))
        for q in saddles:       # przy podwójnej nazwie w OSM („Furcowa/Ochotnicka”) lepsza jest ta z GeoNames
            if '/' in q[2].replace(' / ', ''): q[2] = next((e[2] for e in extra if math.hypot(q[0] - e[0], q[1] - e[1]) < 300 * k), q[2])
        extra = [q for q in extra if all(math.hypot(q[0] - a[0], q[1] - a[1]) > 600 * k for a in saddles)]
        log('drogi na siatce, przełęcze z OSM:', len(saddles), 'i z GeoNames:', len(extra)); saddles += extra
        blocks = [(x, y) for x in range(x0, x1 + 1, CHUNK) for y in range(y0, y1 + 1, CHUNK) if any((x + i, y + j) in want for i in range(CHUNK) for j in range(CHUNK))]
        jobs = [(x, y, {(i, j) for i in range(x - PAD, x + CHUNK + PAD) for j in range(y - PAD, y + CHUNK + PAD) if (i, j) in want},
                 [q for q in saddles if x <= q[0] < x + CHUNK and y <= q[1] < y + CHUNK]) for x, y in blocks]
        tops = [p for r in cpu.map(chunk, jobs) for p in r]; log('kandydaci:', len(tops))
        # 4. odstęp między punktami, najpierw przełęcze, potem największe podjazdy
        m = lambda y: 40075016.7 / 2 ** Z * math.cos(math.radians(lat_of(y, Z)))
        tops.sort(key=lambda p: (not p[6], -p[3])); keep, cells = [], {}
        for p in tops:
            s = SPACING / m(p[1]); c = (int(p[0] / s), int(p[1] / s))
            if all(math.hypot(p[0] - q[0], p[1] - q[1]) >= s for i in (-1, 0, 1) for j in (-1, 0, 1) for q in cells.get((c[0] + i, c[1] + j), ())):
                keep.append(p); cells.setdefault(c, []).append(p)
        log('po odsianiu:', len(keep))
        # 5. nazwy z kafelków z14 wokół punktów
        near = {(int(p[0] * 2 + i), int(p[1] * 2 + j)) for p in keep for i in (-.45, .45) for j in (-.45, .45)}
        list(net.map(lambda c: fetch(vurl(14, *c), vec(14, *c)), near)); log('kafelki z nazwami:', len(near))
        poi = {}
        for r in cpu.map(names, near, chunksize=32):
            for q in r: poi.setdefault((int(q[0] * 2), int(q[1] * 2)), []).append(q)
    out = []
    for x, y, ele, climb, length, arms, pas in keep:
        k = m(y); c = (int(x * 2), int(y * 2))
        around = sorted(((math.hypot(q[0] - x, q[1] - y) * k, *q[2:]) for i in (-1, 0, 1) for j in (-1, 0, 1) for q in poi.get((c[0] + i, c[1] + j), ())), key=lambda q: q[0])
        def first(kinds, r, named=True): return next((q for q in around if q[0] <= r and q[1] in kinds and (q[2] or not named)), None)
        kind = 'koniec' if arms <= 1 else 'droga'
        peak = first(('peak', 'volcano'), 200)
        if pas: kind, best = 'przelecz', (0, 'saddle', *pas)
        elif peak: kind, best = 'szczyt', peak
        else: best = None
        name = best[2] if best else next((q[2] for q in (first(('alpine_hut', 'viewpoint'), 300), first(('peak',), 700), first(('place',), 1800)) if q), '')
        h = best[3] if best and best[3] and abs(best[3] - ele) < 40 else ele
        out.append([round(lon_of(x, Z), 5), round(lat_of(y, Z), 5), round(h), round(climb), kind, name.split(' / ')[0].split(' (')[0]])
    json.dump(out, open(f'{WORK}/punkty.json', 'w'), ensure_ascii=False, separators=(',', ':'))
    log('zapisano', len(out))

if __name__ == '__main__': main()
