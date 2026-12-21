"""Exercise real Blender geometry and both delivered glTF encodings."""
import json
from pathlib import Path
import struct
from types import SimpleNamespace, MethodType

import bpy
from jsonschema import Draft7Validator
from mathutils import Matrix, Vector
import pytest

from addon import bl_info, openmaterial as om
from addon.entity_trailer import DSC_OT_entity_trailer
from .test_entity_car_topology import vehicle_probe
from .test_entity_pedestrian_geometry import pedestrian_probe

SCHEMA = json.loads((Path(__file__).parent / 'schemas/openmaterial-1.1.0/asset_schema.json').read_text())


@pytest.fixture
def scene():
    previous = bpy.context.window.scene
    scene = bpy.data.scenes.new('OpenMATERIAL test')
    bpy.context.window.scene = scene
    yield scene
    bpy.context.window.scene = previous
    for obj in list(scene.objects):
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if isinstance(data, bpy.types.Mesh) and not data.users:
            bpy.data.meshes.remove(data)
    bpy.data.scenes.remove(scene)


def options(tmp_path, format='glb'):
    return SimpleNamespace(directory=str(tmp_path), mesh_file_type=format,
                           openmaterial_author='Test author', openmaterial_license='CC0-1.0',
                           openmaterial_copyright='Test copyright')


def mesh_object(scene, name, vertices, faces, materials=None):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    if materials:
        for name in dict.fromkeys(materials):
            mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
            mesh.materials.append(mat)
        for poly, name in zip(mesh.polygons, materials):
            poly.material_index = mesh.materials.find(name)
    return obj


def entity(scene, subtype):
    probe = pedestrian_probe(subtype) if subtype in {'adult', 'child'} else vehicle_probe(subtype)
    if subtype == 'semiTrailer':
        probe.get_vertices_edges_faces = MethodType(DSC_OT_entity_trailer.get_vertices_edges_faces, probe)
        probe.get_wheel_configs = MethodType(DSC_OT_entity_trailer.get_wheel_configs, probe)
    vertices, _, faces = probe.get_vertices_edges_faces()
    names = [('entity_detail_' + m[0]) if m else 'paint' for m in probe.get_face_materials()]
    obj = mesh_object(scene, subtype, vertices, faces, names)
    obj['dsc_category'] = 'OpenSCENARIO'
    obj['dsc_type'] = 'entity'
    obj['entity_type'] = 'pedestrian' if subtype in {'adult', 'child'} else 'vehicle'
    obj['entity_subtype'] = subtype
    if obj['entity_type'] == 'vehicle':
        for name, position, vertices, _, faces in probe.get_wheel_configs():
            wheel = mesh_object(scene, name, vertices, faces)
            wheel.parent = obj
            wheel.location = position
        for component in probe.get_additional_meshes() or ():
            name, (vertices, _, faces, assignments) = component
            part = mesh_object(scene, name, vertices, faces,
                               ['entity_detail_' + m[0] if m else 'paint' for m in assignments])
            part.parent = obj
    obj.location = (20, 10, 2)
    obj.rotation_euler.z = .6
    bpy.context.view_layer.update()
    return obj


def read_gltf(path):
    if path.suffix == '.glb':
        raw = path.read_bytes()
        magic, version, length = struct.unpack_from('<4sII', raw)
        assert (magic, version, length) == (b'glTF', 2, len(raw))
        size, kind = struct.unpack_from('<II', raw, 12)
        assert kind == 0x4E4F534A
        return json.loads(raw[20:20 + size])
    return json.loads(path.read_text())


def test_classification_inheritance_conflicts_and_missing(scene):
    a = bpy.data.collections.new('Grp_Terrain')
    b = bpy.data.collections.new('Grp_Buildings')
    nested = bpy.data.collections.new('nested')
    scene.collection.children.link(a)
    scene.collection.children.link(b)
    a.children.link(nested)
    obj = mesh_object(scene, 'Custom', [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])
    with pytest.raises(om.ExportError, match='Custom: missing classification'):
        om.classifications(scene)
    nested.objects.link(obj)
    assert om.classifications(scene)[obj.name] == 'Grp_Terrain'
    b.objects.link(obj)
    with pytest.raises(om.ExportError, match='Custom: conflicting classifications: Grp_Buildings, Grp_Terrain'):
        om.classifications(scene)
    for c in [nested, a, b]:
        bpy.data.collections.remove(c)


@pytest.mark.parametrize('format', ['gltf', 'glb'])
def test_road_split_uvs_hierarchy_and_scene_preservation(scene, tmp_path, format):
    vertices = [(x, y, 0) for x in range(5) for y in (0, 1)]
    faces = [(2*i, 2*i+2, 2*i+3, 2*i+1) for i in range(4)]
    obj = mesh_object(scene, 'road', vertices, faces,
                      ['road_asphalt', 'road_mark_white', 'road_walking', 'grass'])
    obj['dsc_category'] = 'OpenDRIVE'
    obj['dsc_type'] = 'road_straight'
    uv = obj.data.uv_layers.new()
    for loop in uv.data:
        loop.uv = (.25, .75)
    obj.location = (12, 3, 1)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.context.view_layer.update()
    before = (len(bpy.data.objects), len(bpy.data.meshes), len(bpy.data.collections))
    with om.temporary_asset(bpy.context) as asset:
        asset.environment([obj], om.classifications(scene))
        parts = [o for o in asset.objects if o.type == 'MESH']
        assert len(parts) == 4
        assert sum(len(o.data.polygons) for o in parts) == 4
        for part in parts:
            assert all(tuple(loop.uv) == (.25, .75) for loop in part.data.uv_layers.active.data)
        metadata = asset.export(tmp_path / 'road', options(tmp_path, format), 'environment')
    assert before == (len(bpy.data.objects), len(bpy.data.meshes), len(bpy.data.collections))
    assert bpy.context.view_layer.objects.active == obj
    assert obj.select_get() and tuple(obj.location) == (12, 3, 1)
    xoma = json.loads((tmp_path / 'road.xoma').read_text())
    Draft7Validator(SCHEMA).validate(xoma)
    assert xoma['metadata']['authors'] == ['Test author']
    assert xoma['metadata']['copyrights'] == ['Test copyright']
    assert xoma['metadata']['license'] == 'CC0-1.0'
    assert metadata['boundingBox']['x'] == [12, 16]
    document = read_gltf(tmp_path / ('road.' + format))
    assert document['asset']['copyright'] == 'Test copyright'
    nodes = {n['name']: n for n in document['nodes']}
    assert {'Grp_Root', 'Grp_Road_Network', 'Grp_Drivable_Area', 'Grp_Sidewalks'} <= nodes.keys()
    assert metadata['triangleCount'] == 8
    assert metadata['meshCount'] == 4


@pytest.mark.parametrize('subtype', ['car', 'van', 'bus', 'heavyTruck', 'semiTrailer', 'motorcycle', 'bicycle', 'adult', 'child'])
def test_builtin_entities_schema_hierarchy_and_ground_origin(scene, tmp_path, subtype):
    obj = entity(scene, subtype)
    before = (len(bpy.data.objects), len(bpy.data.meshes), len(bpy.data.armatures))
    original = obj.matrix_world.copy()
    metadata = om.export_entity(bpy.context, options(tmp_path), obj, tmp_path / subtype)
    assert before == (len(bpy.data.objects), len(bpy.data.meshes), len(bpy.data.armatures))
    assert obj.matrix_world == original
    xoma = json.loads((tmp_path / (subtype + '.xoma')).read_text())
    Draft7Validator(SCHEMA).validate(xoma)
    assert xoma['metadata']['authors'] == ['Johannes Schmitz']
    assert xoma['metadata']['copyrights'] == ['Copyright (C) Johannes Schmitz']
    version = '{}.{}.{}'.format(*bl_info['version'])
    assert xoma['metadata']['license'] == (
        f'https://github.com/johschmitz/blender-driving-scenario-creator/blob/v{version}/'
        'LICENSE.md#additional-permission-for-procedurally-generated-output-gplv3-section-7'
    )
    box = metadata['boundingBox']
    assert box['x'][0] == pytest.approx(-box['x'][1], abs=1e-5)
    assert box['y'][0] == pytest.approx(-box['y'][1], abs=1e-5)
    assert box['z'][0] == pytest.approx(0, abs=1e-5)
    document = read_gltf(tmp_path / (subtype + '.glb'))
    assert document['asset']['copyright'] == 'Copyright (C) Johannes Schmitz'
    nodes = {n['name']: n for n in document['nodes']}
    assert 'Grp_Root' in nodes
    assert nodes['Grp_Root'].get('rotation', [0, 0, 0, 1]) == pytest.approx([0, 0, 0, 1], abs=1e-6)
    if subtype in {'adult', 'child'}:
        assert {'Armature', 'Root', 'Hip', 'Head', 'Foot_Left', 'Foot_Right'} <= nodes.keys()
        assert document['skins']
        assert any(n.startswith('Body_') for n in nodes)
        assert any(n.startswith('Clothing_') for n in nodes)
        assert any(n.startswith('Hair_') for n in nodes)
    else:
        assert abs(metadata['_authored_reference_offset'][0]) < 1e-4
        assert {'Grp_Exterior', 'Grp_Exterior_Static', 'Grp_Exterior_Dynamic',
                'Grp_Wheel_0_0', 'Grp_Wheel_Steering_Rotating_0_0'} <= nodes.keys()
        assert 'vehicleClassData' in metadata


def test_export_failure_cleans_temporary_data(scene, tmp_path, monkeypatch):
    obj = entity(scene, 'car')
    before = (len(bpy.data.objects), len(bpy.data.meshes), len(bpy.data.collections))
    def fail(*args):
        raise RuntimeError('test export failure')
    monkeypatch.setattr(om, 'rewrite_gltf', fail)
    with pytest.raises(RuntimeError, match='test export failure'):
        om.export_entity(bpy.context, options(tmp_path), obj, tmp_path / 'car')
    assert before == (len(bpy.data.objects), len(bpy.data.meshes), len(bpy.data.collections))


@pytest.mark.parametrize('format', ['gltf', 'glb'])
def test_complete_scenario_references_xoma(scene, tmp_path, format):
    import xml.etree.ElementTree as ET
    from addon.export import DSC_OT_export
    from addon import helpers

    helpers.ensure_collection_opendrive(bpy.context)
    collection = helpers.ensure_subcollection_openscenario(bpy.context, 'entities')
    for subtype in ['car', 'adult']:
        obj = entity(scene, subtype)
        obj['speed_initial'] = 20
        for part in [obj, *obj.children_recursive]:
            collection.objects.link(part)
    terrain = bpy.data.collections.new('Grp_Terrain')
    scene.collection.children.link(terrain)
    obj = mesh_object(scene, 'terrain', [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])
    terrain.objects.link(obj)
    bpy.utils.register_class(DSC_OT_export)
    try:
        result = bpy.ops.dsc.export_driving_scenario(
            directory=str(tmp_path), mesh_file_type=format, openmaterial_export=True,
            openmaterial_author='Test', openmaterial_license='CC0-1.0',
            openmaterial_copyright='Test')
        assert result == {'FINISHED'}
        scenario_path = tmp_path / 'xosc/bdsc_export.xosc'
        scenario = ET.parse(scenario_path)
        graph = scenario.find('.//SceneGraphFile').get('filepath')
        assert graph.endswith('.xoma')
        assert (scenario_path.parent / graph).is_file()
        for kind, catalog_name, tag in [('vehicles', 'VehicleCatalog', 'Vehicle'),
                                         ('pedestrians', 'PedestrianCatalog', 'Pedestrian')]:
            catalog = ET.parse(tmp_path / f'catalogs/{kind}/{catalog_name}.xosc')
            reference = catalog.find('.//' + tag).get('model3d')
            assert reference.endswith('.xoma')
            assert (scenario_path.parent / reference).is_file()
    finally:
        bpy.utils.unregister_class(DSC_OT_export)
        for name in ['entities', 'OpenSCENARIO', 'OpenDRIVE', 'Driving Scenario Creator', 'Grp_Terrain']:
            if name in bpy.data.collections:
                bpy.data.collections.remove(bpy.data.collections[name])


def test_preflight_reports_all_problems_without_writing(scene, tmp_path):
    from addon.export import DSC_OT_export
    for name in ['Unclassified A', 'Unclassified B']:
        mesh_object(scene, name, [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])
    bpy.utils.register_class(DSC_OT_export)
    try:
        with pytest.raises(RuntimeError) as error:
            bpy.ops.dsc.export_driving_scenario(
                directory=str(tmp_path), mesh_file_type='glb', openmaterial_export=True)
        assert 'Unclassified A: missing classification' in str(error.value)
        assert 'Unclassified B: missing classification' in str(error.value)
        assert not list(tmp_path.iterdir())
    finally:
        bpy.utils.unregister_class(DSC_OT_export)


def gltf_positions(path, subtree=None, rotations=None):
    """Read delivered vertex positions in glTF world coordinates (rest pose)."""
    from mathutils import Quaternion
    doc = read_gltf(path)
    if path.suffix == '.glb':
        data = path.read_bytes()
        json_size = struct.unpack_from('<I', data, 12)[0]
        start = 20 + json_size
        binary_size = struct.unpack_from('<I', data, start)[0]
        binary = data[start + 8:start + 8 + binary_size]
    else:
        binary = (path.parent / doc['buffers'][0]['uri']).read_bytes()
    result = []
    def visit(index, parent, include=False):
        node = dict(doc['nodes'][index])
        include = include or subtree is None or node.get('name') == subtree
        if rotations and node.get('name') in rotations:
            node['rotation'] = rotations[node['name']]
        if 'matrix' in node:
            m = node['matrix']
            transform = Matrix([m[i:i+4] for i in range(0, 16, 4)]).transposed()
        else:
            x, y, z, w = node.get('rotation', [0, 0, 0, 1])
            transform = Matrix.LocRotScale(Vector(node.get('translation', [0, 0, 0])),
                                            Quaternion((w, x, y, z)),
                                            Vector(node.get('scale', [1, 1, 1])))
        world = parent @ transform
        if 'mesh' in node and include:
            for primitive in doc['meshes'][node['mesh']]['primitives']:
                accessor = doc['accessors'][primitive['attributes']['POSITION']]
                view = doc['bufferViews'][accessor['bufferView']]
                offset = view.get('byteOffset', 0) + accessor.get('byteOffset', 0)
                assert accessor['componentType'] == 5126
                for i in range(accessor['count']):
                    p = Vector(struct.unpack_from('<fff', binary, offset + i * view.get('byteStride', 12)))
                    result.append(world @ p)
        for child in node.get('children', []):
            visit(child, world, include)
    for node in doc['scenes'][doc.get('scene', 0)]['nodes']:
        visit(node, Matrix.Identity(4))
    return result


@pytest.mark.parametrize('format', ['gltf', 'glb'])
def test_delivered_coordinates_and_dotted_entity_names(scene, tmp_path, format):
    obj = entity(scene, 'car')
    obj.name = 'car.variant.001'
    metadata = om.export_entity(bpy.context, options(tmp_path, format), obj, tmp_path / obj.name)
    path = tmp_path / (obj.name + '.' + format)
    assert path.is_file()
    assert (tmp_path / (obj.name + '.xoma')).is_file()
    points = gltf_positions(path)
    box = metadata['boundingBox']
    # Undo the consumer's Y-up conversion to compare in the authored
    # OpenMATERIAL/OSI frame: X longitudinal, Y lateral, Z up.
    points_osi = [Vector((p.x, -p.z, p.y)) for p in points]
    for index, axis in enumerate('xyz'):
        assert min(p[index] for p in points_osi) == pytest.approx(box[axis][0], abs=1e-5)
        assert max(p[index] for p in points_osi) == pytest.approx(box[axis][1], abs=1e-5)


def test_signal_faces_supports_and_bulbs(scene, tmp_path):
    from addon.road_object_sign import road_object_sign
    from addon.road_object_traffic_light import road_object_traffic_light
    objects = []
    for index, cls in enumerate([road_object_sign, road_object_traffic_light]):
        generator = cls(None, 'sign')
        vertices, _, faces, assignments = generator.get_vertices_edges_faces_materials(2.0, .6)
        materials = ['road_signal_pole'] * len(faces)
        for name, indices in assignments.items():
            for face in indices:
                if face < len(faces):
                    materials[face] = 'sign_plate_test' if name == 'road_sign_plate' else name
        obj = mesh_object(scene, f'signal_{index}', vertices, faces, materials)
        obj['dsc_category'] = 'OpenDRIVE'
        obj['dsc_type'] = 'road_object'
        obj['road_object_type'] = 'sign'
        obj['id_odr'] = index
        obj.location = (index * 10, 5, 0)
        obj.rotation_euler.z = .5
        objects.append(obj)
    bpy.context.view_layer.update()
    with om.temporary_asset(bpy.context) as asset:
        asset.environment(objects, om.classifications(scene))
        assert sum(len(o.data.polygons) for o in asset.objects if o.type == 'MESH') == sum(len(o.data.polygons) for o in objects)
        asset.export(tmp_path / 'signals', options(tmp_path), 'environment')
    document = read_gltf(tmp_path / 'signals.glb')
    nodes = {n['name']: n for n in document['nodes']}
    assert {'Grp_Sign_0', 'Grp_Traffic_Light_1', 'Grp_Bulb_0', 'Grp_Bulb_1', 'Grp_Bulb_2'} <= nodes.keys()
    signal_children = {document['nodes'][i]['name'] for i in nodes['Grp_Traffic_Light_1']['children']}
    assert signal_children == {'Grp_Bulb_0', 'Grp_Bulb_1', 'Grp_Bulb_2'}
    assert nodes['Grp_Road_Objects']['children']


def test_junction_connector_geometry_is_exported(scene, tmp_path):
    obj = mesh_object(scene, 'connector', [(0, 0, .12), (1, 0, .12), (0, 1, .12)],
                      [(0, 1, 2)], ['road_walking'])
    obj['dsc_category'] = 'OpenDRIVE'
    obj['dsc_type'] = 'junction_connecting_road'
    assert obj in om.environment_objects(scene)
    assert om.classifications(scene)[obj.name] == 'INTERNAL'
    om.export_environment(bpy.context, options(tmp_path), om.classifications(scene))
    doc = read_gltf(tmp_path / 'models/static_scene/bdsc_export.glb')
    nodes = {n['name']: n for n in doc['nodes']}
    assert nodes['Grp_Sidewalks']['children']


def test_evaluated_modifier_geometry_is_preserved(scene, tmp_path):
    obj = entity(scene, 'car')
    modifier = obj.modifiers.new('Test solidify', 'SOLIDIFY')
    modifier.thickness = .05
    bpy.context.view_layer.update()
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    expected_faces = len(evaluated.data.polygons) + sum(len(c.data.polygons) for c in obj.children if c.type == 'MESH')
    before = len(obj.data.polygons)
    with om.temporary_asset(bpy.context) as asset:
        asset.entity(obj)
        assert sum(len(o.data.polygons) for o in asset.objects if o.type == 'MESH') == expected_faces
        asset.export(tmp_path / 'car', options(tmp_path), 'vehicle', 'car')
    assert len(obj.data.polygons) == before
    assert modifier in obj.modifiers.values()


def test_collection_ancestor_conflicts_are_reported(scene):
    terrain = bpy.data.collections.new('Grp_Terrain')
    buildings = bpy.data.collections.new('Grp_Buildings')
    scene.collection.children.link(terrain)
    terrain.children.link(buildings)
    obj = mesh_object(scene, 'Nested conflict', [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)])
    buildings.objects.link(obj)
    try:
        with pytest.raises(om.ExportError, match='Nested conflict: conflicting classifications'):
            om.classifications(scene)
    finally:
        bpy.data.collections.remove(buildings)
        bpy.data.collections.remove(terrain)


@pytest.mark.parametrize('format', ['fbx', 'osgb'])
def test_unsupported_format_stops_before_writing(scene, tmp_path, format):
    from addon.export import DSC_OT_export
    bpy.utils.register_class(DSC_OT_export)
    try:
        with pytest.raises(RuntimeError, match='requires glTF or GLB'):
            bpy.ops.dsc.export_driving_scenario(
                directory=str(tmp_path), mesh_file_type=format, openmaterial_export=True)
        assert not list(tmp_path.iterdir())
    finally:
        bpy.utils.unregister_class(DSC_OT_export)


@pytest.mark.parametrize('format', ['gltf', 'glb'])
def test_environment_vertices_align_with_osi_road_coordinates(scene, tmp_path, format):
    from math import cos, sin
    # An offset, elevated, oblique road catches swaps/sign errors which a
    # symmetric model at the origin would hide. These are OpenDRIVE/OSI points.
    heading = .6
    vertices = [(10 + s*cos(heading) - t*sin(heading),
                 20 + s*sin(heading) + t*cos(heading), .4)
                for s, t in [(0, -1), (12, -1), (12, 2), (0, 2)]]
    road = mesh_object(scene, 'road_coordinates', vertices, [(0, 1, 2, 3)], ['road_asphalt'])
    road['dsc_category'] = 'OpenDRIVE'
    road['dsc_type'] = 'road_straight'
    om.export_environment(bpy.context, options(tmp_path, format), om.classifications(scene))
    path = tmp_path / ('models/static_scene/bdsc_export.' + format)
    delivered = [Vector((p.x, -p.z, p.y)) for p in gltf_positions(path)]
    for expected in vertices:
        assert min((point - Vector(expected)).length for point in delivered) < 1e-5
    for point in delivered:
        assert min((point - Vector(expected)).length for expected in vertices) < 1e-5


@pytest.mark.parametrize('format', ['gltf', 'glb'])
@pytest.mark.parametrize('subtype', ['car', 'heavyTruck'])
def test_wheel_geometry_and_spin_share_lateral_axis(scene, tmp_path, format, subtype):
    from math import sin, cos
    obj = entity(scene, subtype)
    metadata = om.export_entity(bpy.context, options(tmp_path, format), obj, tmp_path / subtype)
    path = tmp_path / (subtype + '.' + format)
    group = 'Grp_Wheel_Steering_Rotating_0_0'
    points = gltf_positions(path, subtree=group)
    # The axle is OpenMATERIAL Y, hence glTF -Z: its thickness must be
    # smaller than its diameter in BOTH other directions.
    spans = [max(p[i] for p in points) - min(p[i] for p in points) for i in range(3)]
    diameter = metadata['vehicleClassData']['axles']['frontAxle']['wheelDiameter']
    assert spans[0] == pytest.approx(diameter, rel=.05)
    assert spans[1] == pytest.approx(diameter, rel=.05)
    assert spans[2] < diameter / 2
    # simspector applies OSI wheel pitch around this glTF -Z axis.
    half_angle = .37
    spun = gltf_positions(path, subtree=group,
                          rotations={group: [0, 0, -sin(half_angle), cos(half_angle)]})
    assert [p.z for p in spun] == pytest.approx([p.z for p in points], abs=1e-5)
    assert any((a-b).length > .1 for a, b in zip(points, spun))


@pytest.mark.parametrize('format', ['gltf', 'glb'])
@pytest.mark.parametrize('subtype', ['car', 'adult'])
def test_scene_attribution_changes_do_not_relabel_builtin_entities(scene, tmp_path, format, subtype):
    obj = entity(scene, subtype)
    first = options(tmp_path, format)
    second = options(tmp_path, format)
    second.openmaterial_author = 'Another scene author'
    second.openmaterial_copyright = 'Another scene copyright'
    second.openmaterial_license = 'MIT'
    metadata = []
    for index, config in enumerate([first, second]):
        path = tmp_path / f'{subtype}_{index}'
        om.export_entity(bpy.context, config, obj, path)
        metadata.append(json.loads(path.with_suffix('.xoma').read_text())['metadata'])
        assert metadata[-1]['license'] == om.builtin_entity_license()
        assert read_gltf(path.with_suffix('.' + format))['asset']['copyright'] == 'Copyright (C) Johannes Schmitz'
    for key in ['authors', 'copyrights', 'license']:
        assert metadata[0][key] == metadata[1][key]
