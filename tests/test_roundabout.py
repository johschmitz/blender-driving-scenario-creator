from math import cos, pi, sin
from types import MethodType, SimpleNamespace
from unittest.mock import Mock
from xml.etree import ElementTree

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from pytest import approx, fixture, mark, raises

import addon
from addon import helpers
from addon.export import DSC_OT_export
from addon.geometry_clothoid_triple import DSC_geometry_clothoid_triple
from addon.geometry_line import DSC_geometry_line
from addon.road import road
from addon.roundabout import (
    DSC_OT_roundabout_from_roads, DSC_OT_roundabout_n_arm, _circulating_lane_footprint,
    _create_roundabout, _lane_configuration,
    _make_open_arm, _road_params, estimate_roundabout_center, estimate_roundabout_radius,
)


def make_arm(x, y, heading, contact_point_type='cp_end_l'):
    return {
        'point': Vector((x, y, 0.0)),
        'heading': heading,
        'contact_point_type': contact_point_type,
    }


def test_roundabout_center_is_fit_from_incoming_road_headings():
    arms = [
        make_arm(12.0, 0.5, pi),
        make_arm(0.5, 10.0, -pi / 2.0),
        make_arm(-11.0, -0.25, 0.0),
        make_arm(-0.25, -9.0, pi / 2.0),
    ]

    center = estimate_roundabout_center(arms)

    assert center.x == approx(0.125, abs=1e-6)
    assert center.y == approx(0.125, abs=1e-6)
    assert center.z == approx(0.0)


def test_roundabout_center_reverses_start_contact_headings():
    arms = [
        make_arm(10.0, 0.0, 0.0, 'cp_start_l'),
        make_arm(0.0, 10.0, pi / 2.0, 'cp_start_l'),
        make_arm(-10.0, 0.0, pi, 'cp_start_l'),
        make_arm(0.0, -10.0, -pi / 2.0, 'cp_start_l'),
    ]

    center = estimate_roundabout_center(arms)

    assert center.x == approx(0.0, abs=1e-6)
    assert center.y == approx(0.0, abs=1e-6)


def test_roundabout_radius_fits_inside_the_closest_arm():
    center = Vector((0.0, 0.0, 0.0))
    arms = [make_arm(12.0, 0.0, pi), make_arm(0.0, 10.0, -pi / 2.0),
            make_arm(-11.0, 0.0, 0.0)]

    radius = estimate_roundabout_radius(center, arms, lane_width=3.5)

    assert radius > 0.5
    assert radius < 10.0


@fixture
def dsc_context():
    registered_here = not hasattr(bpy.types.Scene, 'dsc_properties')
    if registered_here:
        addon.register()
    original_objects = set(bpy.data.objects)
    yield bpy.context
    for obj in set(bpy.data.objects) - original_objects:
        mesh = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if isinstance(mesh, bpy.types.Mesh) and mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    if registered_here:
        addon.unregister()


def make_selected_arm(context, point, angle, reverse):
    outward = Vector((cos(angle), sin(angle), 0.0))
    far = point + 12 * outward
    heading = angle if reverse else angle + pi
    points = [point, far] if reverse else [far, point]
    approach = road(context, 'road_straight', DSC_geometry_line(), 'default')
    obj = approach.create_object_3d(context, _road_params(points, heading, heading, 40.0))
    keys = ('point_type', 'point', 'heading', 'curvature', 'slope', 'lane_offset_coefficients',
            'lane_widths_left', 'lane_widths_right', 'lane_types_left', 'lane_types_right')
    snap = dict(zip(keys, helpers.point_to_road_connector(obj, point)))
    snap.update(hit_type='road', id_obj=obj['id_odr'])
    operator = SimpleNamespace(params_snap=snap, arms=[], report=fail_on_report)
    DSC_OT_roundabout_from_roads._select_arm(operator, context)
    return operator.arms[0]


def fail_on_report(_levels, message):
    raise AssertionError(message)


@mark.parametrize('dash_lane', [0, -1])
def test_road_marking_ranges_clip_solid_and_restart_dash_pattern(dsc_context, dash_lane):
    context = dsc_context
    helpers.set_connecting_road_properties(context, 'right', 'end', 3.5, 3.5)
    props = context.scene.dsc_properties.connecting_road_properties
    props.road_mark_line_length, props.road_mark_line_space = 2.0, 3.0
    for lane_id, lane in zip((0, -1), props.lanes):
        lane.road_mark_type = 'broken' if lane_id == dash_lane else 'solid'
        lane.road_mark_weight = 'standard'
        lane.road_mark_width = 0.12
        lane.road_mark_color = 'yellow' if lane_id == dash_lane else 'white'
    model = road(context, 'road_straight', DSC_geometry_line(), 'default', road_properties=props)
    params = _road_params([Vector((0, 0, 0)), Vector((12, 0, 0))], 0.0, 0.0, 40.0)
    params['road_mark_ranges'] = {dash_lane: (1.0, 8.0), -1 - dash_lane: (2.0, -1.0)}
    obj = model.create_object_3d(context, params)

    def paint_positions(color):
        return sorted({obj.data.vertices[idx].co.x for poly in obj.data.polygons
                       if obj.data.materials[poly.material_index].name == f'road_mark_{color}'
                       for idx in poly.vertices})

    yellow = paint_positions('yellow')
    first_dash = [position for position in yellow if position < 4.5]
    second_dash = [position for position in yellow if position >= 4.5]
    assert (first_dash[0], first_dash[-1]) == approx((1.0, 3.0))
    assert (second_dash[0], second_dash[-1]) == approx((6.0, 8.0))
    for poly in obj.data.polygons:
        if obj.data.materials[poly.material_index].name == 'road_mark_yellow':
            positions = [obj.data.vertices[idx].co.x for idx in poly.vertices]
            assert max(positions) <= 3.0 + 1e-6 or min(positions) >= 6.0 - 1e-6
    white = paint_positions('white')
    assert (white[0], white[-1]) == approx((2.0, 11.0))


def test_generic_roundabout_marks_selected_ends_and_cleans_up(dsc_context, monkeypatch):
    operator_type = DSC_OT_roundabout_from_roads
    operator = SimpleNamespace(arms=[], arm_markers=None, report=fail_on_report)
    for name in ('_select_arm', '_update_arm_markers', '_remove_arm_markers', '_clean_up'):
        setattr(operator, name, MethodType(getattr(operator_type, name), operator))
    context = SimpleNamespace(scene=dsc_context.scene, view_layer=dsc_context.view_layer,
        workspace=SimpleNamespace(status_text_set=Mock()),
        window=SimpleNamespace(cursor_modal_restore=Mock()))
    monkeypatch.setattr(helpers, 'get_object_xodr_by_id', lambda _: {'road_split_type': 'none'})

    def click(button):
        return operator_type.modal(operator, context, SimpleNamespace(type=button, value='RELEASE'))

    for idx, contact in enumerate(('cp_end_l', 'cp_start_l')):
        operator.params_snap = {
            'hit_type': 'road', 'id_obj': idx + 1, 'point_type': contact,
            'point': Vector((10.0 * idx, 0.0, 2.0)), 'heading': idx * pi,
            'curvature': 0.0, 'slope': 0.0, 'lane_offset_coefficients': 0.5,
            'lane_widths_left': [2.0], 'lane_widths_right': [4.0],
            'lane_types_left': ['driving'], 'lane_types_right': ['driving'],
        }
        assert click('LEFTMOUSE') == {'RUNNING_MODAL'}

    markers = operator.arm_markers
    assert markers.show_in_front
    assert markers.select_get()
    assert context.view_layer.objects.active == markers
    assert [tuple(edge.vertices) for edge in markers.data.edges] == [(0, 1), (2, 3)]
    for vertex, position in zip(markers.data.vertices,
            [(0, 2.5, 2), (0, -3.5, 2), (10, -3.5, 2), (10, 2.5, 2)]):
        assert tuple(vertex.co) == approx(position, abs=1e-6)

    assert click('RIGHTMOUSE') == {'RUNNING_MODAL'}
    assert len(markers.data.edges) == 1
    assert click('RIGHTMOUSE') == {'RUNNING_MODAL'}
    assert operator.arm_markers is None

    assert click('LEFTMOUSE') == {'RUNNING_MODAL'}
    marker_name = operator.arm_markers.name
    mesh_name = operator.arm_markers.data.name
    assert click('ESC') == {'FINISHED'}
    assert marker_name not in bpy.data.objects
    assert mesh_name not in bpy.data.meshes


def test_n_arm_modal_snaps_center_and_radius_to_grid(monkeypatch):
    from addon import roundabout

    cursor = SimpleNamespace(location=Vector())
    context = SimpleNamespace(scene=SimpleNamespace(cursor=cursor),
                              workspace=SimpleNamespace(status_text_set=Mock()))
    operator = SimpleNamespace(state='CENTER', center=Vector(), radius=0.0,
                               _finish=Mock(return_value={'FINISHED'}))

    def update_stencil(_context, point):
        operator.radius = (point - operator.center).to_2d().length

    operator._update_stencil = update_stencil
    snap = Mock(side_effect=lambda: setattr(cursor, 'location', Vector(tuple(map(round, cursor.location)))))
    monkeypatch.setattr(roundabout, 'bpy', SimpleNamespace(
        ops=SimpleNamespace(view3d=SimpleNamespace(snap_cursor_to_grid=snap))))
    monkeypatch.setattr(helpers, 'mouse_to_xy_parallel_plane',
                        lambda _context, event, z: Vector((*event.xy, z)))

    def modal(event_type, xy, ctrl):
        event = SimpleNamespace(type=event_type, value='RELEASE', xy=xy, ctrl=ctrl)
        return DSC_OT_roundabout_n_arm.modal(operator, context, event)

    assert modal('MOUSEMOVE', (1.2, 2.4), True) == {'RUNNING_MODAL'}
    assert tuple(operator.center) == (1.0, 2.0, 0.0)
    assert modal('LEFTMOUSE', (1.6, 2.4), True) == {'RUNNING_MODAL'}
    assert tuple(operator.center) == (2.0, 2.0, 0.0)
    assert modal('MOUSEMOVE', (5.2, 2.0), False) == {'RUNNING_MODAL'}
    assert operator.radius == approx(3.2)
    assert modal('MOUSEMOVE', (5.2, 2.0), True) == {'RUNNING_MODAL'}
    assert operator.radius == 3.0
    assert modal('LEFTMOUSE', (5.7, 2.0), True) == {'FINISHED'}
    assert operator.radius == 4.0
    assert snap.call_count == 4


def test_n_arm_popup_defers_placement_with_selected_counts(monkeypatch):
    from addon import roundabout

    operator = SimpleNamespace(arm_count=4, ring_lane_count=1)
    invoke_popup = Mock(return_value={'RUNNING_MODAL'})
    context = SimpleNamespace(window_manager=SimpleNamespace(invoke_popup=invoke_popup))
    place = Mock()
    defer = Mock()
    monkeypatch.setattr(helpers, 'call_operator_deferred', defer)
    monkeypatch.setattr(roundabout, 'bpy', SimpleNamespace(
        ops=SimpleNamespace(dsc=SimpleNamespace(roundabout_n_arm=place))))

    assert DSC_OT_roundabout_n_arm.invoke(operator, context, None) == {'RUNNING_MODAL'}
    invoke_popup.assert_called_once_with(operator)
    defer.assert_not_called()

    operator.arm_count, operator.ring_lane_count = 6, 3
    DSC_OT_roundabout_n_arm.cancel(operator, context)
    DSC_OT_roundabout_n_arm.cancel(operator, context)
    defer.assert_called_once()
    place.assert_not_called()
    defer.call_args.args[0]()
    place.assert_called_once_with('EXEC_DEFAULT', arm_count=6, ring_lane_count=3)


class RoundaboutExporter:
    mesh_file_type = 'glb'
    openmaterial_export = False
    dsc_export_filename = 'roundabout'

    def __init__(self, directory):
        self.directory = str(directory)

    def __getattr__(self, name):
        return getattr(DSC_OT_export, name).__get__(self, type(self))

    report = staticmethod(fail_on_report)


@mark.parametrize('angles,selected,ring_lane_count', [
    ((0.0,), True, 1),
    ((0.0, pi / 2), True, 1),
    ((0.2, 2.0, 4.3), True, 1),
    ((0.0,), False, 1),
    ((0.0, pi), False, 1),
    (tuple(idx * pi / 2 for idx in range(4)), False, 1),
    (tuple(idx * pi / 3 for idx in range(6)), False, 3),
])
def test_roundabout_surfaces_and_open_drive_junctions(
        dsc_context, tmp_path, monkeypatch, angles, selected, ring_lane_count):
    context = dsc_context
    center = Vector((4.0, -3.0, 0.0))
    arms = []
    if selected:
        _lane_configuration(context)
        for idx, angle in enumerate(angles):
            point = center + Vector((36 * cos(angle), 36 * sin(angle), 0.0))
            arms.append(make_selected_arm(context, point, angle, reverse=idx == 0))
        if len(arms) == 1:
            radius = 2 * sum(arms[0]['lane_widths_left'])
            center = arms[0]['point'] + Vector((-(radius + 3.5) / cos(pi / 5) - 3.5, 0, 0))
        else:
            radius = estimate_roundabout_radius(center, arms, 3.5)
        operator = SimpleNamespace(arms=arms[::-1], radius=0.0,
                                   report=fail_on_report, _clean_up=Mock())
        assert DSC_OT_roundabout_from_roads._create(operator, context) == {'FINISHED'}
        areas = [obj for obj in bpy.data.collections['OpenDRIVE'].objects
                 if obj.get('dsc_type') == 'junction_area']
    else:
        radius = 20.0
        operator = SimpleNamespace(center=center, radius=radius, stencil=None,
            arm_count=len(angles), ring_lane_count=ring_lane_count, report=fail_on_report)
        operator._arm_layout = MethodType(DSC_OT_roundabout_n_arm._arm_layout, operator)
        operator._remove_stencil = MethodType(DSC_OT_roundabout_n_arm._remove_stencil, operator)
        DSC_OT_roundabout_n_arm._update_stencil(operator, context, center + Vector((radius, 0, 0)))
        stencil = operator.stencil.data
        for angle, edge in zip(angles, stencil.edges[-len(angles):]):
            start = stencil.vertices[edge.vertices[0]].co
            assert start.length == approx(radius + 3.5 * ring_lane_count)
            assert tuple(start.normalized()) == approx((cos(angle), sin(angle), 0), abs=1e-6)
        preview_ends = [center + stencil.vertices[edge.vertices[1]].co
                        for edge in stencil.edges[-len(angles):]]
        assert DSC_OT_roundabout_n_arm._finish(operator, context, create=True) == {'FINISHED'}
        areas = [obj for obj in bpy.data.collections['OpenDRIVE'].objects
                 if obj.get('dsc_type') == 'junction_area']
        assert not any(obj.get('dsc_type') == 'road_straight'
                       for obj in bpy.data.collections['OpenDRIVE'].objects)
        for idx, area in enumerate(areas):
            joint = area['joints'][0]
            assert joint['id_incoming'] is None
            assert joint['contact_point_type'] == 'junction_joint_open'
            point = Vector(joint['contact_point_vec'])
            assert min((point - end).length for end in preview_ends) < 1e-4
            raycast = Mock(return_value=(True, point, Vector((0, 0, 1)), area))
            monkeypatch.setattr(helpers, 'raycast_mouse_to_dsc_object', raycast)
            snap = helpers.mouse_to_road_joint_params(context, None, road_type='road')
            assert snap['hit_type'] == 'junction_joint'
            assert snap['id_extra'] == 0
            outward = snap['heading']
            far = point + 12 * Vector((cos(outward), sin(outward), 0.0))
            link_type = 'start' if idx % 2 == 0 else 'end'
            points = [point, far] if link_type == 'start' else [far, point]
            heading = outward if link_type == 'start' else outward + pi
            model = road(context, 'road_straight', DSC_geometry_line(), 'default')
            approach = model.create_object_3d(context, _road_params(points, heading, heading, 40.0))
            helpers.create_object_xodr_links(approach, link_type, snap['point_type'],
                                             snap['id_obj'], snap['id_extra'], snap['id_lane'])
            assert area['joints'][0]['id_incoming'] == approach['id_odr']
            assert area['joints'][0]['contact_point_type'] == f'cp_{link_type}_l'
            assert helpers.mouse_to_road_joint_params(context, None, road_type='road')['hit_type'] is None

    assert len(areas) == len(angles)
    checked_bordered_edge = False
    for area in areas:
        assert area.data.polygons
        assert min((area.matrix_world @ vertex.co - center).length
                   for vertex in area.data.vertices) == approx(radius, abs=1e-4)
        arm, ring_in, ring_out = area['joints']
        movements = [obj for obj in bpy.data.collections['OpenDRIVE'].objects
                     if obj.get('id_junction') == area['id_odr']]
        assert {(obj['id_joint_start'], obj['id_joint_end']) for obj in movements} == {
            (0, 2), (1, 0), (1, 2),
        }
        expected_lane_links = {(0, -1, 2, ring_lane_count), (1, -ring_lane_count, 0, 1)}
        expected_lane_links.update((1, -idx, 2, idx) for idx in range(1, ring_lane_count + 1))
        assert {(obj['id_joint_start'], obj['id_lane_joint_start'],
                 obj['id_joint_end'], obj['id_lane_joint_end'])
                for obj in movements} == expected_lane_links
        assert len(movements) == ring_lane_count + 2
        ring = helpers.get_object_xodr_by_id(ring_out['id_incoming'])
        assert ring['lanes_left_num'] == 0 and ring['lanes_right_num'] == ring_lane_count
        assert list(ring['lanes_right_road_mark_types']) == ['broken'] * (ring_lane_count - 1) + ['solid']
        assert ring['geometry'][0]['curvature_start'] == approx(1 / radius, abs=1e-6)
        assert ring['link_predecessor_id_l'] == area['id_odr']
        assert tuple(ring['cp_start_l']) == approx(tuple(ring_out['contact_point_vec']), abs=1e-5)
        successor = helpers.get_object_xodr_by_id(ring['link_successor_id_l'])
        if successor.get('dsc_type') == 'road_arc':
            assert successor['link_predecessor_id_l'] == ring['id_odr']
            assert tuple(ring['cp_end_l']) == approx(tuple(successor['cp_start_l']), abs=1e-5)
            ring, successor = successor, helpers.get_object_xodr_by_id(successor['link_successor_id_l'])
        assert tuple(ring['cp_end_l']) == approx(tuple(successor['joints'][1]['contact_point_vec']), abs=1e-5)
        assert all(joint['id_incoming'] is not None for joint in (arm, ring_in, ring_out))
        pavement = BVHTree.FromPolygons([area.matrix_world @ v.co for v in area.data.vertices],
                                       [p.vertices[:] for p in area.data.polygons])
        outer_movement = next(obj for obj in movements if obj['id_joint_start'] == 1
                      and obj['id_joint_end'] == 2
                      and obj['id_lane_joint_start'] == -ring_lane_count)
        outer_curve = DSC_geometry_clothoid_triple()
        outer_curve.load_sections(outer_movement['geometry'])
        circulating_lane = _circulating_lane_footprint(outer_curve, outer_movement['lanes_right_widths_start'][0])
        for movement in movements:
            joint_start, joint_end = movement['id_joint_start'], movement['id_joint_end']
            lane_start = movement['id_lane_joint_start']
            assert movement.data.polygons
            assert movement.show_in_front
            if (joint_start, joint_end) == (1, 2):
                assert list(movement['lanes_right_road_mark_types']) == ['broken']
            if joint_start == 0:
                start, stop = movement['road_mark_ranges']['0']
                assert start == 0.0
                assert 0.0 < stop < movement['geometry_total_length']
            if joint_end == 0:
                start, stop = movement['road_mark_ranges']['0']
                assert 0.0 < start < stop
                assert stop == movement['geometry_total_length']
            paint_edges = {key for poly in movement.data.polygons for key in poly.edge_keys}
            assert {edge.key for edge in movement.data.edges} == paint_edges
            assert all(movement.data.materials[poly.material_index].name == 'road_mark_white'
                       for poly in movement.data.polygons)
            assert movement['link_predecessor_id_l'] == area['joints'][movement['id_joint_start']]['id_incoming']
            assert movement['link_successor_id_l'] == area['joints'][movement['id_joint_end']]['id_incoming']
            curve = DSC_geometry_clothoid_triple()
            curve.load_sections(movement['geometry'])
            curve.lane_offset_coefficients = movement['lane_offset_coefficients']
            if joint_start == 0 or joint_end == 0:
                side = 'right' if joint_start == 0 else 'left'
                lane_id = lane_start if joint_start == 0 else movement['id_lane_joint_end']
                outer_widths = arm[f'lane_widths_{side}'][abs(lane_id):]
                outer_types = arm[f'lane_types_{side}'][abs(lane_id):]
                if all(width == 0.0 or lane_type == 'border'
                       for width, lane_type in zip(outer_widths, outer_types)):
                    border = sum(outer_widths)
                    checked_bordered_edge |= border > 0.0
                    width_start = movement['lanes_right_widths_start'][0]
                    width_end = movement['lanes_right_widths_end'][0]
                    if joint_start == 0:
                        width_start += border
                    else:
                        width_end += border
                    for fraction in (0.1, 0.25, 0.5, 0.75, 0.9):
                        width = width_start + (3 * fraction**2 - 2 * fraction**3) * (width_end - width_start)
                        points, _, _ = curve.sample_cross_section(
                            curve.total_length * fraction, [-width + 0.1, -width - 0.1], False)
                        for point, inside in zip(points, (True, False)):
                            world = curve.matrix_world @ Vector(point)
                            hit, *_ = pavement.ray_cast(world + Vector((0, 0, 1)), Vector((0, 0, -1)))
                            assert (hit is not None) == inside
            if joint_start == 0 or joint_end == 0:
                cutoff = stop if joint_start == 0 else start
                for distance, inside in ((cutoff - 0.01, joint_end == 0),
                                         (cutoff + 0.01, joint_start == 0)):
                    points, _, _ = curve.sample_cross_section(distance, [0.06], False)
                    point = curve.matrix_world @ Vector(points[0])
                    hit, *_ = circulating_lane.ray_cast((point.x, point.y, 1.0), (0.0, 0.0, -1.0))
                    assert (hit is not None) == inside
            if movement == outer_movement:
                solid_start, solid_end = movement['road_mark_solid_ranges']['-1']
                paint = BVHTree.FromPolygons([movement.matrix_world @ v.co for v in movement.data.vertices],
                                           [p.vertices[:] for p in movement.data.polygons])
                for idx in range(1, 10):
                    station = solid_start + (solid_end - solid_start) * idx / 10
                    points, _, _ = curve.sample_cross_section(
                        station, [-movement['lanes_right_widths_start'][0]], False)
                    point = curve.matrix_world @ Vector(points[0])
                    hit, *_ = paint.ray_cast(point + Vector((0, 0, 1)), (0.0, 0.0, -1.0))
                    assert hit is not None
            for step in range(1, 20):
                points, _, _ = curve.sample_cross_section(curve.total_length * step / 20,
                                                         [-0.875, -2.625], False)
                for point in points:
                    world_point = curve.matrix_world @ Vector(point)
                    assert pavement.ray_cast(world_point + Vector((0, 0, 1)), Vector((0, 0, -1)))[0] is not None

    assert checked_bordered_edge
    RoundaboutExporter(tmp_path).export_openscenario()
    xml = ElementTree.parse(tmp_path / 'xodr' / 'roundabout.xodr')
    ring_roads = xml.findall('road/planView/geometry/arc/../../..')
    assert len(ring_roads) >= len(angles)
    for ring in ring_roads:
        inner = ring.find('lanes/laneSection/center/lane/roadMark')
        assert inner.attrib['type'] == 'solid'
        assert inner.attrib['color'] == 'white'
        edge = ring.find(f"lanes/laneSection/right/lane[@id='{-ring_lane_count}']/roadMark")
        assert edge.attrib['type'] == 'solid'
        assert edge.attrib['color'] == 'white'
    exported = {int(junction.attrib['id']): junction for junction in xml.findall('junction')}
    assert set(exported) == {area['id_odr'] for area in areas}
    if len(angles) == 1 or (len(angles) == 2 and selected):
        geometries = [geom for geom in xml.findall('road/planView/geometry') if geom.find('arc') is not None]
        assert len(geometries) == len(angles) + 1
        assert all(float(geom.find('arc').attrib['curvature']) == approx(1 / radius, abs=1e-6)
                   for geom in geometries)
        if len(angles) == 1:
            assert sum(float(geom.attrib['length']) for geom in geometries) == approx(8 * pi / 5 * radius)
    for area in areas:
        junction_id = area['id_odr']
        connections = exported[junction_id].findall('connection')
        assert len(connections) == ring_lane_count + 2
        arm, ring_in, ring_out = area['joints']
        ring_in_id, ring_out_id = str(ring_in['id_incoming']), str(ring_out['id_incoming'])
        through_lanes = set()
        for connection in connections:
            connector = xml.find(f"road[@id='{connection.attrib['connectingRoad']}']")
            assert connector.attrib['junction'] == str(junction_id)
            assert connector.find('link/predecessor').attrib['elementId'] == connection.attrib['incomingRoad']
            assert connector.find('link/successor').attrib['elementId'] != connection.attrib['incomingRoad']
            assert connection.find('laneLink').attrib['to'] == '-1'
            marks = connector.findall('lanes/laneSection/right/lane/roadMark')
            marking_types = [mark.attrib['type'] for mark in marks]
            if connection.attrib['incomingRoad'] == ring_in_id:
                from_lane = int(connection.find('laneLink').attrib['from'])
                if connector.find('link/successor').attrib['elementId'] == ring_out_id:
                    to_lane = int(connector.find('lanes/laneSection/right/lane/link/successor').attrib['id'])
                    through_lanes.add((from_lane, to_lane))
                    if from_lane == -1:
                        assert connector.find('lanes/laneSection/center/lane/roadMark').attrib['type'] == 'solid'
                    if from_lane == -ring_lane_count:
                        assert marking_types == ['none', 'broken', 'solid', 'broken', 'none']
                        assert float(marks[1].attrib['sOffset']) == approx(0.5)
                        offsets = [float(mark.attrib['sOffset']) for mark in marks]
                        assert all(first < second for first, second in zip(offsets, offsets[1:]))
                    else:
                        assert marking_types == ['broken']
                        assert float(marks[0].attrib['sOffset']) == 0.0
                        assert marks[0].attrib['color'] == 'white'
                else:
                    assert from_lane == -ring_lane_count
                    assert marking_types == ['solid']
                    assert float(marks[0].attrib['sOffset']) == 0.0
                    inner_marks = connector.findall('lanes/laneSection/center/lane/roadMark')
                    assert [mark.attrib['type'] for mark in inner_marks] == ['none', 'solid']
                    assert 0.0 < float(inner_marks[1].attrib['sOffset']) < float(connector.attrib['length'])
            else:
                assert connection.attrib['incomingRoad'] == str(arm['id_incoming'])
                inner_marks = connector.findall('lanes/laneSection/center/lane/roadMark')
                assert [mark.attrib['type'] for mark in inner_marks] == ['solid', 'none']
                assert 0.0 < float(inner_marks[1].attrib['sOffset']) < float(connector.attrib['length'])
                assert connector.find('lanes/laneSection/right/lane/link/successor').attrib['id'] == str(-ring_lane_count)
                assert marking_types == ['solid']
                assert float(marks[0].attrib['sOffset']) == 0.0
        assert through_lanes == {(-idx, -idx) for idx in range(1, ring_lane_count + 1)}
    if selected:
        reversed_road = str(arms[0]['id_incoming'])
        entry = xml.find(f"junction/connection[@incomingRoad='{reversed_road}']")
        assert entry.find('laneLink').attrib['from'] == '1'


def test_impossible_radius_leaves_no_partial_roundabout(dsc_context):
    origin = Vector((0.0, 0.0, 0.0))
    lanes = _lane_configuration(dsc_context)
    arms = [_make_open_arm(Vector((24*cos(a), 24*sin(a), 0.0)), a + pi, lanes)
            for a in (0.0, 2*pi/3, 4*pi/3)]
    original = set(bpy.data.objects)
    with raises(ValueError, match='smaller radius'):
        _create_roundabout(dsc_context, arms, origin, 28.0)
    assert set(bpy.data.objects) == original
