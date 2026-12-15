import bpy
import pytest

import addon
from addon import road_properties


@pytest.fixture
def road(monkeypatch, tmp_path):
    monkeypatch.setattr(road_properties, 'get_user_cross_sections_path',
                        lambda: tmp_path / 'presets.json')
    addon.register()
    try:
        properties = bpy.context.scene.dsc_properties.road_properties
        properties.init()
        yield properties
    finally:
        addon.unregister()


def lane_settings(lane):
    return (lane.side, lane.type, lane.width_start, lane.width_end,
            lane.road_mark_type, lane.road_mark_color, lane.road_mark_weight,
            lane.road_mark_width, lane.guard_rail, lane.guard_rail_lateral_offset)


@pytest.mark.parametrize('side', ('left', 'right'))
def test_resize_preserves_lane_settings(road, side):
    for lane in road.lanes:
        if lane.side != 'center':
            lane.type = 'biking'
            lane.width_start = 2.75 + lane.idx
            lane.width_end = 3.25 + lane.idx
            lane.guard_rail = True
            lane.guard_rail_lateral_offset = 1.25
        lane.road_mark_type = 'solid_solid'
        lane.road_mark_color = 'yellow'
        lane.road_mark_weight = 'bold'
        lane.road_mark_width = 0.375
    original = [lane_settings(lane) for lane in road.lanes]
    count = 'num_lanes_' + side

    setattr(road, count, 3)
    retained = list(road.lanes)[1:] if side == 'left' else list(road.lanes)[:-1]
    assert [lane_settings(lane) for lane in retained] == original
    assert [lane.idx for lane in road.lanes] == list(range(6))

    setattr(road, count, 1)
    retained = original[1:] if side == 'left' else original[:-1]
    assert [lane_settings(lane) for lane in road.lanes] == retained
    assert [lane.idx for lane in road.lanes] == list(range(4))


def test_resize_preserves_split_position(road):
    road.road_split_type = 'end'
    road.lanes[3].split_right = True

    road.num_lanes_left = 3
    assert road.road_split_type == 'end'
    assert road.road_split_lane_idx == 4
    assert [lane.split_right for lane in road.lanes] == [False] * 4 + [True] * 2

    road.num_lanes_left = 0
    assert road.road_split_lane_idx == 1
    assert [lane.split_right for lane in road.lanes] == [False, True, True]

    road.num_lanes_right = 0
    assert [lane.side for lane in road.lanes] == ['center']
    assert road.road_split_type == 'none'


def test_resize_uses_the_owning_scene(road):
    road.road_split_type = 'start'
    road.lanes[3].split_right = True
    active_scene = bpy.context.scene
    other_scene = bpy.data.scenes.new('Other road scene')
    try:
        other_road = other_scene.dsc_properties.road_properties
        with bpy.context.temp_override(scene=other_scene):
            other_road.init()
            other_road.lanes[1].type = 'biking'
            other_road.lanes[1].width_start = 2.75
        original = [lane_settings(lane) for lane in other_road.lanes]

        other_road.num_lanes_left += 1

        assert [lane_settings(lane) for lane in list(other_road.lanes)[1:]] == original
        assert road.road_split_lane_idx == 3
        assert [lane.split_right for lane in road.lanes] == [False] * 3 + [True] * 2
        assert bpy.context.scene == active_scene
    finally:
        bpy.data.scenes.remove(other_scene)
