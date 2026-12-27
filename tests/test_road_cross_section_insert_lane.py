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

import pytest

bpy = pytest.importorskip('bpy')


def get_props(scene, preset='two_lanes_default'):
    props = scene.dsc_properties.road_properties
    props.cross_section_preset = preset
    props.update_cross_section()
    return props


def lane_summary(props):
    return [(lane.side, lane.type, lane.road_mark_type) for lane in props.lanes]


def test_insert_lane_between_left_lanes_keeps_existing_lanes(catalog_scene):
    props = get_props(catalog_scene)
    props.lanes[1].width_start = 2.75
    props.lanes[1].width_end = 2.5

    props.insert_lane(1)

    assert lane_summary(props) == [
        ('left', 'border', 'none'),
        ('left', 'driving', 'broken'),
        ('left', 'driving', 'solid'),
        ('center', 'center', 'broken'),
        ('right', 'driving', 'solid'),
        ('right', 'border', 'none'),
    ]
    assert props.lanes[1].width_start == pytest.approx(props.width_driving)
    assert props.lanes[1].width_end == pytest.approx(props.width_driving)
    assert props.lanes[2].width_start == pytest.approx(2.75)
    assert props.lanes[2].width_end == pytest.approx(2.5)
    assert props.num_lanes_left == 3
    assert props.num_lanes_right == 2
    assert [lane.idx for lane in props.lanes] == list(range(len(props.lanes)))
    assert props.lane_idx_current == len(props.lanes)


def test_insert_lane_between_right_lanes(catalog_scene):
    props = get_props(catalog_scene)

    props.insert_lane(3)

    assert lane_summary(props) == [
        ('left', 'border', 'none'),
        ('left', 'driving', 'solid'),
        ('center', 'center', 'broken'),
        ('right', 'driving', 'broken'),
        ('right', 'driving', 'solid'),
        ('right', 'border', 'none'),
    ]
    assert props.num_lanes_left == 2
    assert props.num_lanes_right == 3


def test_insert_lane_at_outermost_left(catalog_scene):
    props = get_props(catalog_scene)

    props.insert_lane(0)

    assert props.lanes[0].side == 'left'
    assert props.lanes[0].type == 'driving'
    assert props.lanes[0].road_mark_type == 'solid'
    assert props.lanes[1].side == 'left'
    assert props.lanes[1].type == 'border'
    assert props.num_lanes_left == 3
    assert props.num_lanes_right == 2


def test_insert_lane_at_outermost_right(catalog_scene):
    props = get_props(catalog_scene)

    props.insert_lane(len(props.lanes))

    assert props.lanes[-1].side == 'right'
    assert props.lanes[-1].type == 'driving'
    assert props.lanes[-1].road_mark_type == 'solid'
    assert props.lanes[-2].side == 'right'
    assert props.lanes[-2].type == 'border'
    assert props.num_lanes_left == 2
    assert props.num_lanes_right == 3


def test_insert_lane_shifts_split_index_and_preserves_split_sides(catalog_scene):
    props = get_props(catalog_scene)
    props.lock_lanes = True
    for idx, lane in enumerate(props.lanes):
        lane.split_right = idx >= 3
    props.road_split_lane_idx = 3
    props.lock_lanes = False

    props.insert_lane(1)

    assert props.road_split_lane_idx == 4
    assert [lane.split_right for lane in props.lanes] == [
        False, False, False, False, True, True]


def test_remove_lane_keeps_other_lanes(catalog_scene):
    props = get_props(catalog_scene)
    props.lanes[1].width_start = 2.75
    props.lanes[3].type = 'biking'

    props.remove_lane(0)

    assert lane_summary(props) == [
        ('left', 'driving', 'solid'),
        ('center', 'center', 'broken'),
        ('right', 'biking', 'solid'),
        ('right', 'border', 'none'),
    ]
    assert props.lanes[0].width_start == pytest.approx(2.75)
    assert props.num_lanes_left == 1
    assert props.num_lanes_right == 2
    assert [lane.idx for lane in props.lanes] == list(range(len(props.lanes)))
    assert props.lane_idx_current == len(props.lanes)


def test_remove_right_lane(catalog_scene):
    props = get_props(catalog_scene)

    props.remove_lane(3)

    assert lane_summary(props) == [
        ('left', 'border', 'none'),
        ('left', 'driving', 'solid'),
        ('center', 'center', 'broken'),
        ('right', 'border', 'none'),
    ]
    assert props.num_lanes_left == 2
    assert props.num_lanes_right == 1


def test_remove_lane_does_not_remove_center_lane(catalog_scene):
    props = get_props(catalog_scene)

    props.remove_lane(2)

    assert len(props.lanes) == 5
    assert props.lanes[2].side == 'center'


def test_remove_lane_shifts_split_index(catalog_scene):
    props = get_props(catalog_scene)
    props.lock_lanes = True
    for idx, lane in enumerate(props.lanes):
        lane.split_right = idx >= 3
    props.road_split_lane_idx = 3
    props.lock_lanes = False

    props.remove_lane(0)

    assert props.road_split_lane_idx == 2
    assert [lane.split_right for lane in props.lanes] == [
        False, False, True, True]


def test_remove_last_non_center_lane_leaves_center(catalog_scene):
    props = get_props(catalog_scene, 'shoulder_left')
    props.remove_lane(0)
    assert lane_summary(props) == [('center', 'center', 'none')]
    assert props.num_lanes_left == 0
    assert props.num_lanes_right == 0


def test_insert_lane_on_one_way_road_uses_center_boundary(catalog_scene):
    props = get_props(catalog_scene, 'shoulder_left')
    props.insert_lane(1)
    assert props.lanes[1].side == 'left'
    assert props.num_lanes_left == 2

    props = get_props(catalog_scene, 'shoulder_right')
    props.insert_lane(0)
    assert props.lanes[0].side == 'left'
    assert props.lanes[1].side == 'center'
    assert props.num_lanes_right == 1
