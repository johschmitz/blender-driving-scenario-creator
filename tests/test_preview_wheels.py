from math import pi

import bpy
import pytest
from mathutils import Matrix, Vector

from addon import catalog_model, preview_wheels
from tests.test_entity_car_topology import vehicle_probe
from tests.test_entity_catalog import SEDAN_XML, place

# Catalog sedan BoundingBox: center (1.4, 0, 0.75), 4.6 x 1.9 x 1.5. A body
# spanning exactly this box keeps the model unscaled and unshifted.
BODY_LOW = (-0.9, -0.95, 0.0)
BODY_HIGH = (3.7, 0.95, 1.5)
FRONT_CENTER = Vector((2.8, 0.8, 0.325))
REAR_CENTER = Vector((0.0, 0.8, 0.325))
TIRE_RADIUS = 0.325
# Brake caliper offset from the wheel center: above and toward the body.
CALIPER_OFFSET = Vector((0.0, -0.1, 0.15))


def _box(name, center, size):
    half = [s / 2.0 for s in size]
    vertices = [(center[0] + sx * half[0], center[1] + sy * half[1], center[2] + sz * half[2])
                for sz in (-1, 1) for sy in (-1, 1) for sx in (-1, 1)]
    faces = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (1, 3, 7, 5),
             (3, 2, 6, 7), (2, 0, 4, 6)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _empty(name, parent=None, location=(0.0, 0.0, 0.0)):
    obj = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(obj)
    obj.parent = parent
    obj.location = location
    return obj


def _wheel(axle, center, caliper):
    suffix = f'{axle}_0'
    wheel = _empty(f'Grp_Wheel_{suffix}', location=center)
    steering = _empty(f'Grp_Wheel_Steering_{suffix}', wheel)
    rotating = _empty(f'Grp_Wheel_Steering_Rotating_{suffix}', wheel)
    objects = [wheel, steering, rotating]
    tire = _box(f'Tire_{suffix}', (0.0, 0.0, 0.0),
                (2 * TIRE_RADIUS, 0.2, 2 * TIRE_RADIUS))
    tire.parent = rotating
    objects.append(tire)
    if caliper:
        part = _box(f'Caliper_{suffix}', CALIPER_OFFSET, (0.1, 0.05, 0.1))
        part.parent = steering
        objects.append(part)
    return objects


def write_openmaterial_glb(path):
    '''Body plus a front wheel with caliper and a rear wheel without.'''
    objects = [_box('Body', [(lo + hi) / 2 for lo, hi in zip(BODY_LOW, BODY_HIGH)],
                    [hi - lo for lo, hi in zip(BODY_LOW, BODY_HIGH)])]
    objects += _wheel(0, FRONT_CENTER, caliper=True)
    objects += _wheel(1, REAR_CENTER, caliper=False)
    bpy.ops.object.select_all(action='DESELECT')
    for obj in objects:
        obj.select_set(True)
    try:
        result = bpy.ops.export_scene.gltf(filepath=str(path), export_format='GLB',
                                           use_selection=True, use_active_scene=True)
        assert result == {'FINISHED'}
    finally:
        for obj in objects:
            data = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if data is not None:
                bpy.data.meshes.remove(data)


def write_openmaterial_catalog(tmp_path, scale_mode=None):
    model = tmp_path / 'models' / 'sedan' / 'sedan.xoma'
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_text('{}', encoding='utf-8')
    write_openmaterial_glb(model.with_suffix('.glb'))
    properties = (f'<Property name="scaleMode" value="{scale_mode}"/>'
                  if scale_mode else '')
    catalog = tmp_path / 'VehicleCatalog.xosc'
    catalog.write_text(SEDAN_XML.format(model='models/sedan/sedan.xoma',
                                        properties=properties), encoding='utf-8')
    return catalog


def part(root, prefix):
    return next(o for o in root.children_recursive
                if o.get('dsc_component') == catalog_model.VISUAL_PART
                and o.name.startswith(f'{catalog_model.VISUAL_PREFIX}{prefix}'))


def center_in_root(root, obj):
    corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    return root.matrix_world.inverted() @ (sum(corners, Vector()) / 8.0)


def assert_close(actual, expected, tolerance=1e-4):
    assert (Vector(actual) - Vector(expected)).length < tolerance, (actual, expected)


def apply(root, wheel_angle, wheel_rotation):
    joints = preview_wheels.collect_wheel_joints(root)
    preview_wheels.apply_wheel_state(joints, wheel_angle, wheel_rotation)
    bpy.context.view_layer.update()
    return joints


def test_joint_matrix_rotates_about_the_joint_origin():
    rest = Matrix.Translation((1.0, 2.0, 0.0))
    point = Vector((1.0, 0.0, 0.0))

    steered = preview_wheels.joint_matrix(rest, pi / 2, 0.0)
    rolled = preview_wheels.joint_matrix(rest, 0.0, pi / 2)

    assert_close(steered.to_translation(), (1.0, 2.0, 0.0))
    assert_close(steered @ point, (1.0, 3.0, 0.0))
    # Rolling forward about +Y moves the front of the wheel down.
    assert_close(rolled @ point, (1.0, 2.0, -1.0))


def test_roll_factor_corrects_esmini_fixed_wheel_radius():
    assert preview_wheels.roll_factor(0.35) == pytest.approx(1.0)
    assert preview_wheels.roll_factor(0.7) == pytest.approx(0.5)


def test_front_axle_steers_unless_trailer_or_catalog_disallows_it():
    assert preview_wheels.front_axle_steers({'entity_subtype': 'car'})
    assert not preview_wheels.front_axle_steers({'entity_subtype': 'semiTrailer'})
    assert not preview_wheels.front_axle_steers(
        {'entity_subtype': 'catalog', preview_wheels.MAX_STEERING_KEY: 0.0})
    assert preview_wheels.front_axle_steers(
        {'entity_subtype': 'catalog', preview_wheels.MAX_STEERING_KEY: 0.6})


@pytest.fixture
def builtin_car(catalog_scene):
    '''A built-in car root with the wheel children create_object_3d adds.'''
    root = _box('car', (0.0, 0.0, 0.7), (4.0, 1.8, 1.4))
    root['entity_type'] = 'vehicle'
    root['entity_subtype'] = 'car'
    root.location = (10.0, 5.0, 0.0)
    for name, position, vertices, edges, faces in vehicle_probe('car').get_wheel_configs():
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(vertices, edges, faces)
        wheel = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(wheel)
        wheel.parent = root
        wheel.location = position
    bpy.context.view_layer.update()
    return root


def test_builtin_front_wheels_steer_and_all_wheels_roll(builtin_car):
    joints = apply(builtin_car, 0.3, 1.0)

    by_name = {joint.obj.name: joint for joint in joints}
    assert sorted(by_name) == ['wheel_fl', 'wheel_fr', 'wheel_rl', 'wheel_rr']
    assert by_name['wheel_fl'].steers and by_name['wheel_fr'].steers
    assert not by_name['wheel_rl'].steers and not by_name['wheel_rr'].steers
    radius = vehicle_probe('car').wheel_radius
    for joint in joints:
        euler = joint.obj.matrix_basis.to_euler('XYZ')
        assert euler.z == pytest.approx(0.3 if joint.steers else 0.0, abs=1e-5)
        assert euler.y == pytest.approx(0.35 / radius, abs=1e-3)
        # Wheels turn in place.
        assert_close(joint.obj.matrix_basis.translation, joint.rest_matrix.translation)


def test_restore_wheels_returns_to_rest_pose(builtin_car):
    joints = apply(builtin_car, 0.3, 1.0)

    preview_wheels.restore_wheels(joints)

    for joint in joints:
        assert joint.obj.matrix_basis == joint.rest_matrix


def test_pedestrians_have_no_wheel_joints(catalog_scene):
    root = _box('walker', (0.0, 0.0, 0.9), (0.5, 0.6, 1.8))
    root['entity_type'] = 'pedestrian'

    assert preview_wheels.collect_wheel_joints(root) == []


def test_openmaterial_wheels_keep_rest_pose(tmp_path, catalog_scene):
    root, warnings = place(write_openmaterial_catalog(tmp_path), 'sedan')

    assert warnings == []
    assert_close(center_in_root(root, part(root, 'Tire_0_0')), FRONT_CENTER)
    assert_close(center_in_root(root, part(root, 'Caliper_0_0')), FRONT_CENTER + CALIPER_OFFSET)
    assert_close(center_in_root(root, part(root, 'Tire_1_0')), REAR_CENTER)
    assert_close(center_in_root(root, part(root, 'Body')),
                 [(lo + hi) / 2 for lo, hi in zip(BODY_LOW, BODY_HIGH)])


def test_openmaterial_parts_sort_into_steering_and_rolling_groups(tmp_path, catalog_scene):
    root, _ = place(write_openmaterial_catalog(tmp_path), 'sedan')

    caliper = part(root, 'Caliper_0_0')
    tire = part(root, 'Tire_0_0')
    assert caliper.parent.get('dsc_component') == catalog_model.WHEEL_STEERING_PARTS
    assert tire.parent.get('dsc_component') == preview_wheels.WHEEL_ROLLING
    # Both hang below the same steering empty.
    assert caliper.parent.parent == tire.parent.parent
    assert tire.parent.parent.get('dsc_component') == preview_wheels.WHEEL_STEERING
    assert part(root, 'Body').parent.get('dsc_component') == catalog_model.VISUAL_ROOT


def test_caliper_follows_steering_but_not_rolling(tmp_path, catalog_scene):
    root, _ = place(write_openmaterial_catalog(tmp_path), 'sedan')
    caliper = part(root, 'Caliper_0_0')
    rest = caliper.matrix_world.copy()

    apply(root, 0.0, 1.0)
    assert_close(caliper.matrix_world.translation, rest.translation)
    assert (caliper.matrix_world.to_quaternion().rotation_difference(
        rest.to_quaternion()).angle == pytest.approx(0.0, abs=1e-5))

    apply(root, pi / 2, 0.0)
    # Steering left by 90 degrees turns the inward offset to point forward.
    expected = FRONT_CENTER + Vector((-CALIPER_OFFSET.y, CALIPER_OFFSET.x, CALIPER_OFFSET.z))
    assert_close(center_in_root(root, caliper), expected)


def test_tire_steers_on_front_axle_and_rolls_on_all_axles(tmp_path, catalog_scene):
    root, _ = place(write_openmaterial_catalog(tmp_path), 'sedan')
    front = part(root, 'Tire_0_0')
    rear = part(root, 'Tire_1_0')

    apply(root, 0.4, 0.7)

    front_rotation = (root.matrix_world.inverted() @ front.matrix_world).to_euler('XYZ')
    rear_rotation = (root.matrix_world.inverted() @ rear.matrix_world).to_euler('XYZ')
    roll = 0.7 * 0.35 / TIRE_RADIUS
    assert front_rotation.z == pytest.approx(0.4, abs=1e-4)
    assert front_rotation.y == pytest.approx(roll, abs=1e-3)
    assert rear_rotation.z == pytest.approx(0.0, abs=1e-4)
    assert rear_rotation.y == pytest.approx(roll, abs=1e-3)
    assert_close(center_in_root(root, front), FRONT_CENTER)
    assert_close(center_in_root(root, rear), REAR_CENTER)


def test_scaled_model_wheels_rotate_without_shear(tmp_path, catalog_scene):
    # The catalog box is larger than the model in X only, so ModelToBB
    # scales non-uniformly.
    catalog = write_openmaterial_catalog(tmp_path, scale_mode='ModelToBB')
    catalog.write_text(catalog.read_text(encoding='utf-8').replace(
        'length="4.6"', 'length="9.2"'), encoding='utf-8')
    root, _ = place(catalog, 'sedan')
    tire = part(root, 'Tire_0_0')

    apply(root, 0.5, 0.9)

    local = root.matrix_world.inverted() @ tire.matrix_world
    basis = [local.col[axis].xyz for axis in range(3)]
    for first in range(3):
        for second in range(first + 1, 3):
            assert basis[first].dot(basis[second]) == pytest.approx(0.0, abs=1e-5)
    assert [axis.length for axis in basis] == pytest.approx([2.0, 1.0, 1.0], abs=1e-4)
