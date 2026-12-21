# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful, but
# WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTIBILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
# General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.

import math
import os

import bpy
import pytest
from mathutils import Matrix, Vector

import addon
from addon import catalog_model, entity_catalog, openmaterial, xosc_catalog

SEDAN_XML = '''<?xml version="1.0" encoding="UTF-8"?>
<OpenSCENARIO><FileHeader revMajor="1" revMinor="3" date="2026-12-21T00:00:00"
 description="t" author="t"/>
<Catalog name="VehicleCatalog">
<Vehicle name="sedan" vehicleCategory="car" mass="1500" model3d="{model}">
  <BoundingBox><Center x="1.4" y="0.0" z="0.75"/>
    <Dimensions length="4.6" width="1.9" height="1.5"/></BoundingBox>
  <Performance maxSpeed="60" maxDeceleration="8" maxAcceleration="5"/>
  <Axles>
    <FrontAxle maxSteering="0.6" wheelDiameter="0.65" trackWidth="1.6" positionX="2.8" positionZ="0.325"/>
    <RearAxle maxSteering="0" wheelDiameter="0.65" trackWidth="1.6" positionX="0" positionZ="0.325"/>
  </Axles>
  <Properties>{properties}</Properties>
</Vehicle>
<Pedestrian name="walker" pedestrianCategory="pedestrian" mass="75">
  <BoundingBox><Center x="0" y="0" z="0.9"/>
    <Dimensions length="0.5" width="0.6" height="1.8"/></BoundingBox>
  <Properties/>
</Pedestrian>
</Catalog></OpenSCENARIO>
'''


@pytest.fixture
def scene(tmp_path, monkeypatch):
    monkeypatch.setattr(addon, '_get_config_file_path', lambda: tmp_path / 'config.json')
    addon.register()
    collections_before = set(bpy.data.collections)
    previous = bpy.context.window.scene
    scene = bpy.data.scenes.new('Catalog entity test')
    bpy.context.window.scene = scene
    yield scene
    bpy.context.window.scene = previous
    # The addon finds its collections by name, so remove the ones this test
    # created together with their objects (including model libraries).
    for collection in set(bpy.data.collections) - collections_before:
        for obj in list(collection.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.collections.remove(collection)
    for obj in list(scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.scenes.remove(scene)
    addon.unregister()


def write_glb(path, low, high, mesh_name='fixture_body', rotation_z=0.0):
    '''Export a box spanning low..high as a binary glTF.'''
    (x0, y0, z0), (x1, y1, z1) = low, high
    vertices = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
                (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5),
             (2, 3, 7, 6), (3, 0, 4, 7)]
    mesh = bpy.data.meshes.new(mesh_name)
    mesh.from_pydata(vertices, [], faces)
    obj = bpy.data.objects.new(mesh_name, mesh)
    obj.rotation_euler.z = rotation_z
    bpy.context.scene.collection.objects.link(obj)
    bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True)
    try:
        # use_active_scene: otherwise selected objects of all scenes are
        # exported, e.g. the default cube of the startup scene.
        result = bpy.ops.export_scene.gltf(filepath=str(path), export_format='GLB',
                                           use_selection=True, use_active_scene=True)
        assert result == {'FINISHED'}
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(mesh)


def write_catalog(tmp_path, scale_mode=None, model='models/sedan/sedan.xoma',
                  glb_bounds=((-2.0, -0.9, 0.0), (2.0, 0.9, 1.4))):
    model_path = tmp_path / model
    model_path.parent.mkdir(parents=True, exist_ok=True)
    model_path.write_text('{}', encoding='utf-8')
    if glb_bounds is not None:
        write_glb(model_path.with_suffix('.glb'), *glb_bounds)
    properties = (f'<Property name="scaleMode" value="{scale_mode}"/>'
                  if scale_mode else '')
    catalog = tmp_path / 'VehicleCatalog.xosc'
    catalog.write_text(SEDAN_XML.format(model=model, properties=properties),
                       encoding='utf-8')
    return catalog


def place(catalog, name, x=10.0, heading=0.0):
    entry = entity_catalog.load_entry(catalog, name)
    warnings = []
    model = entity_catalog.make_catalog_entity(
        bpy.context, entry, report=lambda level, message: warnings.append(message))
    start = Vector((x, 5.0, 0.0))
    direction = Vector((1.0, 0.0, 0.0))
    direction.rotate(Matrix.Rotation(heading, 3, 'Z'))
    obj = model.create_object_3d(bpy.context, {
        'point_start': start, 'point_end': start + direction,
        'normal_start': Vector((0.0, 0.0, 1.0))})
    bpy.context.view_layer.update()
    return obj, warnings


def visual_parts(root):
    return [o for o in root.children_recursive if o.get('dsc_component') == 'visual_model']


def world_bounds(objects):
    points = [o.matrix_world @ Vector(corner) for o in objects for corner in o.bound_box]
    return (tuple(min(p[i] for p in points) for i in range(3)),
            tuple(max(p[i] for p in points) for i in range(3)))


def test_load_entry_reports_missing_entry(tmp_path, scene):
    del scene
    catalog = write_catalog(tmp_path, glb_bounds=None)

    with pytest.raises(xosc_catalog.CatalogError, match='nope'):
        entity_catalog.load_entry(catalog, 'nope')


def test_vehicle_without_model_is_a_solid_box_with_wheels(tmp_path, scene):
    del scene
    catalog = write_catalog(tmp_path, glb_bounds=None)

    root, warnings = place(catalog, 'sedan')

    assert warnings == []
    assert root['dsc_type'] == 'entity'
    assert root['dsc_category'] == 'OpenSCENARIO'
    assert root['entity_type'] == 'vehicle'
    assert root['entity_subtype'] == 'catalog'
    assert root['catalog_category'] == 'car'
    assert root['catalog_name'] == 'VehicleCatalog'
    assert root['catalog_entry'] == 'sedan'
    assert root['catalog_path'] == str(catalog)
    assert '<Vehicle name="sedan"' in root['catalog_entry_xml']
    assert root.display_type != 'WIRE'
    assert visual_parts(root) == []
    wheels = sorted(c.name for c in root.children if c.name.startswith('wheel_'))
    assert len(wheels) == 4
    low, high = world_bounds([root])
    assert low == pytest.approx((10.0 + 1.4 - 2.3, 5.0 - 0.95, 0.0), abs=1e-4)
    assert high == pytest.approx((10.0 + 1.4 + 2.3, 5.0 + 0.95, 1.5), abs=1e-4)


def test_model_is_centered_on_catalog_box_and_root_is_wireframe(tmp_path, scene):
    del scene
    catalog = write_catalog(tmp_path)

    root, warnings = place(catalog, 'sedan')

    assert warnings == []
    parts = visual_parts(root)
    assert parts
    assert root.display_type == 'WIRE'
    assert all(c.display_type == 'WIRE' for c in root.children
               if c.name.startswith('wheel_'))
    low, high = world_bounds(parts)
    # Unscaled 4.0 x 1.8 x 1.4 model centered on (11.4, 5.0, 0.75).
    assert low == pytest.approx((11.4 - 2.0, 5.0 - 0.9, 0.75 - 0.7), abs=1e-4)
    assert high == pytest.approx((11.4 + 2.0, 5.0 + 0.9, 0.75 + 0.7), abs=1e-4)


def test_model_to_bb_scales_model_to_catalog_box(tmp_path, scene):
    del scene
    catalog = write_catalog(tmp_path, scale_mode='ModelToBB')

    root, _ = place(catalog, 'sedan')

    low, high = world_bounds(visual_parts(root))
    assert low == pytest.approx((11.4 - 2.3, 5.0 - 0.95, 0.0), abs=1e-4)
    assert high == pytest.approx((11.4 + 2.3, 5.0 + 0.95, 1.5), abs=1e-4)


def test_model_follows_entity_heading(tmp_path, scene):
    del scene
    catalog = write_catalog(tmp_path, scale_mode='ModelToBB')

    root, _ = place(catalog, 'sedan', heading=1.5707963)

    low, high = world_bounds(visual_parts(root))
    # Rotated 90 degrees: length now along y, box center at (10, 6.4).
    assert low == pytest.approx((10.0 - 0.95, 6.4 - 2.3, 0.0), abs=1e-3)
    assert high == pytest.approx((10.0 + 0.95, 6.4 + 2.3, 1.5), abs=1e-3)


def test_model_is_imported_once_and_kept_out_of_the_scene(tmp_path, scene):
    catalog = write_catalog(tmp_path)

    first, _ = place(catalog, 'sedan', x=0.0)
    second, _ = place(catalog, 'sedan', x=20.0)

    libraries = [c for c in bpy.data.collections if c.get(catalog_model.LIBRARY_KEY)]
    assert len(libraries) == 1
    assert libraries[0] not in scene.collection.children_recursive
    assert libraries[0].use_fake_user
    assert ({p.data for p in visual_parts(first)}
            == {p.data for p in visual_parts(second)})
    environment = set(openmaterial.environment_objects(scene))
    assert not environment & set(visual_parts(first) + visual_parts(second))
    assert not environment & set(libraries[0].objects)


def test_model_parts_resolve_to_entity_root_when_picked(tmp_path, scene):
    del scene
    catalog = write_catalog(tmp_path)

    root, _ = place(catalog, 'sedan')

    for part in visual_parts(root):
        assert 'dsc_category' not in part
        obj = part
        while 'dsc_category' not in obj and obj.parent is not None:
            obj = obj.parent
        assert obj is root


def test_broken_model_keeps_solid_box_and_warns(tmp_path, scene):
    del scene
    catalog = write_catalog(tmp_path, glb_bounds=None)
    (tmp_path / 'models' / 'sedan' / 'sedan.glb').write_bytes(b'not a glb')

    root, warnings = place(catalog, 'sedan')

    assert visual_parts(root) == []
    assert root.display_type != 'WIRE'
    assert len(warnings) == 1 and 'sedan.glb' in warnings[0]


def test_pedestrian_entry_has_no_wheels(tmp_path, scene):
    del scene
    catalog = write_catalog(tmp_path, glb_bounds=None)

    root, _ = place(catalog, 'walker')

    assert root['entity_type'] == 'pedestrian'
    assert root['entity_subtype'] == 'catalog'
    assert [c for c in root.children if c.name.startswith('wheel_')] == []


def test_operator_is_registered(scene):
    del scene
    assert hasattr(bpy.types, 'DSC_OT_entity_catalog')


# --- review fixes -----------------------------------------------------------

@pytest.mark.parametrize('error', [AttributeError('no gltf'), KeyError('nodes'),
                                   ValueError('bad accessor')])
def test_any_importer_error_keeps_solid_box(tmp_path, scene, monkeypatch, error):
    del scene
    catalog = write_catalog(tmp_path)

    def fail(path):
        raise error
    monkeypatch.setattr(catalog_model, '_run_gltf_import', fail)

    root, warnings = place(catalog, 'sedan')

    assert visual_parts(root) == []
    assert root.display_type != 'WIRE'
    assert len(warnings) == 1 and 'sedan.glb' in warnings[0]


def test_library_without_meshes_is_imported_again(tmp_path, scene):
    del scene
    catalog = write_catalog(tmp_path)
    place(catalog, 'sedan', x=0.0)
    library = next(c for c in bpy.data.collections if c.get(catalog_model.LIBRARY_KEY))
    for obj in list(library.objects):
        bpy.data.objects.remove(obj, do_unlink=True)

    root, warnings = place(catalog, 'sedan', x=20.0)

    assert warnings == []
    assert visual_parts(root)


def test_changed_model_file_is_imported_again(tmp_path, scene):
    del scene
    catalog = write_catalog(tmp_path)
    first, _ = place(catalog, 'sedan', x=0.0)
    glb = tmp_path / 'models' / 'sedan' / 'sedan.glb'
    write_glb(glb, (-1.0, -0.5, 0.0), (1.0, 0.5, 1.0))
    stat = glb.stat()
    os.utime(glb, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))

    second, _ = place(catalog, 'sedan', x=20.0)

    assert ({p.data for p in visual_parts(first)}
            .isdisjoint({p.data for p in visual_parts(second)}))
    low, high = world_bounds(visual_parts(second))
    assert high[0] - low[0] == pytest.approx(2.0, abs=1e-4)


def test_parts_never_look_like_wheels(tmp_path, scene):
    del scene
    catalog = write_catalog(tmp_path, glb_bounds=None)
    write_glb(tmp_path / 'models' / 'sedan' / 'sedan.glb',
              (-2.0, -0.9, 0.0), (2.0, 0.9, 1.4), mesh_name='wheel_front')

    root, _ = place(catalog, 'sedan')

    wheels = [c for c in root.children_recursive if c.name.startswith('wheel_')]
    assert len(wheels) == 4
    assert all(p.name.startswith('visual_') for p in visual_parts(root))


def test_rotated_model_node_is_aligned_exactly(tmp_path, scene):
    del scene
    catalog = write_catalog(tmp_path, scale_mode='ModelToBB', glb_bounds=None)
    # Box 1.8 long in x, 4.0 wide in y, turned 90 degrees: 4.0 long in x.
    write_glb(tmp_path / 'models' / 'sedan' / 'sedan.glb',
              (-0.9, -2.0, 0.0), (0.9, 2.0, 1.4), rotation_z=math.pi / 2)

    root, _ = place(catalog, 'sedan')

    low, high = world_bounds(visual_parts(root))
    assert low == pytest.approx((11.4 - 2.3, 5.0 - 0.95, 0.0), abs=1e-4)
    assert high == pytest.approx((11.4 + 2.3, 5.0 + 0.95, 1.5), abs=1e-4)


def test_edited_library_mesh_does_not_shift_later_placements(tmp_path, scene):
    del scene
    catalog = write_catalog(tmp_path)
    first, _ = place(catalog, 'sedan', x=0.0)
    mesh = visual_parts(first)[0].data
    for vertex in mesh.vertices:
        vertex.co.x += 5.0

    second, _ = place(catalog, 'sedan', x=20.0)

    assert visual_parts(second)[0].matrix_basis == visual_parts(first)[0].matrix_basis
    empty_first = visual_parts(first)[0].parent
    empty_second = visual_parts(second)[0].parent
    assert empty_second.matrix_basis == empty_first.matrix_basis


def test_import_keeps_selection_and_frame_range(tmp_path, scene):
    catalog = write_catalog(tmp_path)
    scene.frame_start, scene.frame_end = 3, 77

    root, _ = place(catalog, 'sedan')

    assert (scene.frame_start, scene.frame_end) == (3, 77)
    assert bpy.context.view_layer.objects.active is root
    assert [o for o in bpy.context.selected_objects] == [root]
