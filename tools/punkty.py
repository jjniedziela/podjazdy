#!/usr/bin/env python3
"""Wylicza wysokie punkty dostępne drogą (przełęcze, końce dróg, szczyty) w całej Europie i podjazdy na nie, i zapisuje je jako
kafelki punkty/{z}/{x}/{y}.pbf oraz nazwy dla wyszukiwarki nazwy/{dwie litery}.json.

Dane: drogi, szczyty i przełęcze z kafelków OpenFreeMap (OpenStreetMap), wysokości z Terrain Tiles, granice z Natural Earth,
dodatkowe przełęcze z GeoNames przez Open-Meteo (część przełęczy jest w OSM oznaczona tylko na drodze i nie trafia do kafelków).
Użycie: pip install numpy scipy pillow requests mapbox-vector-tile
        python3 tools/punkty.py KATALOG_ROBOCZY [lon_min lat_min lon_max lat_max]
Cała Europa to ok. 900 tys. kafelków (ok. 20 GB pobierania i tyle samo miejsca na dysku) i ponad godzina liczenia. Kafelki
(v, d) i wyniki kroków (r, s, t, n, c, f) zostają w katalogu roboczym, więc przerwane uruchomienie można wznowić tym samym
poleceniem, a po zmianie obliczeń wystarczy usunąć katalogi r, s, t, c i f.
"""
import gzip, io, json, math, os, re, shutil, sys, threading, time, unicodedata, urllib.parse
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import numpy as np
import requests
from PIL import Image, ImageDraw
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import dijkstra

WORK = sys.argv[1]
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'punkty')
NAMES = os.path.join(os.path.dirname(OUT), 'nazwy')
BBOX = [float(v) for v in sys.argv[2:6]] or [-32, 27, 41, 71.5]
SKIP = {'Russia'}               # kraje Europy pominięte, bo nie mieszczą się w BBOX
Z, PX = 13, 160                 # kafelki dróg i rozdzielczość siatki: ok. 20 m na komórkę w Polsce
CHUNK, PAD = 8, 3               # liczymy blokami 8x8 kafelków z zakładką 3 kafelków (ok. 9 km)
SIZE = CHUNK * PX
SANE = -20, 3500                 # wysokości dróg poza tym zakresem to błędy danych albo dna kopalni [m]
MIN_CLIMB = 100                 # najmniejsze przewyższenie podjazdu [m]
MIN_GRADE = .03                 # podjazd musi mieć średnio co najmniej 3%
MAX_DIST = 9000                 # jak daleko w dół drogą szukamy początku podjazdu [m]
PEAK_R = 700                    # punkt musi być najwyższy na drogach w tym promieniu [m]
SPACING, PASS_SPACING = 900, 300        # najmniejszy odstęp między punktami i między dwiema przełęczami [m]
FAR = 30000                     # gdy podjazd sięga granicy MAX_DIST, szukamy jego początku aż tak daleko [m]
VALLEY = .025                   # do podjazdu należy tylko odcinek stromszy niż tyle, jak w climbs() w index.html
# Przejście między sąsiednimi komórkami stromsze niż 30-50% to zwykle skrót między serpentynami, więc liczy się tyle, ile droga o nachyleniu 8%
SHORTCUT, HAIRPIN = (.3, .5), .08
LEAST = 60                      # najmniejsze przewyższenie głównego podjazdu, bo bez płaskiego dojazdu bywa mniejsze niż MIN_CLIMB
SIDES, SIDE = 3, .35            # najwięcej podjazdów na jeden punkt i najmniejsza część przewyższenia największego z nich
ROADS = {'trunk', 'primary', 'secondary', 'tertiary', 'minor', 'service', 'track'}
# Najmniejsze przewyższenie pokazywane na danym przybliżeniu; ta sama skala jest w filtrze warstwy w index.html
LEVELS = {4: 1200, 5: 900, 6: 600, 7: 500, 8: 400, 9: 0}
PASS_BONUS = 150
HARD, GAP = .5, 10              # punkt jest asfaltowy, gdy twardą drogą da się pokonać tę część najlepszego podjazdu; metr innej drogi liczy się za tyle metrów
# Początki nazw przełęczy w GeoNames i przełęcze alpejskie, których nazwa zaczyna się od nazwy własnej (API szuka tylko po początku)
PASS_WORDS = {'PL': 'Przełęcz', 'SK': 'Sedlo', 'CZ': 'Sedlo', 'SI': 'Prelaz,Sedlo', 'HR': 'Prijevoj,Prelaz', 'BA': 'Prijevoj,Prevoj,Prelaz', 'RS': 'Prevoj,Prelaz', 'ME': 'Prevoj,Prelaz',
              'RO': 'Pasul', 'BG': 'Prohod,Prokhod', 'AL': 'Qafa', 'IT': 'Passo,Colle,Valico,Sella,Forcella', 'FR': "Col de,Col du,Col des,Col d',Col de la,Port de", 'ES': 'Puerto de,Puerto del,Collado de,Coll de,Alto de',
              'PT': 'Portela', 'CH': 'Passo,Col de,Col du,Pass', 'AT': 'Pass'}
ALPS = '''Furkapass Grimselpass Nufenenpass Julierpass Flüelapass Albulapass Berninapass Splügenpass Oberalppass Lukmanierpass Brünigpass Jaunpass Simplonpass Malojapass Ofenpass Klausenpass Sustenpass
Pragelpass Glaubenbielenpass Glaubenbergpass Gurnigelpass Ibergeregg Sattelegg Schwägalppass Wolfgangpass Lenzerheidepass Passwang Hulftegg Ächerlipass Brennerpass Jaufenpass Penserjoch Gerlospass Reschenpass Arlbergpass
Flexenpass Hochtannbergpass Bielerhöhe Furkajoch Faschinajoch Hahntennjoch Fernpass Plöckenpass Nassfeldpass Wurzenpass Loiblpass Seebergsattel Radstädter_Tauernpass Katschbergpass Sölkpass Pötschenpass Gaberl Pyhrnpass
Präbichl Semmering Gailbergsattel Filzensattel Dientner_Sattel Würzjoch Karerpass Mendelpass Gampenjoch Riedbergpass Oberjoch Sudelfeld'''.split()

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
def stored(path, make):
    """Pobrany kafelek zapisany w katalogu roboczym."""
    if os.path.exists(path): return open(path, 'rb').read()
    data = make(); tmp = f'{path}.{os.getpid()}'
    open(tmp, 'wb').write(data); os.replace(tmp, path)
    return data
def vec(z, x, y): return get(cached('url', tiles_url).replace('{z}', str(z)).replace('{x}', str(x)).replace('{y}', str(y)))
def dem(z, x, y):
    data = stored(f'{WORK}/d/{z}_{x}_{y}.png', lambda: get(f'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png'))
    if not data: return np.zeros((256, 256), np.float32)
    a = np.asarray(Image.open(io.BytesIO(data)).convert('RGB')).astype(np.float32)
    return a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768
def pick(data, *layers):
    """Zostawia tylko potrzebne warstwy: kafelek to ciąg rekordów (tag 0x1a, długość, warstwa), a warstwa zawiera nazwę (tag 0x0a)."""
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
    return keep
def decode(data):
    import mapbox_vector_tile
    return mapbox_vector_tile.decode(data, default_options={'y_coord_down': True}) if data else {}
def lines(g):
    return [g['coordinates']] if g['type'] == 'LineString' else g['coordinates'] if g['type'] == 'MultiLineString' else []
CYRILLIC = dict(zip('абвгґдеєжзиіїйклмнопрстуфхцчшщъыьэюяёјљњћђџѓќѕ', 'a b w g g d e je ż z i i ji j k l m n o p r s t u f ch c cz sz szt a y  e ju ja jo j lj nj ć đ dż g k dz'.split(' ')))
GREEK = {'ου': 'u', 'μπ': 'b', 'ντ': 'd', 'γκ': 'g', 'γγ': 'ng', 'αι': 'e', 'ει': 'i', 'οι': 'i', **dict(zip('αβγδεζηθικλμνξοπρσςτυφχψω', 'a w g d e z i th i k l m n x o p r s s t i f ch ps o'.split()))}
CYRILLIC_EN = dict(zip('абвгґдеєжзиіїйклмнопрстуфхцчшщъыьэюяёјљњћђџѓќѕ', 'a b v g g d e ye zh z i i yi y k l m n o p r s t u f kh ts ch sh sht a y  e yu ya yo j lj nj ć đ dž gj kj dz'.split(' ')))
GREEK_EN = {'ου': 'ou', 'μπ': 'b', 'ντ': 'd', 'γκ': 'g', 'γγ': 'ng', **dict(zip('αβγδεζηθικλμνξοπρσςτυφχψω', 'a v g d e z i th i k l m n x o p r s s t y f ch ps o'.split()))}
def latin(name, CYRILLIC=CYRILLIC, GREEK=GREEK):
    """Zapis łaciński dla nazw, które w danych go nie mają."""
    if not any('\u0370' <= c <= '\u052f' for c in name): return name
    greek = lambda w: ''.join(c for c in unicodedata.normalize('NFD', w) if c != '\u0301')
    out = []
    for word in name.split(' '):
        w, i, t = greek(word.lower()) if any('\u0370' <= c <= '\u03ff' for c in word) else word.lower(), 0, ''
        while i < len(w):
            n = 2 if w[i:i + 2] in GREEK else 1
            t += GREEK.get(w[i:i + n], CYRILLIC.get(w[i], w[i])); i += n
        out.append(t[:1].upper() + t[1:] if word[:1].isupper() else t)
    return ' '.join(out)
def short(name, *alphabets):
    """Jedna nazwa z kilku: „Jouf de Sela - Passo Sella - Sellajoch” to „Passo Sella”."""
    name = name.split(' / ')[0].split(' (')[0]
    return latin(next((q for q in name.split(' - ') if q.startswith('Passo ')), name), *alphabets)
def title(p):
    """Nazwa po polsku albo w oryginale; inne alfabety w zapisie łacińskim. Inna nazwa angielska jest dopisana po tabulatorze."""
    name = p.get('name') or ''
    if not name.isascii() and any(ord(c) > 0x24f and c.isalpha() for c in name): name = p.get('name:latin') or p.get('name_en') or p.get('name_int') or name
    pl, en = ((p.get(k) or name).split(';')[0].strip() for k in ('name:pl', 'name:en'))
    return pl if pl == en else f'{pl}\t{en}'
def both(name):
    """Gotowe nazwy: polska i angielska."""
    pl, _, en = name.partition('\t')
    return short(pl), short(en or pl, CYRILLIC_EN, GREEK_EN)

def usable(p):
    c = p.get('class')
    if c not in ROADS or p.get('access') == 'no' or p.get('bicycle') == 'no' or p.get('surface') == 'unpaved': return False
    if c == 'track': return p.get('surface') == 'paved'
    if c == 'trunk' and p.get('expressway'): return False
    return p.get('service') not in ('driveway', 'parking_aisle', 'drive-through')

def hard(p):
    """Twarda nawierzchnia: opisana w OSM, a przy drogach głównych bez opisu założona."""
    return p.get('surface') == 'paved' or not p.get('surface') and p['class'] in ('trunk', 'primary', 'secondary', 'tertiary')
def draw(images, features, k):
    """Rysuje na obrazkach drogi odkryte, tunele i drogi twarde."""
    dr = [ImageDraw.Draw(i) for i in images]
    for f in features:
        if usable(f['properties']):
            on = [dr[f['properties'].get('brunnel') == 'tunnel']] + [dr[2]] * hard(f['properties'])
            for l in lines(f['geometry']):
                for d in on: d.line([(a * k, b * k) for a, b in l], fill=1)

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
    grid, dark, solid = np.zeros((3, SIZE, SIZE), bool)
    layers = lambda c: stored(f'{WORK}/v/{c[0]}_{c[1]}.pbf', lambda: pick(vec(Z, *c), 'transportation', 'mountain_peak'))
    with ThreadPoolExecutor(6) as net:
        half = {(x >> 1, y >> 1) for x, y in tiles}
        heights = {c: net.submit(dem, 12, *c) for c in half}
        for (x, y), data in zip(tiles, net.map(layers, tiles)):
            tile = decode(data); L = tile.get('transportation')
            if L:
                im = [Image.new('1', (PX, PX)) for _ in range(3)]; draw(im, L['features'], PX / L['extent'])
                at = slice((y - y0) * PX, (y - y0 + 1) * PX), slice((x - x0) * PX, (x - x0 + 1) * PX)
                grid[at] = np.asarray(im[0]) | np.asarray(im[1]); dark[at] = np.asarray(im[1]) & ~np.asarray(im[0]); solid[at] = np.asarray(im[2])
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
    if dark.any() and not dark[grid].all():
        # model terenu pokazuje nad tunelem górę, więc tunel dostaje wysokość najbliższej odkrytej drogi, zwykle swojego wylotu
        height = np.zeros(grid.shape, np.float32); height[ry, rx] = ele
        j, i = ndimage.distance_transform_edt(~(grid & ~dark), return_distances=False, return_indices=True)
        ele = np.where(dark[ry, rx], np.minimum(ele, height[j[ry, rx], i[ry, rx]]), ele)
    if len(ry): np.savez_compressed(f'{WORK}/r/{key}.npz', road=np.packbits(grid), dark=np.packbits(dark), hard=np.packbits(solid), ele=np.round((ele + 500) * 10).astype(np.uint16))
    json.dump(saddles, open(sad + '.tmp', 'w')); os.replace(sad + '.tmp', sad)
    return saddles

def window(X, Y, pad):
    """Drogi bloku i `pad` kafelków dookoła: wysokość, tunele, twarda nawierzchnia i położenie rogu."""
    n = math.ceil(pad / CHUNK); full, (dark, solid) = np.full(((2 * n + 1) * SIZE,) * 2, -9999, np.float32), np.zeros((2, (2 * n + 1) * SIZE, (2 * n + 1) * SIZE), bool)
    for j in range(2 * n + 1):
        for i in range(2 * n + 1):
            f = f'{WORK}/r/{X + i - n}_{Y + j - n}.npz'
            if not os.path.exists(f): continue
            d = np.load(f); m, at = np.unpackbits(d['road']).reshape(SIZE, SIZE).astype(bool), (slice(j * SIZE, (j + 1) * SIZE), slice(i * SIZE, (i + 1) * SIZE))
            dark[at], solid[at] = (np.unpackbits(d[k]).reshape(SIZE, SIZE) for k in ('dark', 'hard')); full[at][m] = d['ele'].astype(np.float32) / 10 - 500
    wrong = (full > -9000) & ((full < SANE[0]) | (full > SANE[1]))
    if wrong.any(): full[ndimage.maximum_filter(wrong, 2 * round(1000 / meters((Y + .5) * CHUNK) * PX) + 1)] = -9999      # wokół błędu wysokości też są zafałszowane
    cut = (n * CHUNK - pad) * PX; at = (slice(cut, len(full) - cut),) * 2
    return full[at].copy(), dark[at], solid[at], X * CHUNK - pad, Y * CHUNK - pad
def stretch(h, dh):
    """Długość drogi między komórkami odległymi o h, z poprawką na serpentyny; dobrana na 28 trasach z BRoutera."""
    s = np.abs(dh) / h; return h * (1 + np.clip((s - SHORTCUT[0]) / (SHORTCUT[1] - SHORTCUT[0]), 0, 1) * (np.maximum(s, SHORTCUT[0]) / HAIRPIN - 1))
def network(road, solid, idx, cell, ele=None):
    """Graf komórek drogi, sąsiedzi w 8 kierunkach. W drugim grafie droga inna niż twarda jest GAP razy dłuższa."""
    I, J, W = [], [], []
    for dy, dx in ((0, 1), (1, 0), (1, 1), (1, -1)):
        a = idx[:road.shape[0] - dy, max(0, -dx):road.shape[1] - max(0, dx)]; b = idx[dy:, max(0, dx):road.shape[1] + min(0, dx)]
        m = (a >= 0) & (b >= 0); I.append(a[m]); J.append(b[m]); W.append(np.full(m.sum(), cell * math.hypot(dx, dy) * 1.02))
    I, J, W = map(np.concatenate, (I, J, W)); firm = solid[road]
    V = GAP * W
    if ele is not None: W = stretch(W, ele[I] - ele[J])
    return (coo_matrix((w, (I, J)), shape=(len(firm),) * 2).tocsr() for w in (W, np.where(firm[I] & firm[J], W, np.maximum(W, V))))
def tops(args):
    """Najwyższe punkty dróg w bloku kafelków, z przewyższeniem najlepszego podjazdu i informacją, czy da się wjechać twardą drogą."""
    key, saddles = args; X, Y = map(int, key.split('_')); path = f'{WORK}/t/{key}.json'
    if os.path.exists(path): return json.load(open(path))
    if not os.path.exists(f'{WORK}/r/{key}.npz'): return []
    grid, dark, solid, x0, y0 = window(X, Y, PAD); road = grid > -9000
    # odcięte kawałki dróg bez żadnego podjazdu tylko zasłaniałyby prawdziwe punkty
    lab, n = ndimage.label(road, np.ones((3, 3))); ids = np.arange(1, n + 1)
    flat = np.concatenate([[True], ndimage.maximum(grid, lab, ids) - ndimage.minimum(grid, lab, ids) < MIN_CLIMB]) if n else np.ones(1, bool)
    grid[flat[lab]] = -9999; road = grid > -9000
    if not road.any(): return []
    ry, rx = np.nonzero(road); ele = grid[ry, rx]
    cell = meters((Y + .5) * CHUNK) / PX
    r = round(PEAK_R / cell); yy, xx = np.ogrid[-r:r + 1, -r:r + 1]; disk = yy ** 2 + xx ** 2 <= r * r
    # szybkie maksimum po kwadracie, potem dokładnie po kole
    sq = ndimage.maximum_filter(grid, size=2 * round(r * .7) + 1)
    lo, hi = PAD * PX, (PAD + CHUNK) * PX
    cand = np.nonzero((ele >= sq[ry, rx]) & (ry >= lo) & (ry < hi) & (rx >= lo) & (rx < hi) & ~dark[ry, rx])[0]
    idx = np.full(road.shape, -1, np.int32); idx[ry, rx] = np.arange(len(ry))
    good, w = [], round(5000 / cell)
    for c in cand:
        a, b = ry[c], rx[c]; near = grid[max(0, a - r):a + r + 1, max(0, b - r):b + r + 1]
        if near.shape == disk.shape and near[disk].max() > ele[c]: continue
        win = grid[max(0, a - w):a + w, max(0, b - w):b + w]
        if ele[c] - win[win > -9000].min() >= MIN_CLIMB: good.append((c, None))
    # przełęcze liczą się zawsze, nawet gdy obok jest wyższa droga
    known = []
    for sx, sy, name, h, exact in sorted(saddles, key=lambda q: not q[4]):       # GeoNames uzupełnia tylko to, czego nie dało OSM
        if not exact and any(math.hypot(sx - q[0], sy - q[1]) * cell * PX < 600 for q in known): continue
        a, b = int((sy - y0) * PX), int((sx - x0) * PX); s = round((130 if exact else 650) / cell)
        qy, qx = np.nonzero((road & ~dark)[a - s:a + s + 1, b - s:b + s + 1])
        if not len(qy): continue
        cells = idx[a - s + qy, b - s + qx]; far = np.hypot(qy - s, qx - s) * cell
        # GeoNames podaje położenie z dokładnością do kilkuset metrów, więc dopasowujemy też wysokość
        k = far.argmin() if exact or h is None else (far + 5 * np.abs(ele[cells] - h)).argmin()
        if not exact and h is not None and abs(ele[cells[k]] - h) > 60: continue
        good.append((cells[k], (name, h if exact else None))); known.append((sx, sy))
    out = []
    if good: G, H = network(road, solid, idx, cell)
    q = math.ceil(130 / cell) + 1
    for c, saddle in good:
        def best(graph):
            d = dijkstra(graph, directed=False, indices=c, limit=MAX_DIST); ok = np.isfinite(d) & (d > 0)
            return d, ok, np.where(ok & (ele[c] - ele >= MIN_GRADE * d), ele[c] - ele, 0).max()
        d, ok, drop = best(G)
        if drop < MIN_CLIMB: continue
        # koniec drogi: w pierścieniu 80-130 m od punktu droga odchodzi tylko w jedną stronę
        ring = np.nonzero(ok & (d > 80) & (d < 130))[0]; lab = np.zeros((2 * q + 1,) * 2, bool)
        lab[ry[ring] - ry[c] + q, rx[ring] - rx[c] + q] = True
        out.append([x0 + (rx[c] + .5) / PX, y0 + (ry[c] + .5) / PX, float(ele[c]), float(drop), int(ndimage.label(lab, np.ones((3, 3)))[1]), saddle, int(best(H)[2] >= max(MIN_CLIMB, HARD * drop))])
    json.dump(out, open(path + '.tmp', 'w')); os.replace(path + '.tmp', path)
    return out

LEVEL = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz'
def sides(args):
    """Podjazdy na punkty jednego bloku, z każdej strony osobno: [x, y początku, długość, przewyższenie, profil]."""
    key, points, far = args; X, Y = map(int, key.split('_')); path = f'{WORK}/{"f" if far else "c"}/{key}.json'
    if os.path.exists(path): return [json.load(open(path))]
    tile = meters((Y + .5) * CHUNK); limit = FAR if far else MAX_DIST; cell = tile / PX
    grid, dark, solid, x0, y0 = window(X, Y, math.ceil(limit / tile) if far else PAD); road = grid > -9000
    idx = np.full(road.shape, -1, np.int32); idx[road] = np.arange(road.sum()); ry, rx = np.nonzero(road); ele = grid[road]; graphs = list(network(road, solid, idx, cell, ele)); place = np.zeros(len(ry), np.int32)
    out = []
    def climbs(c, graph):
        d, back = dijkstra(graph, directed=False, indices=c, limit=limit + 2000, return_predecessors=True)
        near = np.nonzero(np.isfinite(d))[0]; place[near] = np.arange(len(near)); top = place[c]
        up = np.where(back[near] >= 0, place[np.maximum(back[near], 0)], top)
        # prawdziwa długość wzdłuż wybranej drogi, bez kary za nawierzchnię
        h = np.hypot(ry[near] - ry[near[up]], rx[near] - rx[near[up]]) * cell * 1.02; d = np.zeros(len(near)); m = h > 0; d[m] = stretch(h[m], (ele[near] - ele[near[up]])[m]); ptr = up
        while True:
            d = d + d[ptr]; after = ptr[ptr]
            if (after == ptr).all(): break
            ptr = after
        gain = ele[c] - ele[near]; score = gain - VALLEY * d
        # początek ma być na dole podjazdu: od niego do każdego dalszego miejsca droga wznosi się średnio co najmniej o VALLEY
        low, ptr = score.copy(), up.copy()
        while True:
            low = np.maximum(low, low[ptr]); after = ptr[ptr]
            if (after == ptr).all(): break
            ptr = after
        good, taken, found = (gain >= LEAST) & (gain >= MIN_GRADE * d) & (d <= limit) & (score >= low - 5), np.zeros(len(near), bool), []; taken[top] = True
        while len(found) < SIDES:
            # miejsce, w którym droga z danej komórki dołącza do już wybranego podjazdu
            join = np.where(taken, np.arange(len(near)), up)
            while True:
                after = join[join]
                if (after == join).all(): break
                join = after
            ok = good & (d - d[join] >= .5 * d)
            if found: ok &= (gain >= max(MIN_CLIMB, SIDE * found[0][3])) & (gain - gain[join] >= .35 * gain)
            if not ok.any(): break
            way = [int(np.where(ok, score, -1e9).argmax())]
            while way[-1] != top: way.append(int(up[way[-1]]))
            taken[way] = True; q = near[way]; run = d[way[0]] - d[way]
            h = (np.interp(np.linspace(0, run[-1], 13)[1:-1], run, ele[q]) - ele[q[0]]) / gain[way[0]]
            found.append([x0 + (rx[q[0]] + .5) / PX, y0 + (ry[q[0]] + .5) / PX, float(run[-1]), float(gain[way[0]]), ''.join(LEVEL[round(61 * min(1, max(0, v)))] for v in h), False])
        # gdy przy granicy zasięgu droga dalej opada, prawdziwy dół może być jeszcze niżej
        edge = (d > .85 * limit) & (d <= limit)
        for w in found: w[5] = bool(edge.any() and score[edge].max() > .6 * (found[0][3] - VALLEY * found[0][2]))
        return found
    for p in points:
        c = idx[int((p[1] - y0) * PX), int((p[0] - x0) * PX)]
        firm = climbs(c, graphs[1]) if p[6] else []
        out.append(firm if firm and firm[0][3] >= HARD * p[3] else climbs(c, graphs[0]))
    json.dump(out, open(path + '.tmp', 'w')); os.replace(path + '.tmp', path)
    return [out]

def geonames():
    """Przełęcze z GeoNames. API oddaje najwyżej 100 wyników, więc pytamy kolejnymi literami."""
    def ask(a):
        word, country = a
        u = 'https://geocoding-api.open-meteo.com/v1/search?' + urllib.parse.urlencode({'name': word, 'count': 100, 'language': 'pl', 'format': 'json', 'countryCode': country})
        return a, json.loads(get(u)).get('results', [])
    base = [(w, c) for c, words in PASS_WORDS.items() for w in words.split(',')]; depth = {}
    found, todo = {}, base + [(n.replace('_', ' '), c) for n in ALPS for c in ('CH', 'AT', 'IT', 'DE')]
    with ThreadPoolExecutor(4) as net:
        while todo:
            nxt = []
            for (word, c), res in net.map(ask, todo):
                for q in res:
                    if q.get('feature_code') == 'PASS': found[q['id']] = [q['longitude'], q['latitude'], q['name'], q.get('elevation')]
                n = depth.get((word, c), 0)
                if len(res) == 100 and n < 2:
                    more = [(word + (' ' if n == 0 and not word.endswith("'") else '') + l, c) for l in ('abcdefghijklmnopqrstuvwyzłśżčšž' if n == 0 else 'aeiouyrlnhłó')]
                    depth.update((q, n + 1) for q in more); nxt += more
            todo = nxt
    return list(found.values())

def labels(x, y):
    """Nazwane szczyty, schroniska i miejscowości z kafelka z14."""
    out, t = [], decode(pick(vec(14, x, y), 'mountain_peak', 'place', 'poi'))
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
    for x, y, ele, climb, arms, pas, solid, ways in points:
        k = meters(y); u, v = int(x * 2), int(y * 2)
        around = sorted(((math.hypot(q[0] - x, q[1] - y) * k, *q[2:]) for i in (-1, 0, 1) for j in (-1, 0, 1) for q in known.get(f'{u + i}_{v + j}', ())), key=lambda q: q[0])
        first = lambda kinds, r: next((q for q in around if q[0] <= r and q[1] in kinds), None)
        kind, best = 'koniec' if arms <= 1 else 'droga', first(('peak', 'volcano'), 200)
        if pas: kind, best = 'przelecz', (0, 'saddle', *pas)
        elif best: kind = 'szczyt'
        name = best[2] if best else next((q[2] for q in (first(('alpine_hut', 'viewpoint'), 300), first(('peak',), 700), first(('place',), 1800)) if q), '')
        try: h = float(best[3]) if best and best[3] else ele
        except ValueError: h = ele
        out.append([x, y, round(h if abs(h - ele) < 40 else ele), round(climb), kind, *both(name), int(arms <= 1), solid,
                    ';'.join(f'{round((lon_of(a, Z) - lon_of(x, Z)) * 1e4)},{round((lat_of(b, Z) - lat_of(y, Z)) * 1e4)},{round(m / 100)},{round(g)},{v}' for a, b, m, g, v, _ in ways)])
    return out

def write(points):
    """Zapisuje punkty jako kafelki wektorowe, na małych przybliżeniach tylko największe podjazdy."""
    import mapbox_vector_tile
    if os.path.isdir(OUT): shutil.rmtree(OUT)
    n = size = 0
    for z, least in LEVELS.items():
        groups = {}
        for x, y, h, climb, kind, name, en, end, solid, ways in points:
            if climb + PASS_BONUS * (kind == 'przelecz') < least: continue
            u, v = x / 2 ** (Z - z), y / 2 ** (Z - z)
            groups.setdefault((int(u), int(v)), []).append({'geometry': f'POINT({int(u % 1 * 8192)} {int(v % 1 * 8192)})', 'properties': {'h': h, 'climb': climb, 'kind': kind, 'name': name, **({'en': en} if en != name else {}), **({'end': 1} if end else {}), **({'hard': 1} if solid else {}), **({'ways': ways} if ways else {}),
                # z daleka siatka kafelka jest zbyt rzadka, żeby trafić w drogę
                **({'at': f'{lon_of(x, Z):.5f},{lat_of(y, Z):.5f}'} if z < 8 else {})}})
        for (u, v), feats in groups.items():
            os.makedirs(f'{OUT}/{z}/{u}', exist_ok=True)
            data = mapbox_vector_tile.encode([{'name': 'punkty', 'features': feats}], default_options={'extents': 8192, 'y_coord_down': True})
            open(f'{OUT}/{z}/{u}/{v}.pbf', 'wb').write(data); n += 1; size += len(data)
    return n, size

COMMON = set('przelecz pass passo col colle colla monte mont mount pic pico piz punta alto puerto port sella sedlo prelaz prijevoj prevoj coll collado cima croix hala gora schronisko the la le les los las el il di de del della delle dei des du da do na pod nad'.split())
def words(name):
    """Słowa nazwy małymi literami bez znaków; to samo robi plain() w index.html."""
    name = ''.join(c for c in unicodedata.normalize('NFD', name.lower().translate(str.maketrans({'ł': 'l', 'ß': 'ss', 'ø': 'o', 'æ': 'ae', 'œ': 'oe', 'đ': 'd', 'ð': 'd', 'þ': 'th', 'ı': 'i', 'ə': 'e'}))) if not unicodedata.combining(c))
    return re.findall('[a-z0-9]+', name)
def index(points):
    """Nazwy dla wyszukiwarki, podzielone na pliki według dwóch pierwszych liter każdego słowa."""
    out = {}
    for x, y, h, climb, kind, name, en, end, solid, ways in points:
        if not name or climb < 300 and kind not in ('przelecz', 'szczyt'): continue
        every = {w for w in words(name) + words(en) if len(w) > 1}
        for k in {w[:2] for w in (every - COMMON or every)}:
            out.setdefault(k, []).append([name, en if en != name else '', round(lon_of(x, Z), 5), round(lat_of(y, Z), 5), h, climb, kind[0]])
    if os.path.isdir(NAMES): shutil.rmtree(NAMES)
    os.makedirs(NAMES)
    for k, rows in out.items(): json.dump(sorted(rows, key=lambda q: -q[5]), open(f'{NAMES}/{k}.json', 'w'), ensure_ascii=False, separators=(',', ':'))
    return len(out)

def main():
    for d in 'vdrstncf': os.makedirs(f'{WORK}/{d}', exist_ok=True)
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
    for i, q in enumerate(saddles):
        k = meters(q[1]); saddles[i] = [*q, True]; pl, *en = q[2].split('\t')
        for e in (e for a in (-1, 0, 1) for b in (-1, 0, 1) for e in near.get((int(q[0]) + a, int(q[1]) + b), ())):
            # przy podwójnej nazwie w OSM („Furcowa/Ochotnicka”) lepsza jest ta z GeoNames
            if math.hypot(q[0] - e[0], q[1] - e[1]) * k < 300 and '/' in pl.replace(' / ', ''): saddles[i][2] = '\t'.join([e[2].split('\t')[0], *en])
            if e[2] == pl: e[2] = q[2]          # angielska nazwa, której GeoNames nie podaje
    log('przełęcze z OSM:', len(saddles), 'i z GeoNames:', len(extra))
    per = {}
    for q in saddles + extra: per.setdefault(f'{int(q[0]) // CHUNK}_{int(q[1]) // CHUNK}', []).append(q)
    found = run(tops, [(k, per.get(k, [])) for k in blocks], os.cpu_count(), 'podjazdy'); log('kandydaci:', len(found))
    # odstęp między punktami, najpierw przełęcze, potem największe podjazdy
    found.sort(key=lambda p: (not p[5], -p[3])); keep, cells = {}, {}
    for p in found:
        k = meters(p[1]); u, v = int(p[0]), int(p[1]); n = math.ceil(SPACING / k)
        if all(math.hypot(p[0] - q[0], p[1] - q[1]) * k >= (PASS_SPACING if q[5] and (p[5] or p[2] > q[2] + 40) else SPACING) for i in range(-n, n + 1) for j in range(-n, n + 1) for q in cells.get((u + i, v + j), ())):
            keep.setdefault(f'{u // CHUNK}_{v // CHUNK}', []).append(p); cells.setdefault((u, v), []).append(p)
    log('po odsianiu:', sum(map(len, keep.values())))
    for far in (False, True):
        jobs = [(k, v, far) for k, v in ((k, [p for p in v if not far or any(w[5] for w in p[7])]) for k, v in keep.items()) if v]
        for (k, v, _), found in zip(jobs, run(sides, jobs, os.cpu_count(), 'dalekie początki' if far else 'początki')):
            for p, ways in zip(v, found): p[7:] = [ways]
        log('bloki z podjazdami' + (' dłuższymi niż zasięg:' if far else ':'), len(jobs))
    points = run(named, list(keep.items()), 3 * os.cpu_count(), 'nazwy')
    json.dump([[round(lon_of(p[0], Z), 5), round(lat_of(p[1], Z), 5), *p[2:]] for p in points], open(f'{WORK}/punkty.json', 'w'), ensure_ascii=False, separators=(',', ':'))
    log('pliki z nazwami:', index(points)); n, size = write(points); log('punkty:', len(points), 'kafelki:', n, 'MB:', round(size / 1e6, 1))

if __name__ == '__main__': main()
