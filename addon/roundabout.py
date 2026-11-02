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

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import intersect_point_line
from math import atan2, ceil, cos, sin, pi

from . import helpers
from . junction import junction
from . road import road
from . geometry_arc import DSC_geometry_arc
from . geometry_clothoid_triple import DSC_geometry_clothoid_triple


_MAX_RING_LANES = 20


def estimate_roundabout_center(arms):
    """Estimate the intersection of the selected incoming road centerlines."""
    if not arms:
        raise ValueError('Select at least one incoming road arm.')

    # The fit of the infinite centerlines is independent of heading direction.
    a00 = a01 = a11 = b0 = b1 = 0.0
    for arm in arms:
        heading = arm['heading']
        nx, ny = -sin(heading), cos(heading)
        point = arm['point']
        projection = nx * point.x + ny * point.y
        a00 += nx * nx
        a01 += nx * ny
        a11 += ny * ny
        b0 += nx * projection
        b1 += ny * projection

    determinant = a00 * a11 - a01 * a01
    if abs(determinant) > 1e-8:
        x = (b0 * a11 - b1 * a01) / determinant
        y = (a00 * b1 - a01 * b0) / determinant
    else:
        x = sum(arm['point'].x for arm in arms) / len(arms)
        y = sum(arm['point'].y for arm in arms) / len(arms)
    z = sum(arm['point'].z for arm in arms) / len(arms)
    return Vector((x, y, z))


def estimate_roundabout_radius(center, arms, lane_width):
    """Choose a conservative ring radius that fits within the selected arms."""
    distances = [(arm['point'] - center).to_2d().length for arm in arms]
    min_distance = min(distances)
    if min_distance < 1e-3:
        raise ValueError('Selected road ends must surround the roundabout center.')
    radius = min(0.55 * min_distance, min_distance - 2.0 * lane_width)
    if radius <= 0.5:
        raise ValueError('Selected road ends are too close to fit the roundabout.')
    return radius


def _lane_configuration(context):
    properties = context.scene.dsc_properties.road_properties
    if len(properties.lanes) == 0:
        properties.init()
    widths_left, widths_right, types_left, types_right = [], [], [], []
    for lane in properties.lanes:
        if lane.side == 'left':
            widths_left.insert(0, lane.width_end)
            types_left.insert(0, lane.type)
        elif lane.side == 'right':
            widths_right.append(lane.width_end)
            types_right.append(lane.type)
    if properties.lane_offset_end < 0:
        lane_offset = -sum(widths_left[:abs(properties.lane_offset_end)])
    else:
        lane_offset = sum(widths_right[:properties.lane_offset_end])
    return widths_left, widths_right, types_left, types_right, lane_offset


def _direction(heading):
    return Vector((cos(heading), sin(heading), 0.0))


def _lane_contacts(joint, side):
    sign = -1 if side == 'right' else 1
    widths = getattr(joint, f'lane_widths_{side}')
    types = getattr(joint, f'lane_types_{side}')
    lateral = joint.lane_offset
    normal = _direction(joint.heading + pi / 2.0)
    for idx, (width, lane_type) in enumerate(zip(widths, types), 1):
        if width > 0.0 and helpers.get_lane_connection_group(lane_type) == 'driving':
            scale = 1.0 - lateral * joint.curvature
            if scale <= 0.0:
                raise ValueError('A road approach curves too tightly at its contact point.')
            yield sign * idx, joint.contact_point_vec + lateral * normal, width, joint.curvature / scale
        lateral += sign * width


def _circulating_lane_footprint(geometry, width):
    steps = max(1, ceil(geometry.total_length / 0.25))
    vertices = []
    for idx in range(steps + 1):
        points, _, _ = geometry.sample_cross_section(
            geometry.total_length * idx / steps, [0.0, -width], False)
        for point in points:
            world = geometry.matrix_world @ Vector(point)
            vertices.append((world.x, world.y, 0.0))
    faces = [(idx, idx + 1, idx + 3, idx + 2) for idx in range(0, 2 * steps, 2)]
    return BVHTree.FromPolygons(vertices, faces)


def _inner_mark_cutoff(geometry, circulating_lane, half_mark_width, *, reverse=False):
    length = geometry.total_length

    def station(distance):
        return length - distance if reverse else distance

    def overlaps(distance):
        points, _, _ = geometry.sample_cross_section(station(distance), [half_mark_width], False)
        point = geometry.matrix_world @ Vector(points[0])
        hit, *_ = circulating_lane.ray_cast((point.x, point.y, 1.0), (0.0, 0.0, -1.0))
        return hit is not None

    if overlaps(0.0):
        return station(0.0)
    steps = max(1, ceil(length / 0.25))
    for idx in range(1, steps + 1):
        upper = length * idx / steps
        if overlaps(upper):
            lower = length * (idx - 1) / steps
            while upper - lower > 0.001:
                midpoint = (lower + upper) / 2.0
                if overlaps(midpoint):
                    upper = midpoint
                else:
                    lower = midpoint
            return station(lower)
    return station(length)


def _connector_params(start, end, lane_start, lane_end, speed):
    return {
        'points': [lane_start[1], lane_end[1]],
        'heading_start': start.heading, 'heading_end': end.heading - pi,
        'curvature_start': lane_start[3], 'curvature_end': -lane_end[3],
        'slope_start': start.slope, 'slope_end': -end.slope,
        'connected_start': True, 'connected_end': True,
        'normal_start': Vector((0.0, 0.0, 1.0)), 'design_speed': speed,
        'connector_paint_only': True,
    }


def _marking_point(geometry, station, lateral):
    points, _, _ = geometry.sample_cross_section(station, [lateral], False)
    return (geometry.matrix_world @ Vector(points[0])).to_2d()


def _circulating_station(geometry, width, point):
    steps = max(1, ceil(geometry.total_length / 0.25))
    step = geometry.total_length / steps
    previous = _marking_point(geometry, 0.0, -width)
    best = (float('inf'), 0.0)
    for idx in range(steps):
        following = _marking_point(geometry, (idx + 1) * step, -width)
        _, fraction = intersect_point_line(point, previous, following)
        fraction = min(max(fraction, 0.0), 1.0)
        distance = (point - previous.lerp(following, fraction)).length_squared
        best = min(best, (distance, (idx + fraction) * step))
        previous = following
    return best[1]


def _create_junction_connectors(context, area, junction_model, created, links):
    """Build entry, exit and through movements at a single arm."""
    road_props = context.scene.dsc_properties.road_properties
    connector_props = context.scene.dsc_properties.connecting_road_properties
    connector_model = road(context, 'junction_connecting_road',
        DSC_geometry_clothoid_triple(), 'hermite')
    surface_vertices = [area.matrix_world @ vertex.co for vertex in area.data.vertices]
    surface = BVHTree.FromPolygons(surface_vertices, [poly.vertices[:] for poly in area.data.polygons])
    ray_height = max(vertex.z for vertex in surface_vertices) + 1.0

    arm, ring_in, ring_out = junction_model.joints
    entry_lanes = list(_lane_contacts(arm, 'right'))
    exit_lanes = list(_lane_contacts(arm, 'left'))
    ring_in_lanes = list(_lane_contacts(ring_in, 'right'))
    ring_out_lanes = list(_lane_contacts(ring_out, 'left'))
    outer_curve = DSC_geometry_clothoid_triple()
    outer_curve.update(_connector_params(ring_in, ring_out, ring_in_lanes[-1], ring_out_lanes[-1],
                                        road_props.design_speed), 0.0, 0.0, connector_model.geometry_solver)
    if not outer_curve.sections[-1]['valid']:
        raise ValueError('Could not generate a roundabout lane connection.')
    outer_width = ring_in_lanes[-1][2]
    circulating_lane = _circulating_lane_footprint(outer_curve, outer_width)
    middle_stations = []
    # Use the outer lane for entry and exit; keep through traffic in its lane.
    movements = (
        (arm, ring_out, ((lane, ring_out_lanes[-1]) for lane in entry_lanes)),
        (ring_in, arm, ((ring_in_lanes[-1], lane) for lane in exit_lanes)),
        (ring_in, ring_out, zip(ring_in_lanes, ring_out_lanes)),
    )
    for start, end, lane_pairs in movements:
        for lane_start, lane_end in lane_pairs:
            id_start, _, width_start, _ = lane_start
            id_end, _, width_end, _ = lane_end
            helpers.set_connecting_road_properties(context, 'right', 'end', width_start, width_end)
            mark_ranges = {}
            through = start == ring_in and end == ring_out
            dashed = through and id_start == ring_in_lanes[-1][0]
            if ((start == arm and id_start == entry_lanes[-1][0])
                    or (end == arm and id_end == exit_lanes[-1][0])):
                connector_props.lanes[1].road_mark_type = 'solid'
            if not through or id_start == -1:
                connector_props.lanes[0].road_mark_type = 'solid'
            if through:
                connector_props.lanes[1].road_mark_type = 'broken'
            if dashed:
                mark_ranges[-1] = (0.5, -0.5)
            for lane in connector_props.lanes:
                if lane.road_mark_type != 'none':
                    lane.road_mark_weight = 'standard'
                    lane.road_mark_width = 0.12
                    lane.road_mark_color = 'white'
            params = _connector_params(start, end, lane_start, lane_end, road_props.design_speed)
            params['road_mark_ranges'] = mark_ranges
            if not through:
                geometry = connector_model.geometry
                geometry.update(params, 0.0, 0.0, connector_model.geometry_solver)
                if geometry.sections[-1]['valid']:
                    half_width = connector_props.lanes[0].road_mark_width / 2.0
                    cutoff = _inner_mark_cutoff(geometry, circulating_lane, half_width, reverse=end == arm)
                    mark_ranges[0] = (0.0, cutoff) if start == arm else (cutoff, None)
                    if ((start == arm and id_start == entry_lanes[0][0])
                            or (end == arm and id_end == exit_lanes[0][0])):
                        middle_stations.append(_circulating_station(
                            outer_curve, outer_width, _marking_point(geometry, cutoff, 0.0)))
            if dashed and len(middle_stations) == 2:
                params['road_mark_solid_ranges'] = {'-1': sorted(middle_stations)}
            dash_pattern = connector_props.road_mark_line_length, connector_props.road_mark_line_space
            if dashed:
                connector_props.road_mark_line_length, connector_props.road_mark_line_space = 1.0, 1.5
            try:
                connector = connector_model.create_object_3d(context, params)
            finally:
                if dashed:
                    connector_props.road_mark_line_length, connector_props.road_mark_line_space = dash_pattern
            if connector is None:
                raise ValueError('Could not generate a roundabout lane connection.')
            created.append(connector)
            connector.show_in_front = bool(connector.data.polygons)
            inverse = connector.matrix_world.inverted()
            for vertex_idx in {idx for poly in connector.data.polygons for idx in poly.vertices}:
                vertex = connector.data.vertices[vertex_idx]
                point = connector.matrix_world @ vertex.co
                hit, *_ = surface.ray_cast((point.x, point.y, ray_height), (0.0, 0.0, -1.0))
                point.z = (hit.z if hit is not None else point.z) + 0.01
                vertex.co = inverse @ point
            connector['dsc_roundabout_id'] = area['dsc_roundabout_id']
            links.append((connector, area, start.id_joint, id_start, end.id_joint, id_end))


def _approach_edge(start, heading_start, end, heading_end, slope_start, slope_end):
    """Sample a tangent-matched edge within the triangle of its end tangents."""
    first, last = _direction(heading_start), _direction(heading_end)
    delta = end - start
    determinant = first.cross(last).z
    if abs(determinant) < 1e-6:
        raise ValueError('A road approach is too skewed to join the roundabout.')
    distance_start = delta.cross(last).z / determinant
    distance_end = first.cross(delta).z / determinant
    if min(distance_start, distance_end) <= 0.0:
        raise ValueError('Move the road ends farther from the ring or use a smaller radius.')
    p1 = start + first * (2.0 * distance_start / 3.0)
    p1.z += slope_start * (2.0 * distance_start / 3.0)
    p2 = end - last * (2.0 * distance_end / 3.0)
    p2.z -= slope_end * (2.0 * distance_end / 3.0)
    return [(1-t)**3 * start + 3*t*(1-t)**2 * p1 + 3*t*t*(1-t) * p2 + t**3 * end
            for t in (idx / 16 for idx in range(1, 16))]


def _connector_surface_edge(start, end, lane_start, lane_end, speed, *, border_start=0.0, border_end=0.0):
    curve = DSC_geometry_clothoid_triple()
    curve.update(_connector_params(start, end, lane_start, lane_end, speed), 0.0, 0.0, 'hermite')
    if not curve.sections[-1]['valid']:
        raise ValueError('Could not generate a roundabout lane connection.')
    steps = max(2, ceil(curve.total_length / 0.25))
    edge = []
    width_start, width_end = lane_start[2] + border_start, lane_end[2] + border_end
    for idx in range(1, steps):
        fraction = idx / steps
        width = width_start + (3 * fraction**2 - 2 * fraction**3) * (width_end - width_start)
        points, _, _ = curve.sample_cross_section(curve.total_length * fraction, [-width], False)
        edge.append(curve.matrix_world @ Vector(points[0]))
    return edge


def _approach_border(arm, side, lane_id):
    widths = getattr(arm, f'lane_widths_{side}')[abs(lane_id):]
    types = getattr(arm, f'lane_types_{side}')[abs(lane_id):]
    if any(width > 0.0 and lane_type != 'border' for width, lane_type in zip(widths, types)):
        return None
    return sum(widths)


def _junction_surface(joints, center, radius, angle_in, angle_out, speed):
    arm, ring_in, ring_out = joints
    entry = ring_in.edge_point('right')
    arm_left = arm.edge_point('left')
    arm_right = arm.edge_point('right')
    exit = ring_out.edge_point('left')
    outgoing_edge = _approach_edge(entry, ring_in.heading, arm_left, arm.heading + pi, 0.0, -arm.slope)
    incoming_edge = _approach_edge(arm_right, arm.heading, exit, ring_out.heading - pi, arm.slope, 0.0)
    outgoing = list(_lane_contacts(arm, 'left'))
    incoming = list(_lane_contacts(arm, 'right'))
    left_border = _approach_border(arm, 'left', outgoing[-1][0]) if outgoing else None
    right_border = _approach_border(arm, 'right', incoming[-1][0]) if incoming else None
    if left_border is not None:
        ring_lane = list(_lane_contacts(ring_in, 'right'))[-1]
        outgoing_edge = _connector_surface_edge(ring_in, arm, ring_lane, outgoing[-1], speed,
                                                border_end=left_border)
    if right_border is not None:
        ring_lane = list(_lane_contacts(ring_out, 'left'))[-1]
        incoming_edge = _connector_surface_edge(arm, ring_out, incoming[-1], ring_lane, speed,
                                                border_start=right_border)
    steps = max(2, ceil((angle_out - angle_in) * radius / 0.5))
    inner_edge = [
        center + radius * _direction(angle_out - (angle_out - angle_in) * idx / steps)
        for idx in range(1, steps)]
    return [
        ring_in.contact_point_vec, entry,
        *outgoing_edge,
        arm_left, arm_right,
        *incoming_edge,
        exit, ring_out.contact_point_vec, *inner_edge,
    ]


def _road_params(points, heading_start, heading_end, design_speed, curvature=0.0):
    return {
        'points': points,
        'heading_start': heading_start,
        'heading_end': heading_end,
        'curvature_start': curvature,
        'curvature_end': curvature,
        'slope_start': 0.0,
        'slope_end': 0.0,
        'connected_start': False,
        'connected_end': False,
        'normal_start': Vector((0.0, 0.0, 1.0)),
        'design_speed': design_speed,
    }


def _link_roundabout_road(obj, area, joint_id, contact, link):
    obj[f'link_{link}_id_l'] = area['id_odr']
    obj[f'link_{link}_cp_l'] = 'junction_joint'
    area['joints'][joint_id]['id_incoming'] = obj['id_odr']
    area['joints'][joint_id]['contact_point_type'] = contact


def _set_ring_properties(context, lane_width, lane_count):
    props = context.scene.dsc_properties.connecting_road_properties
    props.lock_lanes = True
    try:
        props.clear_lanes()
        props.num_lanes_left = 0
        props.num_lanes_right = lane_count
        props.lane_offset_start = 0
        props.lane_offset_end = 0
        props.add_lane('center', 'driving', 0.0, 0.0, 'solid', 'standard', 0.12, 'white')
        for idx in range(lane_count):
            props.add_lane('right', 'driving', lane_width, lane_width,
                'solid' if idx == lane_count - 1 else 'broken', 'standard', 0.12, 'white')
    finally:
        props.lock_lanes = False
    return props


def _ring_joint_angle(gap_before, gap_after):
    return min(pi / 5.0, 0.45 * gap_before, 0.45 * gap_after)


def _create_roundabout(context, arms, center, radius, *, ring_lane_count=1):
    """Create a junction area for each arm and circular arc roads between them."""
    if not arms:
        raise ValueError('A roundabout needs at least one incoming road arm.')
    if radius <= 0.5:
        raise ValueError('Roundabout radius must be greater than 0.5 m.')
    if not 1 <= ring_lane_count <= _MAX_RING_LANES:
        raise ValueError(f'A roundabout needs between 1 and {_MAX_RING_LANES} circulating lanes.')

    ordered_arms = sorted(arms, key=lambda arm: atan2(
        (arm['point'] - center).y, (arm['point'] - center).x) % (2.0 * pi))
    angles = [atan2((arm['point'] - center).y, (arm['point'] - center).x) % (2.0 * pi)
              for arm in ordered_arms]
    gaps = [end - start for start, end in zip(angles, angles[1:] + [angles[0] + 2.0 * pi])]
    if any(gap <= 1e-4 or (len(arms) > 2 and gap >= pi - 1e-4) for gap in gaps):
        raise ValueError('Selected arms must be distinct and distributed around the center.')

    road_props = context.scene.dsc_properties.road_properties
    width = helpers.round_float_property(road_props.width_driving)
    if width <= 0.0:
        raise ValueError('Roundabout driving lane width must be greater than zero.')
    ring_widths = [width] * ring_lane_count
    ring_types = ['driving'] * ring_lane_count
    layouts = []
    junctions = []
    for idx, (arm, angle) in enumerate(zip(ordered_arms, angles)):
        angle_offset = _ring_joint_angle(gaps[idx - 1], gaps[idx])
        incoming_angle = angle - angle_offset
        outgoing_angle = angle + angle_offset
        point_in = center + radius * _direction(incoming_angle)
        point_out = center + radius * _direction(outgoing_angle)

        junction_model = junction(context)
        lane_offset = arm.get('lane_offset', 0.0)
        if arm.get('id_incoming') is None:
            junction_model.add_joint_open(
                arm['point'], arm['heading'], arm.get('slope', 0.0),
                arm.get('lane_offset', lane_offset), arm['lane_widths_left'],
                arm['lane_widths_right'], arm['lane_types_left'], arm['lane_types_right'],
                arm.get('height_curb', 0.0))
        else:
            if not junction_model.add_joint_incoming(
                    arm['id_incoming'], arm['contact_point_type'], arm['point'],
                    arm['heading'], arm.get('curvature', 0.0), arm.get('slope', 0.0),
                    arm.get('lane_offset', lane_offset), arm['lane_widths_left'],
                    arm['lane_widths_right'], arm['lane_types_left'],
                    arm['lane_types_right'], arm.get('height_curb', 0.0)):
                raise ValueError('A selected road may only be used once.')

        junction_model.add_joint_open(
            point_in, incoming_angle + pi / 2.0, 0.0, 0.0, [], ring_widths, [], ring_types)
        junction_model.add_joint_open(
            point_out, outgoing_angle - pi / 2.0, 0.0, 0.0, ring_widths, [], ring_types, [])
        junction_model.joints[1].curvature = 1.0 / radius
        junction_model.joints[2].curvature = -1.0 / radius
        arm_joint = junction_model.joints[0]
        if not any(_lane_contacts(arm_joint, 'left')) and not any(_lane_contacts(arm_joint, 'right')):
            raise ValueError('Every roundabout approach needs a driving lane.')
        if (arm['point'] - center).dot(_direction(arm['heading'])) >= 0.0:
            raise ValueError('Selected road ends must point toward the roundabout.')
        surface = _junction_surface(junction_model.joints, center, radius, incoming_angle, outgoing_angle,
                        road_props.design_speed)
        layouts.append((junction_model, surface))

    created, links = [], []
    try:
        for model, surface in layouts:
            area = model.create_object_3d(surface=surface)
            created.append(area)
            junctions.append(area)
            area['dsc_roundabout_id'] = junctions[0]['id_odr']

        ring_props = _set_ring_properties(context, width, ring_lane_count)
        for idx, (model, _) in enumerate(layouts):
            next_idx = (idx + 1) % len(layouts)
            start = model.joints[2]
            end = layouts[next_idx][0].joints[1]
            angle_start = start.heading + pi / 2.0
            angle_end = end.heading - pi / 2.0
            if next_idx == 0:
                angle_end += 2.0 * pi
            span = angle_end - angle_start
            # The arc solver only supports turns up to a half circle.
            count = 1 if span < pi - 1e-4 else ceil(span / (pi - 1e-4))
            point, heading = start.contact_point_vec, start.heading + pi
            previous = None
            for section in range(1, count + 1):
                angle = angle_start + span * section / count
                next_point = (end.contact_point_vec if section == count
                              else center + radius * _direction(angle))
                next_heading = angle + pi / 2.0
                road_model = road(context, 'road_arc', DSC_geometry_arc(), 'default',
                                  road_properties=ring_props)
                params = _road_params([point, next_point], heading, next_heading,
                                      road_props.design_speed, 1.0 / radius)
                arc = road_model.create_object_3d(context, params)
                if arc is None:
                    raise ValueError('Could not generate a valid roundabout arc road.')
                created.append(arc)
                arc['dsc_roundabout_id'] = junctions[0]['id_odr']
                if previous is None:
                    _link_roundabout_road(arc, junctions[idx], start.id_joint, 'cp_start_l', 'predecessor')
                else:
                    helpers.create_object_xodr_links(arc, 'start', 'cp_end_l', previous['id_odr'], None, None)
                previous = arc
                point, heading = next_point, next_heading
            _link_roundabout_road(previous, junctions[next_idx], end.id_joint, 'cp_end_l', 'successor')

        for (model, _), area in zip(layouts, junctions):
            _create_junction_connectors(context, area, model, created, links)
    except (ValueError, RuntimeError):
        for obj in reversed(created):
            mesh = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        raise

    # Publish external links only after every movement has been built.
    for connector, area, start, lane_start, end, lane_end in links:
        helpers.create_object_xodr_links(connector, 'start', 'junction_joint_open',
            area['id_odr'], start, lane_start)
        helpers.create_object_xodr_links(connector, 'end', 'junction_joint_open',
            area['id_odr'], end, lane_end)

    return junctions


def _make_open_arm(point, heading, lane_data, slope=0.0):
    widths_left, widths_right, types_left, types_right, lane_offset = lane_data
    return {
        'point': point.copy(),
        'heading': heading,
        'slope': slope,
        'lane_offset': lane_offset,
        'lane_widths_left': widths_left[:],
        'lane_widths_right': widths_right[:],
        'lane_types_left': types_left[:],
        'lane_types_right': types_right[:],
    }


class DSC_OT_roundabout_n_arm(bpy.types.Operator):
    bl_idname = 'dsc.roundabout_n_arm'
    bl_label = 'N-arm roundabout'
    bl_description = 'Choose the number of arms and ring lanes, then place the roundabout'
    bl_options = {'UNDO'}

    arm_count: bpy.props.IntProperty(
        name='Arms', description='Number of evenly spaced approaches',
        default=4, min=1, max=32, soft_max=12)
    ring_lane_count: bpy.props.IntProperty(
        name='Ring lanes', description='Number of counterclockwise driving lanes',
        default=1, min=1, max=_MAX_RING_LANES, soft_max=4)

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == 'VIEW_3D'

    def invoke(self, context, event):
        self._setup_open = True
        return context.window_manager.invoke_popup(self)

    def draw(self, context):
        self.layout.prop(self, 'arm_count')
        self.layout.prop(self, 'ring_lane_count')

    def cancel(self, context):
        if getattr(self, '_setup_open', False):
            self._setup_open = False
            arm_count, ring_lane_count = self.arm_count, self.ring_lane_count
            helpers.call_operator_deferred(lambda: bpy.ops.dsc.roundabout_n_arm(
                'EXEC_DEFAULT', arm_count=arm_count, ring_lane_count=ring_lane_count))

    def execute(self, context):
        self._setup_open = False
        self.state = 'CENTER'
        self.center = Vector((0.0, 0.0, 0.0))
        self.radius = 0.0
        self.stencil = None
        bpy.ops.object.select_all(action='DESELECT')
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def _arm_layout(self, lane_width, radius):
        gap = 2.0 * pi / self.arm_count
        outer_radius = radius + self.ring_lane_count * lane_width
        tangent_clearance = outer_radius / cos(_ring_joint_angle(gap, gap)) + lane_width
        joint_distance = max(tangent_clearance, radius + max(2.0 * lane_width, 2.0 * radius / 3.0))
        return joint_distance, [idx * gap for idx in range(self.arm_count)]

    def _remove_stencil(self):
        if self.stencil is not None:
            mesh = self.stencil.data
            bpy.data.objects.remove(self.stencil, do_unlink=True)
            self.stencil = None
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)

    def _update_stencil(self, context, point):
        radius = (point - self.center).to_2d().length
        self.radius = radius
        if radius <= 1e-3:
            self._remove_stencil()
            return
        vertices = []
        edges = []
        samples = 64
        width = helpers.round_float_property(context.scene.dsc_properties.road_properties.width_driving)
        for lane_idx in range(self.ring_lane_count + 1):
            ring_radius = radius + lane_idx * width
            base = len(vertices)
            for idx in range(samples):
                angle = 2.0 * pi * idx / samples
                vertices.append(ring_radius * _direction(angle))
                edges.append((base + idx, base + (idx + 1) % samples))
        joint_distance, angles = self._arm_layout(width, radius)
        for angle in angles:
            base = len(vertices)
            vertices.extend([
                (radius + self.ring_lane_count * width) * _direction(angle),
                joint_distance * _direction(angle),
            ])
            edges.append((base, base + 1))
        mesh = bpy.data.meshes.new('dsc_roundabout_stencil')
        mesh.from_pydata(vertices, edges, [])
        if self.stencil is None:
            self.stencil = bpy.data.objects.new('dsc_roundabout_stencil', mesh)
            context.scene.collection.objects.link(self.stencil)
        else:
            old_mesh = self.stencil.data
            self.stencil.data = mesh
            if old_mesh.users == 0:
                bpy.data.meshes.remove(old_mesh)
        self.stencil.location = self.center

    def _finish(self, context, create=False):
        if create:
            lane_data = _lane_configuration(context)
            width = helpers.round_float_property(context.scene.dsc_properties.road_properties.width_driving)
            joint_distance, angles = self._arm_layout(width, self.radius)
            max_half_width = max(sum(lane_data[0]) + lane_data[4], sum(lane_data[1]) - lane_data[4])
            gap = 2.0 * pi / self.arm_count
            outer_radius = self.radius + self.ring_lane_count * width
            if outer_radius * sin(_ring_joint_angle(gap, gap)) <= max_half_width:
                self.report({'WARNING'}, 'Increase the island radius to fit the approaches.')
                return {'RUNNING_MODAL'}
            arms = [_make_open_arm(self.center + joint_distance * _direction(angle),
                                   angle + pi, lane_data) for angle in angles]
            try:
                _create_roundabout(context, arms, self.center, self.radius,
                                   ring_lane_count=self.ring_lane_count)
            except (ValueError, RuntimeError) as error:
                self.report({'WARNING'}, str(error))
                return {'RUNNING_MODAL'}
        self._remove_stencil()
        context.workspace.status_text_set(None)
        context.window.cursor_modal_restore()
        return {'FINISHED'}

    def modal(self, context, event):
        context.workspace.status_text_set(
            'LEFTMOUSE: place center, then set radius and click; CTRL: snap to grid; ESC: cancel')
        if event.type in {'NONE', 'TIMER', 'TIMER_REPORT', 'WINDOW_DEACTIVATE'}:
            return {'PASS_THROUGH'}
        place = event.type == 'LEFTMOUSE' and event.value == 'RELEASE'
        if event.type == 'MOUSEMOVE' or place:
            cursor = context.scene.cursor
            cursor.location = helpers.mouse_to_xy_parallel_plane(context, event,
                self.center.z if not place or self.state == 'RADIUS' else 0.0)
            if event.ctrl:
                bpy.ops.view3d.snap_cursor_to_grid()
            point = cursor.location.copy()
        if event.type == 'MOUSEMOVE':
            if self.state == 'CENTER':
                self.center = point
            else:
                self._update_stencil(context, point)
        elif place:
            if self.state == 'CENTER':
                self.center = point
                self.state = 'RADIUS'
                self._update_stencil(context, self.center + Vector((1.0, 0.0, 0.0)))
                return {'RUNNING_MODAL'}
            self._update_stencil(context, point)
            if self.radius > 0.5:
                return self._finish(context, create=True)
        elif event.type == 'ESC' and event.value == 'RELEASE':
            return self._finish(context)
        elif event.type == 'RIGHTMOUSE' and event.value == 'RELEASE':
            if self.state == 'RADIUS':
                self._remove_stencil()
                self.state = 'CENTER'
                return {'RUNNING_MODAL'}
            return self._finish(context)
        elif event.type in {'RET', 'SPACE'}:
            if self.state == 'RADIUS' and self.radius > 0.5:
                return self._finish(context, create=True)
        return {'RUNNING_MODAL'}


class DSC_OT_roundabout_from_roads(bpy.types.Operator):
    bl_idname = 'dsc.roundabout_from_roads'
    bl_label = 'Generic roundabout'
    bl_description = 'Connect one or more free road ends to a one-way roundabout'
    bl_options = {'REGISTER', 'UNDO'}

    radius: bpy.props.FloatProperty(
        name='Island radius', description='0 chooses a radius from the selected roads',
        default=0.0, min=0.0, subtype='DISTANCE', unit='LENGTH')

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == 'VIEW_3D'

    def invoke(self, context, event):
        del event
        self.state = 'SELECT_INCOMING'
        self.arms = []
        self.arm_markers = None
        self.params_snap = {'hit_type': None}
        bpy.ops.object.select_all(action='DESELECT')
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def _remove_arm_markers(self):
        if self.arm_markers is not None:
            mesh = self.arm_markers.data
            bpy.data.objects.remove(self.arm_markers, do_unlink=True)
            self.arm_markers = None
            bpy.data.meshes.remove(mesh)

    def _update_arm_markers(self, context):
        if not self.arms:
            self._remove_arm_markers()
            return
        if self.arm_markers is None:
            mesh = bpy.data.meshes.new('dsc_roundabout_arm_markers')
            self.arm_markers = bpy.data.objects.new(mesh.name, mesh)
            self.arm_markers.show_in_front = True
            context.scene.collection.objects.link(self.arm_markers)
            helpers.select_activate_object(context, self.arm_markers)
        else:
            mesh = self.arm_markers.data
            mesh.clear_geometry()

        vertices = []
        for arm in self.arms:
            left = _direction(arm['heading'] + pi / 2.0)
            lane_center = arm['point'] + arm['lane_offset'] * left
            vertices.extend((lane_center + sum(arm['lane_widths_left']) * left,
                             lane_center - sum(arm['lane_widths_right']) * left))
        mesh.from_pydata(vertices, [(idx, idx + 1) for idx in range(0, len(vertices), 2)], [])

    def _clean_up(self, context):
        self._remove_arm_markers()
        context.workspace.status_text_set(None)
        context.window.cursor_modal_restore()
        if bpy.context.active_object and bpy.context.active_object.mode == 'EDIT':
            bpy.ops.object.mode_set(mode='OBJECT')

    def cancel(self, context):
        self._clean_up(context)

    def _select_arm(self, context):
        snap = self.params_snap
        if snap.get('hit_type') != 'road':
            self.report({'WARNING'}, 'Select a free road end.')
            return
        if any(arm['id_incoming'] == snap['id_obj'] for arm in self.arms):
            self.report({'WARNING'}, 'This road is already selected.')
            return
        contact_s_is_end = snap['point_type'].startswith('cp_end')
        road_obj = helpers.get_object_xodr_by_id(snap['id_obj'])
        if road_obj is None:
            self.report({'WARNING'}, 'The selected road no longer exists.')
            return
        endpoint = 'end' if contact_s_is_end else 'start'
        link = 'successor' if contact_s_is_end else 'predecessor'
        if road_obj['road_split_type'] == endpoint or f'link_{link}_id_l' in road_obj:
            self.report({'WARNING'}, 'Select an unconnected road end without a split.')
            return
        if contact_s_is_end:
            widths_left, widths_right = snap['lane_widths_left'], snap['lane_widths_right']
            types_left, types_right = snap['lane_types_left'], snap['lane_types_right']
        else:
            widths_left, widths_right = snap['lane_widths_right'], snap['lane_widths_left']
            types_left, types_right = snap['lane_types_right'], snap['lane_types_left']
        lane_offset = snap['lane_offset_coefficients']
        self.arms.append({
            'id_incoming': snap['id_obj'],
            'contact_point_type': snap['point_type'],
            'point': snap['point'].copy(),
            'heading': snap['heading'],
            'curvature': snap['curvature'],
            'slope': snap['slope'],
            'lane_offset': lane_offset if contact_s_is_end else -lane_offset,
            'lane_widths_left': list(widths_left),
            'lane_widths_right': list(widths_right),
            'lane_types_left': list(types_left),
            'lane_types_right': list(types_right),
            'height_curb': snap.get('height_curb', 0.0),
        })
        return True

    def _create(self, context):
        if not self.arms:
            self.report({'WARNING'}, 'Select at least one incoming road arm.')
            return {'RUNNING_MODAL'}
        try:
            lane_width = context.scene.dsc_properties.road_properties.width_driving
            if len(self.arms) == 1:
                arm = self.arms[0]
                half_width = max(sum(arm['lane_widths_left']) + arm['lane_offset'],
                                 sum(arm['lane_widths_right']) - arm['lane_offset'])
                radius = self.radius or max(2.0 * lane_width, 2.0 * half_width)
                angle_offset = _ring_joint_angle(2.0 * pi, 2.0 * pi)
                distance = (radius + lane_width) / cos(angle_offset) + lane_width
                center = arm['point'] + distance * _direction(arm['heading'])
            else:
                center = estimate_roundabout_center(self.arms)
                radius = self.radius or estimate_roundabout_radius(center, self.arms, lane_width)
            _create_roundabout(context, self.arms, center, radius)
        except (ValueError, RuntimeError) as error:
            self.report({'WARNING'}, str(error))
            return {'RUNNING_MODAL'}
        self._clean_up(context)
        return {'FINISHED'}

    def modal(self, context, event):
        context.workspace.status_text_set(
            'LEFTMOUSE: select incoming road ends, RIGHTMOUSE: undo selection, '
            'SPACE/RETURN: create roundabout, ESC: cancel')
        if event.type in {'NONE', 'TIMER', 'TIMER_REPORT', 'EVT_TWEAK_L', 'WINDOW_DEACTIVATE'}:
            return {'PASS_THROUGH'}
        if event.type == 'MOUSEMOVE':
            self.params_snap = helpers.mouse_to_road_joint_params(
                context, event, road_type='road')
            if self.params_snap.get('hit_type') is not None:
                context.scene.cursor.location = self.params_snap['point']
            else:
                context.scene.cursor.location = helpers.mouse_to_xy_parallel_plane(context, event, 0.0)
        elif event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            if self._select_arm(context):
                self._update_arm_markers(context)
        elif event.type == 'RIGHTMOUSE' and event.value == 'RELEASE':
            if self.arms:
                self.arms.pop()
                self._update_arm_markers(context)
            else:
                self._clean_up(context)
                return {'FINISHED'}
        elif event.type in {'RET', 'SPACE'}:
            return self._create(context)
        elif event.type == 'ESC' and event.value == 'RELEASE':
            self._clean_up(context)
            return {'FINISHED'}
        elif event.type == 'WHEELUPMOUSE':
            bpy.ops.view3d.zoom(mx=0, my=0, delta=1, use_cursor_init=False)
        elif event.type == 'WHEELDOWNMOUSE':
            bpy.ops.view3d.zoom(mx=0, my=0, delta=-1, use_cursor_init=True)
        elif event.type == 'MIDDLEMOUSE' and event.alt and event.value == 'RELEASE':
            bpy.ops.view3d.view_center_cursor()
        return {'RUNNING_MODAL'}
