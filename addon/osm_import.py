from concurrent.futures import ThreadPoolExecutor
import json
import math
from math import isfinite
import re
from ssl import PROTOCOL_TLS_CLIENT
from urllib.parse import urlencode
from urllib.request import Request, urlopen


OVERPASS_URL = 'https://overpass-api.de/api/interpreter'
SATELLITE_TILE_URL = (
    'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'
)
SATELLITE_ATTRIBUTION = 'Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community'
GEOREFERENCE_KEY = 'dsc_osm_georeference'
REFERENCE_KEY = 'dsc_osm_reference'
MAX_RESPONSE_BYTES = 32 * 1024 * 1024
MAX_TILE_BYTES = 4 * 1024 * 1024
MAX_SATELLITE_ZOOM = 18
MAX_SATELLITE_TILES = 64
WEB_MERCATOR_MAX_LAT = 85.05112878
WEB_MERCATOR_ORIGIN_SHIFT = 20037508.342789244
SATELLITE_Z_OFFSET = -0.05
DEFAULT_BUILDING_HEIGHT = 9.0
BUILDING_LEVEL_HEIGHT = 3.0


def parse_bounds(values):
    south, west, north, east = (float(value) for value in values)
    if not (-90 <= south < north <= 90 and -180 <= west < east <= 180):
        raise ValueError('Use increasing south/north and west/east bounds within WGS84; '
                         'boxes crossing the antimeridian are not supported.')
    if north - south > 1 or east - west > 1:
        raise ValueError('The bounding box must span at most 1 degree per side.')
    return south, west, north, east


def local_georeference(bounds):
    south, west, north, east = bounds
    return (f'+proj=tmerc +lat_0={(south + north) / 2} +lon_0={(west + east) / 2} '
            '+k=1 +x_0=0 +y_0=0 +datum=WGS84 +units=m +no_defs +type=crs')


def make_transformer(georeference):
    from pyproj import Transformer

    return Transformer.from_crs('EPSG:4326', georeference, always_xy=True)


def make_mercator_transformer(georeference):
    from pyproj import Transformer

    return Transformer.from_crs('EPSG:3857', georeference, always_xy=True)


def _make_ssl_context():
    import truststore

    return truststore.SSLContext(PROTOCOL_TLS_CLIENT)


def download_osm_data(bounds, include_roads=True, include_buildings=True):
    clauses = []
    bbox = ','.join(map(str, bounds))
    if include_roads:
        clauses.append(f'way["highway"]({bbox});')
    if include_buildings:
        clauses.append(f'way["building"]["building"!="no"]({bbox});')
    if not clauses:
        return []
    query = f'[out:json][timeout:20];({"".join(clauses)});out geom;'
    request = Request(OVERPASS_URL, data=urlencode({'data': query}).encode('ascii'),
                      headers={'User-Agent': 'Blender Driving Scenario Creator',
                               'Accept': 'application/json'})
    with urlopen(request, timeout=30, context=_make_ssl_context()) as response:
        payload = response.read(MAX_RESPONSE_BYTES + 1)
    if len(payload) > MAX_RESPONSE_BYTES:
        raise ValueError('The OSM response is too large. Try a smaller bounding box.')
    result = json.loads(payload)
    if result.get('remark'):
        raise ValueError(f'Overpass reported an incomplete result: {result["remark"]}')
    return result['elements']


def project_highways(elements, transformer):
    vertices, edges = [], []
    node_indices = {}
    seen_edges = set()
    for element in elements:
        if element['type'] != 'way' or 'highway' not in element.get('tags', {}):
            continue
        previous = None
        for node_id, point in zip(element['nodes'], element['geometry'], strict=True):
            if point is None:
                previous = None
                continue
            index = node_indices.get(node_id)
            if index is None:
                east, north = transformer.transform(point['lon'], point['lat'], errcheck=True)
                index = node_indices[node_id] = len(vertices)
                vertices.append((east, north, 0.0))
            if previous is not None and previous != index:
                edge = (min(previous, index), max(previous, index))
                if edge not in seen_edges:
                    edges.append(edge)
                    seen_edges.add(edge)
            previous = index
    return vertices, edges


def building_height(tags):
    height = re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*(m|ft)?\s*', tags.get('height', ''))
    if height:
        meters = float(height[1]) * (0.3048 if height[2] == 'ft' else 1.0)
        if isfinite(meters) and meters > 0:
            return meters
    try:
        levels = float(tags.get('building:levels', ''))
    except ValueError:
        return DEFAULT_BUILDING_HEIGHT
    meters = levels * BUILDING_LEVEL_HEIGHT
    return meters if isfinite(meters) and meters > 0 else DEFAULT_BUILDING_HEIGHT


def project_buildings(elements, transformer):
    vertices, faces = [], []
    count = 0
    for element in elements:
        if element['type'] != 'way' or element.get('tags', {}).get('building') in (None, 'no'):
            continue
        points = element.get('geometry', [])
        if len(points) < 4 or points[0] != points[-1] or any(point is None for point in points):
            continue
        ring = []
        for point in points[:-1]:
            xy = transformer.transform(point['lon'], point['lat'], errcheck=True)
            if not ring or xy != ring[-1]:
                ring.append(xy)
        if len(ring) > 1 and ring[0] == ring[-1]:
            ring.pop()
        if len(ring) < 3 or len(set(ring)) != len(ring):
            continue
        origin_x, origin_y = ring[0]
        area = sum((first[0] - origin_x) * (second[1] - origin_y)
                   - (second[0] - origin_x) * (first[1] - origin_y)
                   for first, second in zip(ring, ring[1:] + ring[:1]))
        if abs(area) < 1e-8:
            continue
        if area < 0:
            ring.reverse()
        height = building_height(element['tags'])
        start, size = len(vertices), len(ring)
        vertices.extend((east, north, 0.0) for east, north in ring)
        vertices.extend((east, north, height) for east, north in ring)
        bottom = list(range(start, start + size))
        top = list(range(start + size, start + 2 * size))
        faces.extend((bottom[::-1], top))
        for index in range(size):
            next_index = (index + 1) % size
            faces.append((bottom[index], bottom[next_index], top[next_index], top[index]))
        count += 1
    return vertices, faces, count


def lonlat_to_tile_xy(lon, lat, zoom):
    n = 1 << zoom
    fx = (lon + 180.0) / 360.0 * n
    lat_rad = math.radians(lat)
    fy = (1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n
    return fx, fy


def tile_xy_to_mercator(fx, fy, zoom):
    n = float(1 << zoom)
    mx = (fx / n) * 2.0 * WEB_MERCATOR_ORIGIN_SHIFT - WEB_MERCATOR_ORIGIN_SHIFT
    my = WEB_MERCATOR_ORIGIN_SHIFT - (fy / n) * 2.0 * WEB_MERCATOR_ORIGIN_SHIFT
    return mx, my


def choose_satellite_tiles(bounds, max_zoom=MAX_SATELLITE_ZOOM, max_tiles=MAX_SATELLITE_TILES):
    south, west, north, east = bounds
    if south < -WEB_MERCATOR_MAX_LAT or north > WEB_MERCATOR_MAX_LAT:
        raise ValueError(f'Satellite imagery requires latitude within ±{WEB_MERCATOR_MAX_LAT:.2f}°.')
    for zoom in range(max_zoom, 0, -1):
        n = 1 << zoom
        fx_min, fy_max = lonlat_to_tile_xy(west, south, zoom)
        fx_max, fy_min = lonlat_to_tile_xy(east, north, zoom)
        x0 = max(0, int(math.floor(fx_min)))
        x1 = min(n - 1, max(x0, int(math.ceil(fx_max)) - 1))
        y0 = max(0, int(math.floor(fy_min)))
        y1 = min(n - 1, max(y0, int(math.ceil(fy_max)) - 1))
        if (x1 - x0 + 1) * (y1 - y0 + 1) <= max_tiles:
            return {
                'zoom': zoom,
                'x0': x0, 'x1': x1, 'y0': y0, 'y1': y1,
                'fx_min': fx_min, 'fx_max': fx_max, 'fy_min': fy_min, 'fy_max': fy_max,
            }
    raise ValueError('Bounding box is too large for satellite tile download.')


def download_satellite_tiles(bounds):
    tile_spec = choose_satellite_tiles(bounds)
    zoom = tile_spec['zoom']
    ssl_context = _make_ssl_context()
    coords = [
        (tx, ty)
        for ty in range(tile_spec['y0'], tile_spec['y1'] + 1)
        for tx in range(tile_spec['x0'], tile_spec['x1'] + 1)
    ]

    def fetch(coord):
        tx, ty = coord
        url = SATELLITE_TILE_URL.format(z=zoom, x=tx, y=ty)
        request = Request(url, headers={'User-Agent': 'Blender Driving Scenario Creator',
                                        'Accept': 'image/*'})
        with urlopen(request, timeout=30, context=ssl_context) as response:
            data = response.read(MAX_TILE_BYTES + 1)
        if not data or len(data) > MAX_TILE_BYTES:
            raise ValueError(f'Invalid satellite tile payload for {zoom}/{tx}/{ty}.')
        return coord, data

    with ThreadPoolExecutor(max_workers=min(8, len(coords))) as pool:
        tiles = dict(pool.map(fetch, coords))
    return tile_spec, tiles


def crop_pixel_bounds(tile_spec, tile_width, tile_height):
    cols = tile_spec['x1'] - tile_spec['x0'] + 1
    rows = tile_spec['y1'] - tile_spec['y0'] + 1
    canvas_w = cols * tile_width
    canvas_h = rows * tile_height

    px0 = max(0, min(canvas_w - 1, int(math.floor((tile_spec['fx_min'] - tile_spec['x0']) * tile_width))))
    px1 = max(px0 + 1, min(canvas_w, int(math.ceil((tile_spec['fx_max'] - tile_spec['x0']) * tile_width))))
    top_py0 = max(0, min(canvas_h - 1, int(math.floor((tile_spec['fy_min'] - tile_spec['y0']) * tile_height))))
    top_py1 = max(top_py0 + 1, min(canvas_h, int(math.ceil((tile_spec['fy_max'] - tile_spec['y0']) * tile_height))))

    bot_py0 = canvas_h - top_py1
    bot_py1 = canvas_h - top_py0

    fx0 = tile_spec['x0'] + px0 / tile_width
    fx1 = tile_spec['x0'] + px1 / tile_width
    fy_north = tile_spec['y0'] + top_py0 / tile_height
    fy_south = tile_spec['y0'] + top_py1 / tile_height
    mx_min, my_max = tile_xy_to_mercator(fx0, fy_north, tile_spec['zoom'])
    mx_max, my_min = tile_xy_to_mercator(fx1, fy_south, tile_spec['zoom'])
    return (px0, px1, bot_py0, bot_py1), (mx_min, my_min, mx_max, my_max)


def project_satellite_grid(mercator_bounds, mercator_transformer, cols, rows, z_offset=SATELLITE_Z_OFFSET):
    mx_min, my_min, mx_max, my_max = mercator_bounds
    grid_x = max(4, cols)
    grid_y = max(4, rows)
    vertices = []
    uvs = []
    for j in range(grid_y + 1):
        v = j / grid_y
        my = my_min + v * (my_max - my_min)
        for i in range(grid_x + 1):
            u = i / grid_x
            mx = mx_min + u * (mx_max - mx_min)
            east, north = mercator_transformer.transform(mx, my, errcheck=True)
            vertices.append((east, north, z_offset))
            uvs.append((u, v))
    faces = []
    stride = grid_x + 1
    for j in range(grid_y):
        for i in range(grid_x):
            v00 = j * stride + i
            v10 = v00 + 1
            v11 = v00 + stride + 1
            v01 = v00 + stride
            faces.append((v00, v10, v11, v01))
    return vertices, faces, uvs