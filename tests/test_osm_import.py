import json
from io import BytesIO
from types import SimpleNamespace
from urllib.parse import parse_qs
import xml.etree.ElementTree as ET

import bpy
import pytest

from addon import osm_import
from addon.export import DSC_OT_export


@pytest.mark.parametrize('bounds', [
    ('-0.01', '179.99', '0.01', '-179.99'),
    ('0.01', '11.99', '-0.01', '12.01'),
    ('nan', '11.99', '0.01', '12.01'),
    ('0', '11', '2', '12'),
])
def test_rejects_invalid_bounds(bounds):
    with pytest.raises(ValueError):
        osm_import.parse_bounds(bounds)


def test_download_uses_overpass_bbox_order(monkeypatch):
    def respond(request, timeout, context):
        assert request.get_method() == 'POST'
        assert request.get_header('Accept') == 'application/json'
        assert timeout == 30
        assert context.check_hostname
        query = parse_qs(request.data.decode('ascii'))['data'][0]
        assert 'way["highway"](-0.01,11.99,0.01,12.01);' in query
        assert 'way["building"]["building"!="no"](-0.01,11.99,0.01,12.01);' in query
        return BytesIO(json.dumps({'elements': []}).encode('utf-8'))

    monkeypatch.setattr(osm_import, 'urlopen', respond)
    assert osm_import.download_osm_data((-0.01, 11.99, 0.01, 12.01)) == []


def test_download_filters_requested_osm_layers(monkeypatch):
    queries = []

    def respond(request, timeout, context):
        del timeout, context
        queries.append(parse_qs(request.data.decode('ascii'))['data'][0])
        return BytesIO(json.dumps({'elements': []}).encode('utf-8'))

    monkeypatch.setattr(osm_import, 'urlopen', respond)
    osm_import.download_osm_data((-0.01, 11.99, 0.01, 12.01), include_roads=False, include_buildings=True)
    osm_import.download_osm_data((-0.01, 11.99, 0.01, 12.01), include_roads=True, include_buildings=False)
    assert osm_import.download_osm_data((-0.01, 11.99, 0.01, 12.01), include_roads=False, include_buildings=False) == []
    assert len(queries) == 2
    assert 'way["highway"]' not in queries[0] and 'way["building"]' in queries[0]
    assert 'way["highway"]' in queries[1] and 'way["building"]' not in queries[1]


def test_operator_layer_defaults(catalog_scene):
    del catalog_scene
    props = bpy.ops.dsc.import_osm.get_rna_type().properties
    bounds = osm_import.parse_bounds((
        props['south'].default, props['west'].default,
        props['north'].default, props['east'].default,
    ))
    assert bounds == (48.17355, 11.5887, 48.18, 11.5977)
    assert props['import_satellite'].default is True
    assert props['import_buildings'].default is True
    assert props['import_roads'].default is False
    assert props['add_sun'].default is True


def test_cancels_when_no_layers_selected(catalog_scene):
    del catalog_scene
    with pytest.raises(RuntimeError, match='Select at least one data layer'):
        bpy.ops.dsc.import_osm(
            south='-0.01', west='11.99', north='0.01', east='12.01',
            import_satellite=False, import_buildings=False, import_roads=False,
        )


def _make_png_tile_bytes(tmp_path, width=16, height=16, color=(0.2, 0.6, 0.3, 1.0)):
    img = bpy.data.images.new('tmp_tile', width=width, height=height, alpha=False)
    try:
        img.pixels.foreach_set([c for _ in range(width * height) for c in color])
        path = tmp_path / 'tile.png'
        img.filepath_raw = str(path)
        img.file_format = 'PNG'
        img.save()
        return path.read_bytes()
    finally:
        bpy.data.images.remove(img)


def test_imports_satellite_only_without_overpass(catalog_scene, monkeypatch, tmp_path):
    tile_bytes = _make_png_tile_bytes(tmp_path)
    bounds = (48.855, 2.350, 48.857, 2.353)
    tile_spec = osm_import.choose_satellite_tiles(bounds)
    tiles = {
        (tx, ty): tile_bytes
        for ty in range(tile_spec['y0'], tile_spec['y1'] + 1)
        for tx in range(tile_spec['x0'], tile_spec['x1'] + 1)
    }

    def fail_overpass(*args, **kwargs):
        raise AssertionError('Overpass should not be called when roads and buildings are disabled')

    monkeypatch.setattr(osm_import, 'download_osm_data', fail_overpass)
    monkeypatch.setattr(osm_import, 'download_satellite_tiles', lambda b: (tile_spec, tiles))

    result = bpy.ops.dsc.import_osm(
        south=str(bounds[0]), west=str(bounds[1]), north=str(bounds[2]), east=str(bounds[3]),
        import_satellite=True, import_buildings=False, import_roads=False, add_sun=False,
    )
    assert result == {'FINISHED'}
    collection = catalog_scene.collection.children['OSM Reference']
    assert list(collection.objects.keys()) == ['OSM Satellite']
    obj = collection.objects['OSM Satellite']
    assert obj[osm_import.REFERENCE_KEY]
    assert 'satellite_attribution' in obj
    assert len(obj.data.uv_layers) == 1
    assert len(obj.data.materials) == 1
    tex_nodes = [n for n in obj.data.materials[0].node_tree.nodes if n.type == 'TEX_IMAGE']
    assert len(tex_nodes) == 1
    assert tex_nodes[0].image is not None
    assert tex_nodes[0].image.packed_file is not None
    assert {round(v.co.z, 4) for v in obj.data.vertices} == {osm_import.SATELLITE_Z_OFFSET}
    xs = [v.co.x for v in obj.data.vertices]
    ys = [v.co.y for v in obj.data.vertices]
    assert min(xs) < 0.0 < max(xs)
    assert min(ys) < 0.0 < max(ys)
    assert all(poly.normal.z > 0.99 for poly in obj.data.polygons)

    ordinary = bpy.data.objects.new('Ordinary scene object', None)
    catalog_scene.collection.objects.link(ordinary)
    exported = []
    exporter = SimpleNamespace(directory=tmp_path,
                               export_mesh=lambda path: exported.extend(bpy.context.selected_objects))
    DSC_OT_export.export_static_scene_model(exporter)
    assert exported == [ordinary]


@pytest.mark.parametrize('tags, expected', [
    ({'height': '12.5 m', 'building:levels': '2'}, 12.5),
    ({'height': '30 ft'}, 9.144),
    ({'height': 'unknown', 'building:levels': '4'}, 12.0),
    ({'building:levels': 'nan'}, 9.0),
    ({}, 9.0),
])
def test_building_height(tags, expected):
    assert osm_import.building_height(tags) == pytest.approx(expected)


def building_way():
    return {'type': 'way', 'tags': {'building': 'yes', 'height': '12 m'},
            'geometry': [{'lon': lon, 'lat': lat} for lon, lat in
                         [(12.0, 0.0), (12.0, 0.001), (12.001, 0.001), (12.001, 0.0), (12.0, 0.0)]]}


def test_imports_buildings_without_roads(catalog_scene, monkeypatch):
    building = building_way()
    open_way = dict(building, geometry=building['geometry'][:-1])
    monkeypatch.setattr(osm_import, 'download_osm_data', lambda bounds, **kwargs: [building, open_way])
    assert bpy.ops.dsc.import_osm(
        south='-0.01', west='11.99', north='0.01', east='12.01',
        import_satellite=False, import_buildings=True, import_roads=False,
    ) == {'FINISHED'}
    collection = catalog_scene.collection.children['OSM Reference']
    assert list(collection.objects.keys()) == ['OSM Buildings']
    obj = collection.objects['OSM Buildings']
    assert obj[osm_import.REFERENCE_KEY]
    assert len(obj.data.vertices) == 8
    assert len(obj.data.polygons) == 6
    assert {vertex.co.z for vertex in obj.data.vertices} == {0.0, 12.0}
    assert any(tuple(vertex.co) == (0.0, 0.0, 0.0) for vertex in obj.data.vertices)
    assert obj.data.polygons[0].normal.z == -1.0
    assert obj.data.polygons[1].normal.z == 1.0


def test_imports_reference_in_shared_meter_coordinates(catalog_scene, monkeypatch, tmp_path):
    def way(nodes, *points):
        return {'type': 'way', 'nodes': nodes, 'tags': {'highway': 'residential'},
                'geometry': [{'lon': lon, 'lat': lat} for lon, lat in points]}

    responses = iter([
        [way([1, 2], (12.0, 0.0), (12.01, 0.0)),
         way([2, 1], (12.01, 0.0), (12.0, 0.0)),
         way([1, 3], (12.0, 0.0), (12.0, 0.005)), building_way()],
        [way([2, 4], (12.01, 0.0), (12.02, 0.0))],
    ])
    monkeypatch.setattr(osm_import, 'download_osm_data', lambda bounds, **kwargs: next(responses))
    assert bpy.ops.dsc.import_osm(
        south='-0.01', west='11.99', north='0.01', east='12.01',
        import_satellite=False, import_buildings=True, import_roads=True, add_sun=False,
    ) == {'FINISHED'}
    georeference = catalog_scene[osm_import.GEOREFERENCE_KEY]
    assert '+proj=tmerc' in georeference
    collection = catalog_scene.collection.children['OSM Reference']
    first = collection.objects['OSM Roads']
    assert 'OSM Buildings' in collection.objects
    assert len(first.data.edges) == 2
    assert len(first.data.vertices) == 3
    assert tuple(first.data.vertices[0].co) == (0.0, 0.0, 0.0)
    assert tuple(first.data.vertices[1].co) == pytest.approx((1113.1949, 0.0, 0.0), abs=0.001)
    assert tuple(first.data.vertices[2].co) == pytest.approx((0.0, 552.8714, 0.0), abs=0.001)

    assert bpy.ops.dsc.import_osm(
        south='-0.01', west='12.01', north='0.01', east='12.03',
        import_satellite=False, import_buildings=False, import_roads=True, add_sun=False,
    ) == {'FINISHED'}
    assert catalog_scene[osm_import.GEOREFERENCE_KEY] == georeference
    second = collection.objects['OSM Roads.001']
    assert second.data.vertices[0].co == first.data.vertices[1].co

    ordinary = bpy.data.objects.new('Ordinary scene object', None)
    catalog_scene.collection.objects.link(ordinary)
    exported = []
    exporter = SimpleNamespace(directory=tmp_path,
                               export_mesh=lambda path: exported.extend(bpy.context.selected_objects))
    DSC_OT_export.export_static_scene_model(exporter)
    assert exported == [ordinary]


def test_adds_sun_light_only_when_missing(catalog_scene, monkeypatch):
    monkeypatch.setattr(osm_import, 'download_osm_data', lambda bounds, **kwargs: [building_way()])

    def sun_lights():
        return [
            obj for obj in catalog_scene.objects
            if obj.type == 'LIGHT' and obj.data is not None and obj.data.type == 'SUN'
        ]

    # A non-sun light (e.g. Blender's default point light) should not block adding a sun.
    point_data = bpy.data.lights.new('Point', type='POINT')
    point_obj = bpy.data.objects.new('Point', point_data)
    catalog_scene.collection.objects.link(point_obj)

    assert bpy.ops.dsc.import_osm(
        south='-0.01', west='11.99', north='0.01', east='12.01',
        import_satellite=False, import_buildings=True, import_roads=False, add_sun=False,
    ) == {'FINISHED'}
    assert sun_lights() == []

    assert bpy.ops.dsc.import_osm(
        south='-0.01', west='11.99', north='0.01', east='12.01',
        import_satellite=False, import_buildings=True, import_roads=False, add_sun=True,
    ) == {'FINISHED'}
    suns = sun_lights()
    assert len(suns) == 1
    assert suns[0].name == 'Sun'
    assert suns[0].data.name.startswith('Sun')
    assert tuple(suns[0].rotation_euler) == (0.0, 0.0, 0.0)
    assert suns[0].name not in catalog_scene.collection.objects
    child_collections = [c for c in catalog_scene.collection.children if suns[0].name in c.objects]
    assert len(child_collections) == 1
    assert child_collections[0].name.startswith('Collection')

    # Second import with add_sun=True should not duplicate the existing sun light.
    assert bpy.ops.dsc.import_osm(
        south='-0.01', west='11.99', north='0.01', east='12.01',
        import_satellite=False, import_buildings=True, import_roads=False, add_sun=True,
    ) == {'FINISHED'}
    assert len(sun_lights()) == 1


def test_exports_georeference_to_opendrive_when_set(catalog_scene, monkeypatch, tmp_path):
    exporter = SimpleNamespace(
        directory=tmp_path,
        dsc_export_filename='bdsc_export',
        model_reference_extension='osgb',
        openmaterial_export=False,
        link_lanes=lambda roads: None,
    )
    DSC_OT_export.export_openscenario(exporter)
    xodr_path = tmp_path / 'xodr' / 'bdsc_export.xodr'
    header = ET.parse(xodr_path).getroot().find('header')
    assert header is not None
    assert header.find('geoReference') is None

    monkeypatch.setattr(osm_import, 'download_osm_data', lambda bounds, **kwargs: [building_way()])
    assert bpy.ops.dsc.import_osm(
        south='-0.01', west='11.99', north='0.01', east='12.01',
        import_satellite=False, import_buildings=True, import_roads=False, add_sun=False,
    ) == {'FINISHED'}

    DSC_OT_export.export_openscenario(exporter)
    header = ET.parse(xodr_path).getroot().find('header')
    geo_ref = header.find('geoReference')
    assert geo_ref is not None
    assert geo_ref.text == catalog_scene[osm_import.GEOREFERENCE_KEY]


def test_switches_viewport_shading_to_rendered_after_import(catalog_scene, monkeypatch):
    del catalog_scene
    view3d_spaces = [
        area.spaces.active
        for area in bpy.context.screen.areas
        if area.type == 'VIEW_3D' and area.spaces.active is not None
    ]
    assert view3d_spaces
    for space in view3d_spaces:
        space.shading.type = 'SOLID'

    monkeypatch.setattr(osm_import, 'download_osm_data', lambda bounds, **kwargs: [building_way()])
    assert bpy.ops.dsc.import_osm(
        south='-0.01', west='11.99', north='0.01', east='12.01',
        import_satellite=False, import_buildings=True, import_roads=False, add_sun=False,
    ) == {'FINISHED'}

    assert all(space.shading.type == 'RENDERED' for space in view3d_spaces)