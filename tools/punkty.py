#!/usr/bin/env python3
"""Wylicza wysokie punkty dostępne drogą (przełęcze, końce dróg, szczyty) w całej Europie i zapisuje je jako kafelki punkty/{z}/{x}/{y}.pbf.

Dane: drogi, szczyty i przełęcze z kafelków OpenFreeMap (OpenStreetMap), wysokości z Terrain Tiles, granice z Natural Earth,
dodatkowe przełęcze z GeoNames przez Open-Meteo (część przełęczy jest w OSM oznaczona tylko na drodze i nie trafia do kafelków).
Użycie: pip install numpy scipy pillow requests mapbox-vector-tile
        python3 tools/punkty.py KATALOG_ROBOCZY [lon_min lat_min lon_max lat_max]
Cała Europa to ok. 900 tys. kafelków (15-20 GB pobierania) i ponad godzina liczenia. Wyniki pośrednie zostają w katalogu
roboczym, więc przerwane uruchomienie można wznowić tym samym poleceniem.
"""
import gzip, io, json, math, os, shutil, sys, threading, time, urllib.parse
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import numpy as np
import requests
from PIL import Image, ImageDraw
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import dijkstra

WORK = sys.argv[1]
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'punkty')
BBOX = [float(v) for v in sys.argv[2:6]] or [-32, 27, 41, 71.5]
SKIP = {'Russia'}               # kraje Europy pominięte, bo nie mieszczą się w BBOX
Z, PX = 13, 160                 # kafelki dróg i rozdzielczość siatki: ok. 20 m na komórkę w Polsce
CHUNK, PAD = 8, 3               # liczymy blokami 8x8 kafelków z zakładką 3 kafelków (ok. 9 km)
SIZE = CHUNK * PX
MIN_CLIMB = 100                 # najmniejsze przewyższenie podjazdu [m]
MIN_GRADE = .03                 # podjazd musi mieć średnio co najmniej 3%
MAX_DIST = 9000                 # jak daleko w dół drogą szukamy początku podjazdu [m]
PEAK_R = 700                    # punkt musi być najwyższy na drogach w tym promieniu [m]
SPACING, PASS_SPACING = 900, 300        # najmniejszy odstęp między punktami i między dwiema przełęczami [m]
ROADS = {'motorway', 'trunk', 'primary', 'secondary', 'tertiary', 'minor', 'service', 'track'}
# Najmniejsze przewyższenie pokazywane na danym przybliżeniu; ta sama skala jest w filtrze warstwy w index.html
LEVELS = {4: 1200, 5: 900, 6: 600, 7: 500, 8: 400, 9: 0}
PASS_BONUS = 150

def tx(lon, z): return (lon + 180) / 360 * 2 ** z
def ty(lat, z): return (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * 2 ** z
def lon_of(x, z): return x / 2 ** z * 360 - 180
def lat_of(y, z): return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / 2 ** z))))
def meters(y): return 40075016.7 / 2 ** Z * math.cos(math.radians(lat_of(y, Z)))      # szerokość kafelka z13

local = threading.local()
def get(url):
    if not hasattr(local, 's'):
        local.s = requests.Session(); local.s.headers['User-Agent'] = 'Mozilla/5.0 (podjazdy)'
    for k in range(6):
        try:
            r = local.s.get(url, timeout=30)
            if r.status_code in (404, 204): return b''
            if r.status_code == 200: return gzip.decompress(r.content) if r.content[:2] == b'\x1f\x8b' else r.content
        except requests.RequestException: pass
        time.sleep(1 + 3 * k)
    raise RuntimeError('nie da się pobrać ' + url)
def cached(name, make):
    """Wynik kroku zapisany w katalogu roboczym."""
    path = f'{WORK}/{name}.json'
    if os.path.exists(path): return json.load(open(path))
    data = make(); tmp = f'{path}.{os.getpid()}'
    json.dump(data, open(tmp, 'w'), ensure_ascii=False); os.replace(tmp, path)
    return data
def tiles_url(): return json.loads(get('https://tiles.openfreemap.org/planet'))['tiles'][0]
def vec(z, x, y): return get(cached('url', tiles_url).replace('{z}', str(z)).replace('{x}', str(x)).replace('{y}', str(y)))
def dem(z, x, y):
    data = get(f'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png')
    if not data: return np.zeros((256, 256), np.float32)
    a = np.asarray(Image.open(io.BytesIO(data)).convert('RGB')).astype(np.float32)
    return a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768
def decode(data, *layers):
    """Czyta tylko potrzebne warstwy: kafelek to ciąg rekordów (tag 0x1a, długość, warstwa), a warstwa zawiera nazwę (tag 0x0a)."""
    import mapbox_vector_tile
    i, keep = 0, b''
    while i < len(data):
        j, size, shift = i + 1, 0, 0
        while True:
            size |= (data[j] & 127) << shift; shift += 7; j += 1
            if data[j - 1] < 128: break
        body = data[j:j + size]
        if data[i] != 0x1a: raise ValueError('uszkodzony kafelek')
        if any(b'\x0a' + bytes([len(l)]) + l.encode() in body[:40] for l in layers): keep += data[i:j + size]
        i = j + size
    return mapbox_vector_tile.decode(keep, default_options={'y_coord_down': True}) if keep else {}
def lines(g):
    return [g['coordinates']] if g['type'] == 'LineString' else g['coordinates'] if g['type'] == 'MultiLineString' else []
def title(p):
    """Nazwa po polsku albo w oryginale; inne alfabety w zapisie łacińskim."""
    name = p.get('name') or ''
    if not name.isascii() and any(ord(c) > 0x24f and c.isalpha() for c in name): name = p.get('name:latin') or p.get('name_en') or p.get('name_int') or name
    return (p.get('name:pl') or name).split(';')[0].strip()

def usable(p):
    c = p.get('class')
    if c not in ROADS or p.get('access') == 'no' or p.get('bicycle') == 'no' or p.get('surface') == 'unpaved': return False
    if c == 'track': return p.get('surface') == 'paved'
    return p.get('service') not in ('driveway', 'parking_aisle', 'drive-through')

def find_tiles():
    """Kafelki z13 na lądzie Europy, w których okolicy różnica wysokości sięga MIN_CLIMB."""
    x0, x1, y0, y1 = int(tx(BBOX[0], 9)), int(tx(BBOX[2], 9)), int(ty(BBOX[3], 9)), int(ty(BBOX[1], 9)); nx, ny = (x1 - x0 + 1) * 16, (y1 - y0 + 1) * 16
    im = Image.new('1', (nx, ny)); dr = ImageDraw.Draw(im)
    for f in json.loads(get('https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_admin_0_countries.geojson'))['features']:
        p, g = f['properties'], f['geometry']
        if (p['CONTINENT'] != 'Europe' or p['ADMIN'] in SKIP) and p['ADMIN'] not in ('Cyprus', 'Northern Cyprus'): continue
        for poly in [g['coordinates']] if g['type'] == 'Polygon' else g['coordinates']:
            dr.polygon([(tx(a, Z) - x0 * 16, ty(max(-80, min(84, b)), Z) - y0 * 16) for a, b in poly[0]], fill=1)
    land = ndimage.binary_dilation(np.asarray(im), np.ones((3, 3)))
    lo, hi = np.full((ny, nx), 9e9), np.full((ny, nx), -9e9)
    todo = [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1) if land[(y - y0) * 16:(y - y0 + 1) * 16, (x - x0) * 16:(x - x0 + 1) * 16].any()]
    with ThreadPoolExecutor(24) as net:
        for (x, y), a in zip(todo, net.map(lambda c: dem(9, *c), todo)):
            a = np.maximum(a, 0).reshape(16, 16, 16, 16); j, i = (y - y0) * 16, (x - x0) * 16
            lo[j:j + 16, i:i + 16], hi[j:j + 16, i:i + 16] = a.min((1, 3)), a.max((1, 3))
    y, x = np.nonzero(land & (ndimage.maximum_filter(hi, 3) - ndimage.minimum_filter(lo, 3) >= MIN_CLIMB))
    blocks = {}
    for a, b in zip((x + x0 * 16).tolist(), (y + y0 * 16).tolist()): blocks.setdefault(f'{a // CHUNK}_{b // CHUNK}', []).append([a, b])
    return blocks

def roads(args):
    """Drogi bloku 8x8 kafelków na siatce, z wysokością każdej komórki drogi. Zwraca nazwane przełęcze."""
    key, tiles = args; X, Y = map(int, key.split('_')); sad = f'{WORK}/s/{key}.json'
    if os.path.exists(sad): return json.load(open(sad))
    x0, y0, saddles = X * CHUNK, Y * CHUNK, []
    grid = np.zeros((SIZE, SIZE), bool)
    with ThreadPoolExecutor(6) as net:
        half = {(x >> 1, y >> 1) for x, y in tiles}
        heights = {c: net.submit(dem, 12, *c) for c in half}
        for (x, y), data in zip(tiles, net.map(lambda c: vec(Z, *c), tiles)):
            tile = decode(data, 'transportation', 'mountain_peak'); L = tile.get('transportation')
            if L:
                im = Image.new('1', (PX, PX)); dr = ImageDraw.Draw(im); k = PX / L['extent']
                for f in L['features']:
                    if usable(f['properties']):
                        for l in lines(f['geometry']): dr.line([(a * k, b * k) for a, b in l], fill=1)
                grid[(y - y0) * PX:(y - y0 + 1) * PX, (x - x0) * PX:(x - x0 + 1) * PX] = np.asarray(im)
            L = tile.get('mountain_peak')
            for f in L['features'] if L else []:
                p, g = f['properties'], f['geometry']
                if p.get('class') != 'saddle' or g['type'] != 'Point' or not title(p): continue
                a, b = g['coordinates'][0] / L['extent'], g['coordinates'][1] / L['extent']
                if 0 <= a < 1 and 0 <= b < 1: saddles.append([x + a, y + b, title(p), p.get('ele')])
        big = np.zeros((CHUNK // 2 * 256,) * 2, np.float32)
        for (u, v), a in heights.items():
            i, j = (u - x0 // 2) * 256, (v - y0 // 2) * 256; big[j:j + 256, i:i + 256] = a.result()
    ry, rx = np.nonzero(grid)
    ele = ndimage.map_coordinates(big, [(ry + .5) / PX * 128 - .5, (rx + .5) / PX * 128 - .5], order=1, mode='nearest')
    if len(ry): np.savez_compressed(f'{WORK}/r/{key}.npz', road=np.packbits(grid), ele=np.round((ele + 500) * 10).astype(np.uint16))
    json.dump(saddles, open(sad + '.tmp', 'w')); os.replace(sad + '.tmp', sad)
    return saddles

def tops(args):
    """Najwyższe punkty dróg w bloku kafelków, z długością i wysokością najlepszego podjazdu."""
    key, saddles = args; X, Y = map(int, key.split('_')); path = f'{WORK}/t/{key}.json'
    if os.path.exists(path): return json.load(open(path))
    if not os.path.exists(f'{WORK}/r/{key}.npz'): return []
    full = np.full((3 * SIZE,) * 2, -9999, np.float32)
    for j in range(3):
        for i in range(3):
            f = f'{WORK}/r/{X + i - 1}_{Y + j - 1}.npz'
            if not os.path.exists(f): continue
            d = np.load(f); m = np.unpackbits(d['road'])[:SIZE * SIZE].reshape(SIZE, SIZE).astype(bool)
            full[j * SIZE:(j + 1) * SIZE, i * SIZE:(i + 1) * SIZE][m] = d['ele'].astype(np.float32) / 10 - 500
    cut = (CHUNK - PAD) * PX; grid = full[cut:-cut, cut:-cut].copy(); del full
    x0, y0 = X * CHUNK - PAD, Y * CHUNK - PAD; road = grid > -9000
    ry, rx = np.nonzero(road); ele = grid[ry, rx]
    cell = meters((Y + .5) * CHUNK) / PX
    r = round(PEAK_R / cell); yy, xx = np.ogrid[-r:r + 1, -r:r + 1]; disk = yy ** 2 + xx ** 2 <= r * r
    # szybkie maksimum po kwadracie, potem dokładnie po kole
    sq = ndimage.maximum_filter(grid, size=2 * round(r * .7) + 1)
    lo, hi = PAD * PX, (PAD + CHUNK) * PX
    cand = np.nonzero((ele >= sq[ry, rx]) & (ry >= lo) & (ry < hi) & (rx >= lo) & (rx < hi))[0]
    idx = np.full(road.shape, -1, np.int32); idx[ry, rx] = np.arange(len(ry))
    good, w = [], round(5000 / cell)
    for c in cand:
        a, b = ry[c], rx[c]; near = grid[max(0, a - r):a + r + 1, max(0, b - r):b + r + 1]
        if near.shape == disk.shape and near[disk].max() > ele[c]: continue
        win = grid[max(0, a - w):a + w, max(0, b - w):b + w]
        if ele[c] - win[win > -9000].min() >= MIN_CLIMB: good.append((c, None))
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
    out = []
    if good:
        # graf komórek drogi: sąsiedzi w 8 kierunkach
        I, J, W = [], [], []
        for dy, dx in ((0, 1), (1, 0), (1, 1), (1, -1)):
            a = idx[:road.shape[0] - dy, max(0, -dx):road.shape[1] - max(0, dx)]; b = idx[dy:, max(0, dx):road.shape[1] + min(0, dx)]
            m = (a >= 0) & (b >= 0); I.append(a[m]); J.append(b[m]); W.append(np.full(m.sum(), cell * math.hypot(dx, dy) * 1.02))
        G = coo_matrix((np.concatenate(W), (np.concatenate(I), np.concatenate(J))), shape=(len(ry),) * 2).tocsr()
    q = math.ceil(130 / cell) + 1
    for c, saddle in good:
        d = dijkstra(G, directed=False, indices=c, limit=MAX_DIST)
        ok = np.isfinite(d) & (d > 0)
        drop = np.where(ok & (ele[c] - ele >= MIN_GRADE * d), ele[c] - ele, 0)
        k = drop.argmax()
        if drop[k] < MIN_CLIMB: continue
        # koniec drogi: w pierścieniu 80-130 m od punktu droga odchodzi tylko w jedną stronę
        ring = np.nonzero(ok & (d > 80) & (d < 130))[0]; lab = np.zeros((2 * q + 1,) * 2, bool)
        lab[ry[ring] - ry[c] + q, rx[ring] - rx[c] + q] = True
        out.append([x0 + (rx[c] + .5) / PX, y0 + (ry[c] + .5) / PX, float(ele[c]), float(drop[k]), int(ndimage.label(lab, np.ones((3, 3)))[1]), saddle])
    json.dump(out, open(path + '.tmp', 'w')); os.replace(path + '.tmp', path)
    return out

def geonames():
    """Przełęcze z GeoNames. API oddaje najwyżej 100 wyników, więc pytamy kolejnymi literami."""
    def ask(a):
        word, country = a
        u = 'https://geocoding-api.open-meteo.com/v1/search?' + urllib.parse.urlencode({'name': word, 'count': 100, 'language': 'pl', 'format': 'json', 'countryCode': country})
        return a, json.loads(get(u)).get('results', [])
    base = [('Przełęcz', 'PL'), ('Sedlo', 'SK'), ('Sedlo', 'CZ')]
    found, todo = {}, base + [(w + ' ' + l, c) for w, c in base for l in 'ABCDEFGHIJKLMNOPRSTUWZŁŚŻČŠŽ']
    with ThreadPoolExecutor(8) as net:
        while todo:
            nxt = []
            for (word, c), res in net.map(ask, todo):
                for q in res:
                    if q.get('feature_code') == 'PASS': found[q['id']] = [q['longitude'], q['latitude'], q['name'], q.get('elevation')]
                if len(res) == 100 and len(word.split()) == 2 and len(word.split()[1]) == 1: nxt += [(word + l, c) for l in 'aeiouyrlnłó']
            todo = nxt
    return list(found.values())

def labels(x, y):
    """Nazwane szczyty, schroniska i miejscowości z kafelka z14."""
    out, t = [], decode(vec(14, x, y), 'mountain_peak', 'place', 'poi')
    for layer in ('mountain_peak', 'place', 'poi'):
        L = t.get(layer)
        for f in L['features'] if L else []:
            p, g = f['properties'], f['geometry']
            if g['type'] != 'Point' or not title(p): continue
            kind = {'mountain_peak': p.get('class'), 'place': 'place', 'poi': p.get('subclass')}[layer]
            if kind not in ('peak', 'volcano', 'place', 'alpine_hut', 'viewpoint', 'wilderness_hut'): continue
            if layer == 'place' and p.get('class') not in ('town', 'village', 'hamlet', 'suburb', 'quarter', 'neighbourhood', 'isolated_dwelling', 'locality'): continue
            a, b = g['coordinates']
            if 0 <= a < L['extent'] and 0 <= b < L['extent']: out.append([(x + a / L['extent']) / 2, (y + b / L['extent']) / 2, kind, title(p), p.get('ele')])
    return out

def named(args):
    """Rodzaj i nazwa punktów jednego bloku."""
    key, points = args; path = f'{WORK}/n/{key}.json'
    known = json.load(open(path)) if os.path.exists(path) else {}
    need = {(int(p[0] * 2 + i), int(p[1] * 2 + j)) for p in points if not p[5] for i in (-.45, .45) for j in (-.45, .45)}
    todo = [c for c in need if f'{c[0]}_{c[1]}' not in known]
    if todo:
        with ThreadPoolExecutor(6) as net: known.update((f'{c[0]}_{c[1]}', r) for c, r in zip(todo, net.map(lambda c: labels(*c), todo)))
        json.dump(known, open(path + '.tmp', 'w'), ensure_ascii=False); os.replace(path + '.tmp', path)
    out = []
    for x, y, ele, climb, arms, pas in points:
        k = meters(y); u, v = int(x * 2), int(y * 2)
        around = sorted(((math.hypot(q[0] - x, q[1] - y) * k, *q[2:]) for i in (-1, 0, 1) for j in (-1, 0, 1) for q in known.get(f'{u + i}_{v + j}', ())), key=lambda q: q[0])
        first = lambda kinds, r: next((q for q in around if q[0] <= r and q[1] in kinds), None)
        kind, best = 'koniec' if arms <= 1 else 'droga', first(('peak', 'volcano'), 200)
        if pas: kind, best = 'przelecz', (0, 'saddle', *pas)
        elif best: kind = 'szczyt'
        name = best[2] if best else next((q[2] for q in (first(('alpine_hut', 'viewpoint'), 300), first(('peak',), 700), first(('place',), 1800)) if q), '')
        try: h = float(best[3]) if best and best[3] else ele
        except ValueError: h = ele
        out.append([x, y, round(h if abs(h - ele) < 40 else ele), round(climb), kind, name.split(' / ')[0].split(' (')[0]])
    return out

def write(points):
    """Zapisuje punkty jako kafelki wektorowe, na małych przybliżeniach tylko największe podjazdy."""
    import mapbox_vector_tile
    if os.path.isdir(OUT): shutil.rmtree(OUT)
    n = size = 0
    for z, least in LEVELS.items():
        groups = {}
        for x, y, h, climb, kind, name in points:
            if climb + PASS_BONUS * (kind == 'przelecz') < least: continue
            u, v = x / 2 ** (Z - z), y / 2 ** (Z - z)
            groups.setdefault((int(u), int(v)), []).append({'geometry': f'POINT({int(u % 1 * 8192)} {int(v % 1 * 8192)})', 'properties': {'h': h, 'climb': climb, 'kind': kind, 'name': name}})
        for (u, v), feats in groups.items():
            os.makedirs(f'{OUT}/{z}/{u}', exist_ok=True)
            data = mapbox_vector_tile.encode([{'name': 'punkty', 'features': feats}], default_options={'extents': 8192, 'y_coord_down': True})
            open(f'{OUT}/{z}/{u}/{v}.pbf', 'wb').write(data); n += 1; size += len(data)
    return n, size

def main():
    for d in 'rstn': os.makedirs(f'{WORK}/{d}', exist_ok=True)
    t = time.time(); log = lambda *a: print(f'[{time.time() - t:5.0f} s]', *a, flush=True)
    def run(f, jobs, workers, what):
        out, step = [], max(1, len(jobs) // 20)
        with ProcessPoolExecutor(workers) as cpu:
            for i, r in enumerate(cpu.map(f, jobs)):
                out += r
                if i % step == step - 1 and len(jobs) > 200: log(what, f'{i + 1}/{len(jobs)}')
        return out
    cached('url', tiles_url)
    blocks = cached('kafelki', find_tiles); log('kafelki z drogami:', sum(map(len, blocks.values())), 'bloki:', len(blocks))
    # pobieranie głównie czeka na sieć, więc procesów jest więcej niż rdzeni
    saddles = run(roads, list(blocks.items()), 3 * os.cpu_count(), 'drogi')
    near, extra = {}, [[tx(lon, Z), ty(lat, Z), n, h, False] for lon, lat, n, h in cached('geonames', geonames)]
    for q in extra: near.setdefault((int(q[0]), int(q[1])), []).append(q)
    drop = set()
    for i, q in enumerate(saddles):
        k = meters(q[1]); saddles[i] = [*q, True]
        for e in (e for a in (-1, 0, 1) for b in (-1, 0, 1) for e in near.get((int(q[0]) + a, int(q[1]) + b), ())):
            far = math.hypot(q[0] - e[0], q[1] - e[1]) * k
            if far < 600: drop.add(id(e))
            # przy podwójnej nazwie w OSM („Furcowa/Ochotnicka”) lepsza jest ta z GeoNames
            if far < 300 and '/' in q[2].replace(' / ', ''): saddles[i][2] = e[2]
    extra = [e for e in extra if id(e) not in drop]; log('przełęcze z OSM:', len(saddles), 'i z GeoNames:', len(extra))
    per = {}
    for q in saddles + extra: per.setdefault(f'{int(q[0]) // CHUNK}_{int(q[1]) // CHUNK}', []).append(q)
    found = run(tops, [(k, per.get(k, [])) for k in blocks], os.cpu_count(), 'podjazdy'); log('kandydaci:', len(found))
    # odstęp między punktami, najpierw przełęcze, potem największe podjazdy
    found.sort(key=lambda p: (not p[5], -p[3])); keep, cells = {}, {}
    for p in found:
        k = meters(p[1]); u, v = int(p[0]), int(p[1]); n = math.ceil(SPACING / k)
        if all(math.hypot(p[0] - q[0], p[1] - q[1]) * k >= (PASS_SPACING if p[5] and q[5] else SPACING) for i in range(-n, n + 1) for j in range(-n, n + 1) for q in cells.get((u + i, v + j), ())):
            keep.setdefault(f'{u // CHUNK}_{v // CHUNK}', []).append(p); cells.setdefault((u, v), []).append(p)
    log('po odsianiu:', sum(map(len, keep.values())))
    points = run(named, list(keep.items()), 3 * os.cpu_count(), 'nazwy')
    json.dump([[round(lon_of(p[0], Z), 5), round(lat_of(p[1], Z), 5), *p[2:]] for p in points], open(f'{WORK}/punkty.json', 'w'), ensure_ascii=False, separators=(',', ':'))
    n, size = write(points); log('punkty:', len(points), 'kafelki:', n, 'MB:', round(size / 1e6, 1))

if __name__ == '__main__': main()
