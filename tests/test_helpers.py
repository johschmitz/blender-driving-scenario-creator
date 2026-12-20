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

from mathutils import Matrix, Vector

from addon import helpers
from addon import modal_road_object_base


params_input = {
    'points': [],
    'heading_start': 0.0,
    'heading_end': 0.0,
    'curvature_start': 0.0,
    'curvature_end': 0.0,
    'slope_start': 0.0,
    'slope_end': 0.0,
    'connected_start': False,
    'connected_end': False,
    'normal_start': Vector((0.0, 0.0, 1.0)),
    'design_speed': 130.0,
}


def get_heading_start(point_start, point_end):
    """Calculate heading for the line between two input points."""
    vector_start_end = (point_end - point_start).to_2d()
    if vector_start_end.length == 0:
        return 0
    return vector_start_end.angle_signed(Vector((1.0, 0.0)))


def test_raycast_excluding_entity_hides_hierarchy_and_restores_visibility(monkeypatch):
    class RaycastObject(dict):
        def __init__(self, name, initially_hidden=False):
            super().__init__(dsc_category='OpenSCENARIO')
            self.name = name
            self._hidden = initially_hidden
            self.children_recursive = []

        def hide_get(self):
            return self._hidden

        def hide_set(self, hidden):
            self._hidden = hidden

    moving_entity = RaycastObject('moving_entity')
    visible_child = RaycastObject('visible_child')
    hidden_child = RaycastObject('hidden_child', initially_hidden=True)
    moving_entity.children_recursive = [visible_child, hidden_child]
    road = RaycastObject('road')
    road['dsc_category'] = 'OpenDRIVE'
    context = type('Context', (), {
        'view_layer': type('ViewLayer', (), {'depsgraph': object()})(),
    })()

    def raycast(**_kwargs):
        assert moving_entity.hide_get()
        assert visible_child.hide_get()
        assert hidden_child.hide_get()
        return True, Vector((1.0, 2.0, 0.0)), Vector((0.0, 0.0, 1.0)), 0, road, None

    context.scene = type('Scene', (), {'ray_cast': staticmethod(raycast)})()
    monkeypatch.setattr(
        helpers, 'get_mouse_vectors',
        lambda _context, _event: (Vector((0.0, 0.0, -1.0)),
                                  Vector((0.0, 0.0, 10.0))))

    hit, _point, _normal, obj = helpers.raycast_mouse_to_dsc_object_excluding(
        context, object(), (moving_entity,))

    assert hit
    assert obj is road
    assert not moving_entity.hide_get()
    assert not visible_child.hide_get()
    assert hidden_child.hide_get()


def test_pedestrian_lane_snap_uses_only_walking_lanes(monkeypatch):
    class RoadGeometry:
        sections = [{'heading_start': 0.0}]
        matrix_world = Matrix.Identity(4)

        def get_closest_ref_line_x_y_heading_s_t(self, _point):
            return None, 0.0, 5.0, 0.0

        def sample_cross_section(self, _station, _offsets, _with_lane_offset):
            return [(0.0, 0.0, 0.0)], 0.0, 0.0

    road = {
        'dsc_category': 'OpenDRIVE',
        'dsc_type': 'road_line',
        'geometry': [],
        'geometry_total_length': 10.0,
        'lane_offset_coefficients': {'a': 0.0, 'b': 0.0, 'c': 0.0, 'd': 0.0},
        'lanes_left_widths_start': [2.0, 4.0],
        'lanes_left_widths_end': [2.0, 4.0],
        'lanes_left_types': ['walking', 'driving'],
        'lanes_right_widths_start': [],
        'lanes_right_widths_end': [],
        'lanes_right_types': [],
    }
    monkeypatch.setattr(
        modal_road_object_base, 'load_geometry',
        lambda *_args: RoadGeometry())

    pedestrian_snap, _ = helpers.get_lane_center_from_road_surface_hit(
        road, Vector((0.0, 4.0, 0.0)), lane_type_group='walking')
    vehicle_snap, _ = helpers.get_lane_center_from_road_surface_hit(
        road, Vector((0.0, 4.0, 0.0)))

    assert (pedestrian_snap - Vector((0.0, 1.0, 0.0))).length < 1e-6
    assert (vehicle_snap - Vector((0.0, 4.0, 0.0))).length < 1e-6


def test_pedestrian_lane_snap_returns_none_without_walking_lanes(monkeypatch):
    class RoadGeometry:
        sections = [{'heading_start': 0.0}]
        matrix_world = Matrix.Identity(4)

        def get_closest_ref_line_x_y_heading_s_t(self, _point):
            return None, 0.0, 5.0, 0.0

        def sample_cross_section(self, _station, _offsets, _with_lane_offset):
            return [(0.0, 0.0, 0.0)], 0.0, 0.0

    road = {
        'dsc_category': 'OpenDRIVE',
        'dsc_type': 'road_line',
        'geometry': [],
        'geometry_total_length': 10.0,
        'lane_offset_coefficients': {'a': 0.0, 'b': 0.0, 'c': 0.0, 'd': 0.0},
        'lanes_left_widths_start': [4.0],
        'lanes_left_widths_end': [4.0],
        'lanes_left_types': ['driving'],
        'lanes_right_widths_start': [],
        'lanes_right_widths_end': [],
        'lanes_right_types': [],
    }
    monkeypatch.setattr(
        modal_road_object_base, 'load_geometry',
        lambda *_args: RoadGeometry())

    snap = helpers.get_lane_center_from_road_surface_hit(
        road, Vector((0.0, 2.0, 0.0)), lane_type_group='walking')

    assert snap == (None, None)
