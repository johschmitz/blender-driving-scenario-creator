import math

import bpy
from mathutils import Matrix, Vector

from addon import helpers
from addon.params_cross_section import params_cross_section
from addon.road_object_parking_spots import get_max_num_spots, road_object_parking_spots
from addon.export import get_parking_spot_layout


class StraightGeometry:
    matrix_world = Matrix.Identity(4)

    def sample_cross_section(self, s, t_values, _with_lane_offset):
        return [[(s, t, 0.0) for t in t_values]]


def test_exported_parking_layout_matches_angle_dependent_stall_spacing():
    road = {
        'geometry_total_length': 100.0,
        'lanes_left_widths_start': [3.0],
        'lanes_left_widths_end': [3.0],
        'lanes_right_widths_start': [3.0],
        'lanes_right_widths_end': [3.0],
        'lane_offset_coefficients': {'a': 0.0, 'c': 0.0, 'd': 0.0},
    }
    for angle, expected_pitch in ((0, 5.0), (45, 2.5 / math.sin(math.radians(45))),
                                  (90, 2.5)):
        layout, _effective_angle = get_parking_spot_layout(
            road, 'left', 0, 0.1, 20.0, 5.0, 2.5, 3, angle)
        assert len(layout) == 3
        centers = [spot[0] for spot in layout]
        assert all(math.isclose(
            second - first, expected_pitch, abs_tol=1e-4)
            for first, second in zip(centers, centers[1:]))

        spot_s, spot_t, corners = layout[0]
        angle_radians = math.radians(angle)
        expected_first_corner = (
            spot_s - 2.5 * math.cos(angle_radians)
            + 1.25 * math.sin(angle_radians),
            spot_t - 2.5 * math.sin(angle_radians)
            - 1.25 * math.cos(angle_radians),
        )
        assert math.isclose(corners[0][0], expected_first_corner[0], abs_tol=1e-4)
        assert math.isclose(corners[0][1], expected_first_corner[1], abs_tol=1e-4)


def test_parking_cross_sections_fit_the_default_rotated_stall():
    expected_widths = {
        'urban_two_lanes_parking_parallel': 2.5 + 0.2,
        'urban_two_lanes_parking_45deg': (
            (5.0 + 2.5) / math.sqrt(2.0) + 0.2),
        'urban_two_lanes_parking_90deg': 5.0 + 0.2,
    }
    for preset_name, required_width in expected_widths.items():
        preset = params_cross_section[preset_name]
        assert preset['widths_start'][3] >= required_width
        assert preset['widths_start'][7] >= required_width


def test_parking_stall_shape_is_preserved_at_all_angles():
    road = {
        'geometry_total_length': 100.0,
        'lanes_left_widths_start': [3.0],
        'lanes_left_widths_end': [3.0],
        'lanes_right_widths_start': [3.0],
        'lanes_right_widths_end': [3.0],
        'lane_offset_coefficients': {'a': 0.0, 'c': 0.0, 'd': 0.0},
    }
    geometry = StraightGeometry()
    params = {
        'parking_lane_valid': True,
        'lane_inset': 0.1,
        'lane_side': 'left',
        'lane_index': 0,
        'spot_length': 5.0,
        'spot_width': 2.5,
        'num_spots': 3,
        'point_s': 20.0,
        'spot_angle': 0,
    }
    model = road_object_parking_spots(None, 'parking_spots')
    for lane_side in ('left', 'right'):
        params['lane_side'] = lane_side
        for angle in (-90, -60, -45, 0, 45, 60, 90):
            params['spot_angle'] = angle
            _valid, mesh, _matrix, _materials = model.update_params_get_mesh(
                None, params, road, geometry, wireframe=True)
            try:
                effective_angle = angle if lane_side == 'left' else -angle
                shared_dividers = abs(angle) in {0, 90}
                assert len(mesh.vertices) == (40 if shared_dividers else 48)
                expected_faces = 3 * 4 - (2 if shared_dividers else 0)
                assert len(mesh.polygons) == expected_faces
                if shared_dividers:
                    spot_starts = (0, 16, 28)
                    omitted_edge = (
                        0 if angle == 0 else (1 if effective_angle > 0 else 3))
                    edge_groups = (
                        (0, 1, 2, 3),
                        tuple(edge for edge in range(4) if edge != omitted_edge),
                        tuple(edge for edge in range(4) if edge != omitted_edge),
                    )
                else:
                    spot_starts = (0, 16, 32)
                    edge_groups = ((0, 1, 2, 3),) * 3
                center_edges = (
                    (1, 3) if angle == 0
                    else (0, 2) if abs(angle) == 90
                    else (0, 1, 2, 3))
                centers = []
                for spot_index, start in enumerate(spot_starts):
                    edge_centers = []
                    for edge in center_edges:
                        strip_index = edge_groups[spot_index].index(edge)
                        edge_start = start + strip_index * 4
                        strip_vertices = mesh.vertices[edge_start:edge_start + 4]
                        edge_centers.append(sum(
                            vertex.co.x for vertex in strip_vertices) / 4)
                    centers.append(sum(edge_centers) / len(edge_centers))
                angle_radians = math.radians(angle)
                cos_angle = abs(math.cos(angle_radians))
                sin_angle = abs(math.sin(angle_radians))
                if angle == 0:
                    expected_pitch = params['spot_length']
                elif abs(angle) == 90:
                    expected_pitch = params['spot_width']
                else:
                    expected_pitch = params['spot_width'] / sin_angle
                assert all(math.isclose(
                    second - first, expected_pitch, abs_tol=1e-4)
                    for first, second in zip(centers, centers[1:]))
                if not shared_dividers:
                    previous_edge = 3 if effective_angle > 0 else 1
                    next_edge = 1 if effective_angle > 0 else 3
                    previous_start = spot_starts[0] + previous_edge * 4
                    next_start = spot_starts[1] + next_edge * 4
                    previous_vertices = mesh.vertices[previous_start:previous_start + 4]
                    next_vertices = mesh.vertices[next_start:next_start + 4]
                    previous_a = (previous_vertices[0].co + previous_vertices[1].co) / 2.0
                    previous_b = (previous_vertices[2].co + previous_vertices[3].co) / 2.0
                    next_a = (next_vertices[0].co + next_vertices[1].co) / 2.0
                    next_b = (next_vertices[2].co + next_vertices[3].co) / 2.0
                    direction = (previous_b - previous_a).to_2d().normalized()

                    def cross_2d(first, second):
                        return first.x * second.y - first.y * second.x

                    assert abs(cross_2d((next_a - previous_a).to_2d(), direction)) < 1e-4
                    assert abs(cross_2d((next_b - previous_a).to_2d(), direction)) < 1e-4
                    previous_interval = (0.0, (previous_b - previous_a).to_2d().length)
                    next_interval = sorted((
                        (next_a - previous_a).to_2d().dot(direction),
                        (next_b - previous_a).to_2d().dot(direction)))
                    overlap = min(previous_interval[1], next_interval[1]) - max(
                        previous_interval[0], next_interval[0])
                    assert overlap > 0.0
                for spot_index, start in enumerate(spot_starts):
                    for strip_index, edge in enumerate(edge_groups[spot_index]):
                        edge_start = start + strip_index * 4
                        strip_vertices = mesh.vertices[edge_start:edge_start + 4]
                        point_a = (strip_vertices[0].co + strip_vertices[1].co) / 2.0
                        point_b = (strip_vertices[2].co + strip_vertices[3].co) / 2.0
                        expected_length = (
                                params['spot_width'] - 0.12 if edge in {0, 2}
                                else params['spot_length'] + 0.12)
                        assert math.isclose(
                            (point_b - point_a).length,
                            expected_length, abs_tol=1e-4)
            finally:
                bpy.data.meshes.remove(mesh)


def test_right_lane_mirrors_diagonal_stall_rotation():
    road = {
        'geometry_total_length': 100.0,
        'lanes_left_widths_start': [3.0],
        'lanes_left_widths_end': [3.0],
        'lanes_right_widths_start': [3.0],
        'lanes_right_widths_end': [3.0],
        'lane_offset_coefficients': {'a': 0.0, 'c': 0.0, 'd': 0.0},
    }
    geometry = StraightGeometry()
    params = {
        'parking_lane_valid': True,
        'lane_inset': 0.1,
        'lane_index': 0,
        'spot_length': 5.0,
        'spot_width': 2.5,
        'num_spots': 1,
        'point_s': 20.0,
        'spot_angle': 45,
    }
    model = road_object_parking_spots(None, 'parking_spots')
    long_edge_slopes = []
    for lane_side in ('left', 'right'):
        params['lane_side'] = lane_side
        _valid, mesh, _matrix, _materials = model.update_params_get_mesh(
            None, params, road, geometry, wireframe=True)
        try:
            strip_vertices = mesh.vertices[4:8]
            point_a = (strip_vertices[0].co + strip_vertices[1].co) / 2.0
            point_b = (strip_vertices[2].co + strip_vertices[3].co) / 2.0
            long_edge_slopes.append(point_b.y - point_a.y)
        finally:
            bpy.data.meshes.remove(mesh)
    assert long_edge_slopes[0] > 0.0
    assert long_edge_slopes[1] < 0.0


def test_parking_stall_is_clamped_at_road_ends_without_shape_distortion():
    road = {
        'geometry_total_length': 20.0,
        'lanes_left_widths_start': [3.0],
        'lanes_left_widths_end': [3.0],
        'lanes_right_widths_start': [3.0],
        'lanes_right_widths_end': [3.0],
        'lane_offset_coefficients': {'a': 0.0, 'c': 0.0, 'd': 0.0},
    }
    geometry = StraightGeometry()
    params = {
        'parking_lane_valid': True,
        'lane_inset': 0.1,
        'lane_side': 'left',
        'lane_index': 0,
        'spot_length': 5.0,
        'spot_width': 2.5,
        'num_spots': 1,
        'point_s': 0.0,
        'spot_angle': 45,
    }
    model = road_object_parking_spots(None, 'parking_spots')
    half_extent = (
        params['spot_length'] * math.cos(math.radians(45))
        + params['spot_width'] * math.sin(math.radians(45))
        + 0.12 * (math.cos(math.radians(45)) + math.sin(math.radians(45)))) / 2.0
    for point_s in (0.0, 20.0):
        params['point_s'] = point_s
        _valid, mesh, _matrix, _materials = model.update_params_get_mesh(
            None, params, road, geometry, wireframe=True)
        try:
            xs = [vertex.co.x for vertex in mesh.vertices]
            if point_s == 0.0:
                assert math.isclose(min(xs), 0.0, abs_tol=1e-4)
                assert math.isclose(max(xs), 2.0 * half_extent, abs_tol=1e-4)
            else:
                assert math.isclose(min(xs), 20.0 - 2.0 * half_extent, abs_tol=1e-4)
                assert math.isclose(max(xs), 20.0, abs_tol=1e-4)
            edge_lengths = []
            for edge in range(4):
                strip_vertices = mesh.vertices[edge * 4:edge * 4 + 4]
                point_a = (strip_vertices[0].co + strip_vertices[1].co) / 2.0
                point_b = (strip_vertices[2].co + strip_vertices[3].co) / 2.0
                edge_lengths.append((point_b - point_a).length)
            assert math.isclose(edge_lengths[0], 2.5 - 0.12, abs_tol=1e-4)
            assert math.isclose(edge_lengths[1], 5.0 + 0.12, abs_tol=1e-4)
        finally:
            bpy.data.meshes.remove(mesh)


def test_parking_spot_count_is_preserved_when_requested_group_does_not_fit():
    road = {
        'geometry_total_length': 20.0,
        'lanes_left_widths_start': [3.0],
        'lanes_left_widths_end': [3.0],
        'lanes_right_widths_start': [3.0],
        'lanes_right_widths_end': [3.0],
        'lane_offset_coefficients': {'a': 0.0, 'c': 0.0, 'd': 0.0},
    }
    geometry = StraightGeometry()
    params = {
        'parking_lane_valid': True,
        'lane_inset': 0.1,
        'lane_side': 'left',
        'lane_index': 0,
        'spot_length': 5.0,
        'spot_width': 2.5,
        'num_spots': 100,
        'point_s': 0.0,
        'spot_angle': 0,
    }
    model = road_object_parking_spots(None, 'parking_spots')
    valid, mesh, _matrix, _materials = model.update_params_get_mesh(
        None, params, road, geometry, wireframe=True)
    assert not valid
    assert mesh is None
    assert params['num_spots'] == 100


def test_parking_spot_count_limit_uses_road_length():
    assert get_max_num_spots(20.0, 5.0, 2.5, 0.0) == 3
    assert get_max_num_spots(8.0, 5.0, 2.5, 0.0) == 1


def test_multiple_parking_spots_are_clamped_at_both_road_ends():
    road = {
        'geometry_total_length': 20.0,
        'lanes_left_widths_start': [3.0],
        'lanes_left_widths_end': [3.0],
        'lanes_right_widths_start': [3.0],
        'lanes_right_widths_end': [3.0],
        'lane_offset_coefficients': {'a': 0.0, 'c': 0.0, 'd': 0.0},
    }
    geometry = StraightGeometry()
    params = {
        'parking_lane_valid': True,
        'lane_inset': 0.1,
        'lane_side': 'left',
        'lane_index': 0,
        'spot_length': 5.0,
        'spot_width': 2.5,
        'num_spots': 3,
        'point_s': 20.0,
        'spot_angle': 0,
    }
    model = road_object_parking_spots(None, 'parking_spots')
    for point_s in (0.0, 20.0):
        params['point_s'] = point_s
        _valid, mesh, _matrix, _materials = model.update_params_get_mesh(
            None, params, road, geometry, wireframe=True)
        try:
            xs = [vertex.co.x for vertex in mesh.vertices]
            assert params['num_spots'] == 3
            assert len(mesh.polygons) == 10
            assert min(xs) >= 0.0
            assert max(xs) <= 20.0
        finally:
            bpy.data.meshes.remove(mesh)


def test_placed_parking_spots_display_in_front(monkeypatch):
    context = bpy.context
    collection = context.scene.collection
    road = {
        'geometry_total_length': 100.0,
        'lanes_left_widths_start': [3.0],
        'lanes_left_widths_end': [3.0],
        'lane_offset_coefficients': {'a': 0.0, 'c': 0.0, 'd': 0.0},
    }
    params = {
        'parking_lane_valid': True, 'lane_inset': 0.1, 'lane_side': 'left',
        'lane_index': 0, 'spot_length': 5.0, 'num_spots': 1,
        'point_s': 50.0, 'point_t': 1.5,
    }
    monkeypatch.setattr(helpers, 'get_new_id_opendrive', lambda _: 124)
    monkeypatch.setattr(helpers, 'link_object_opendrive',
                        lambda _, obj: collection.objects.link(obj))
    view = next(area for area in context.screen.areas if area.type == 'VIEW_3D')
    model = road_object_parking_spots(context, 'parking_spots')
    with context.temp_override(area=view):
        decal = model.create_object_3d(context, params, 123, road, StraightGeometry())
    try:
        assert decal.show_in_front
    finally:
        mesh = decal.data
        bpy.data.objects.remove(decal, do_unlink=True)
        bpy.data.meshes.remove(mesh)
