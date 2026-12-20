import bpy
from math import cos, floor, radians, sin
from mathutils import Matrix, Vector

from . import helpers


def get_max_num_spots(road_length, spot_length, spot_width, spot_angle_degrees):
    spot_angle = radians(spot_angle_degrees)
    cos_angle = abs(cos(spot_angle))
    sin_angle = abs(sin(spot_angle))
    half_station_extent = (
        spot_length * cos_angle + spot_width * sin_angle
        + 0.12 * (cos_angle + sin_angle)) / 2.0
    available_length = max(0.0, road_length - 2.0 * half_station_extent)
    pitch = spot_length if sin_angle <= 1e-8 else spot_width / sin_angle
    return max(1, min(100, floor(available_length / pitch) + 1))


class road_object_parking_spots:

    def __init__(self, context, road_object_type):
        self.context = context
        self.road_object_type = road_object_type

    def create_object_3d(self, context, params_input, id_road, road_obj, geometry):
        valid, mesh, matrix_world, materials = self.update_params_get_mesh(
            context, params_input, road_obj, geometry, wireframe=False)
        if not valid:
            return None
        id_obj = helpers.get_new_id_opendrive(context)
        obj_name = self.road_object_type + '_' + str(id_obj)
        mesh.name = obj_name
        obj = bpy.data.objects.new(mesh.name, mesh)
        obj.show_in_front = True
        obj.matrix_world = matrix_world
        helpers.link_object_opendrive(context, obj)
        helpers.select_activate_object(context, obj)
        helpers.assign_materials(obj)
        for polygon in obj.data.polygons:
            polygon.material_index = helpers.get_material_index(obj, 'road_mark_white')
        context.area.spaces.active.shading.color_type = 'TEXTURE'
        obj['dsc_category'] = 'OpenDRIVE'
        obj['dsc_type'] = 'road_object'
        obj['road_object_type'] = self.road_object_type
        obj['id_odr'] = id_obj
        obj['id_road'] = id_road
        obj['position_s'] = params_input['point_s']
        obj['position_t'] = params_input['point_t']
        obj['width'] = params_input.get('spot_width', 2.5)
        obj['length'] = params_input['spot_length']
        obj['num_spots'] = params_input['num_spots']
        obj['spot_angle'] = params_input.get('spot_angle', 0)
        obj['lane_side'] = params_input['lane_side']
        obj['lane_index'] = params_input['lane_index']
        obj['lane_inset'] = params_input['lane_inset']
        obj['zOffset'] = 0.0
        obj['height'] = 0.01
        obj['catalog_type'] = 294
        obj['catalog_subtype'] = None
        obj['value'] = 0
        return obj

    def update_params_get_mesh(self, context, params_input, road_obj, geometry, wireframe):
        if not params_input.get('parking_lane_valid', False):
            return False, None, Matrix.Identity(4), {'road_mark_white': ()}
        vertices = []
        faces = []
        marking_width = 0.12
        end_marking_width = marking_width
        lane_inset = params_input['lane_inset']
        lane_side = params_input['lane_side']
        lane_index = params_input['lane_index']
        spot_length = params_input['spot_length']
        spot_width = params_input.get('spot_width', 2.5)
        num_spots = params_input['num_spots']
        spot_angle_degrees = float(params_input.get('spot_angle', 0))
        if lane_side == 'right':
            spot_angle_degrees *= -1.0
        spot_angle = radians(spot_angle_degrees)
        total_length = road_obj['geometry_total_length']

        def lane_edges(s):
            s = max(0.0, min(total_length, s))
            widths_start = road_obj['lanes_left_widths_start'] if lane_side == 'left' else road_obj['lanes_right_widths_start']
            widths_end = road_obj['lanes_left_widths_end'] if lane_side == 'left' else road_obj['lanes_right_widths_end']
            widths = helpers._interpolate_lane_widths(widths_start, widths_end, s, total_length)
            lane_offset = helpers.calculate_lane_offset(s, road_obj['lane_offset_coefficients'], total_length)
            width = widths[lane_index]
            if lane_side == 'left':
                inner = lane_offset + sum(widths[:lane_index])
                return inner + lane_inset, inner + width - lane_inset
            inner = lane_offset - sum(widths[:lane_index])
            return inner - lane_inset, inner - width + lane_inset

        def lane_width(s):
            s = max(0.0, min(total_length, s))
            widths_start = road_obj['lanes_left_widths_start'] if lane_side == 'left' else road_obj['lanes_right_widths_start']
            widths_end = road_obj['lanes_left_widths_end'] if lane_side == 'left' else road_obj['lanes_right_widths_end']
            widths = helpers._interpolate_lane_widths(widths_start, widths_end, s, total_length)
            return max(0.0, widths[lane_index] - 2.0 * lane_inset)

        def lane_center(s):
            edges = lane_edges(s)
            return (edges[0] + edges[1]) / 2.0

        def point_at(s, t):
            s = max(0.0, min(total_length, s))
            local = geometry.sample_cross_section(s, [t], False)[0][0]
            return geometry.matrix_world @ Vector(local)

        def add_strip(point_a, point_b, width, lateral, start_extension=0.0, end_extension=0.0):
            point_a = point_a.copy()
            point_b = point_b.copy()
            direction = point_b - point_a
            direction.z = 0.0
            if direction.length == 0.0:
                return
            direction.normalize()
            point_a -= direction * start_extension
            point_b += direction * end_extension
            direction = (point_b - point_a).to_2d()
            normal = Vector((-direction.y, direction.x)).normalized() * width / 2.0
            if lateral:
                normal = -normal
            base = len(vertices)
            vertices.extend([
                (point_a.x + normal.x, point_a.y + normal.y, point_a.z + 0.005),
                (point_a.x - normal.x, point_a.y - normal.y, point_a.z + 0.005),
                (point_b.x - normal.x, point_b.y - normal.y, point_b.z + 0.005),
                (point_b.x + normal.x, point_b.y + normal.y, point_b.z + 0.005),
            ])
            if lateral:
                faces.append((base, base + 3, base + 2, base + 1))
            else:
                faces.append((base, base + 1, base + 2, base + 3))

        cos_angle = cos(spot_angle)
        sin_angle = sin(spot_angle)
        cos_angle_abs = abs(cos_angle)
        sin_angle_abs = abs(sin_angle)
        half_station_extent = (
            spot_length * cos_angle_abs + spot_width * sin_angle_abs
            + marking_width * (cos_angle_abs + sin_angle_abs)) / 2.0
        minimum_center_s = half_station_extent
        maximum_center_s = total_length - half_station_extent
        if maximum_center_s < minimum_center_s:
            return False, None, Matrix.Identity(4), {'road_mark_white': ()}
        def stall_pitch():
            if sin_angle_abs <= 1e-8:
                return spot_length
            return spot_width / sin_angle_abs

        pitch = stall_pitch()
        maximum_first_spot_s = maximum_center_s - pitch * (num_spots - 1)
        if maximum_first_spot_s < minimum_center_s:
            return False, None, Matrix.Identity(4), {'road_mark_white': ()}
        first_spot_s = min(
            maximum_first_spot_s, max(minimum_center_s, params_input['point_s']))
        spot_centers = [first_spot_s]
        for _ in range(1, num_spots):
            previous_s = spot_centers[-1]
            if lane_width(previous_s) <= 0.0:
                break
            next_s = previous_s + pitch
            if next_s > maximum_center_s or lane_width(next_s) <= 0.0:
                break
            spot_centers.append(next_s)
        if len(spot_centers) != num_spots:
            return False, None, Matrix.Identity(4), {'road_mark_white': ()}

        for spot_index, spot_s in enumerate(spot_centers):
            edges = lane_edges(spot_s)
            center_t = (edges[0] + edges[1]) / 2.0
            half_width = spot_width / 2.0
            corner_offsets = (
                (-spot_length / 2.0, -half_width),
                (-spot_length / 2.0, half_width),
                (spot_length / 2.0, half_width),
                (spot_length / 2.0, -half_width),
            )
            corners = []
            for offset_s, offset_t in corner_offsets:
                rotated_s = offset_s * cos_angle - offset_t * sin_angle
                rotated_t = offset_s * sin_angle + offset_t * cos_angle
                corner_s = spot_s + rotated_s
                corner_t = lane_center(corner_s) + rotated_t
                corners.append(point_at(corner_s, corner_t))
            for index, point_a in enumerate(corners):
                if (spot_index > 0 and abs(spot_angle_degrees) <= 1e-8 and index == 0):
                    continue
                shared_edge = 1 if spot_angle_degrees > 0.0 else 3
                if (spot_index > 0 and abs(abs(spot_angle_degrees) - 90.0) <= 1e-8
                        and index == shared_edge):
                    continue
                extension = marking_width / 2.0 if index % 2 else -marking_width / 2.0
                add_strip(
                    point_a, corners[(index + 1) % len(corners)], marking_width, False,
                    extension, extension)

        mesh = bpy.data.meshes.new('temp')
        mesh.from_pydata(vertices, [], faces)
        return True, mesh, Matrix.Identity(4), {'road_mark_white': tuple(range(len(faces)))}