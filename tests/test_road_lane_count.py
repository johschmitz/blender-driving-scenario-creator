import pytest

bpy = pytest.importorskip('bpy')


@pytest.fixture
def road(catalog_scene):
    road = catalog_scene.dsc_properties.road_properties
    road.init()
    return road


def lane_settings(lane):
    return (lane.side, lane.type, lane.width_start, lane.width_end,
            lane.road_mark_type, lane.road_mark_color, lane.road_mark_weight,
            lane.road_mark_width, lane.guard_rail, lane.guard_rail_lateral_offset)


@pytest.mark.parametrize('side', ('left', 'right'))
@pytest.mark.parametrize('preset', ('two_lanes_default', 'urban_two_lanes_walkway', 'eka1_rq31'))
def test_resize_adds_and_removes_driving_lane_on_the_inside(road, preset, side):
    road.cross_section_preset = preset
    for lane in road.lanes:
        if lane.side != 'center':
            lane.width_start = 1.75 + lane.idx
            lane.width_end = 2.25 + lane.idx
            lane.guard_rail = True
            lane.guard_rail_lateral_offset = 1.25
        lane.road_mark_color = 'yellow'
        lane.road_mark_weight = 'bold'
        lane.road_mark_width = 0.375
    original = [lane_settings(lane) for lane in road.lanes]
    count = 'num_lanes_' + side

    setattr(road, count, getattr(road, count) + 1)
    settings = [lane_settings(lane) for lane in road.lanes]
    new_idx = next(idx for idx, lane in enumerate(settings) if lane not in original)
    assert settings[:new_idx] + settings[new_idx + 1:] == original
    assert [lane.idx for lane in road.lanes] == list(range(len(road.lanes)))
    new_lane = road.lanes[new_idx]
    assert (new_lane.side, new_lane.type, new_lane.road_mark_type) == (side, 'driving', 'broken')
    outside, inside = (-1, 1) if side == 'left' else (1, -1)
    assert road.lanes[new_idx + outside].type == 'driving'
    neighbor = road.lanes[new_idx + inside]
    assert neighbor.side == 'center' or neighbor.type != 'driving'

    setattr(road, count, getattr(road, count) - 1)
    assert [lane_settings(lane) for lane in road.lanes] == original
    assert [lane.idx for lane in road.lanes] == list(range(len(road.lanes)))


def test_resize_removes_the_last_driving_lane_last(road):
    road.cross_section_preset = 'eka1_rq31'
    types = []
    while road.num_lanes_right:
        types.append([lane.type for lane in road.lanes if lane.side == 'right'])
        road.num_lanes_right -= 1
    assert types == [
        ['shoulder', 'border', 'driving', 'driving', 'stop', 'shoulder'],
        ['shoulder', 'border', 'driving', 'stop', 'shoulder'],
        ['shoulder', 'border', 'driving', 'stop'],
        ['shoulder', 'border', 'driving'],
        ['shoulder', 'driving'],
        ['driving'],
    ]
    road.num_lanes_right = 1
    assert [(lane.side, lane.type, lane.road_mark_type) for lane in road.lanes][-1] == ('right', 'driving', 'solid')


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

        # The left side has no driving lane, so the new lane is next to the center line
        settings = [lane_settings(lane) for lane in other_road.lanes]
        assert settings[:2] + settings[3:] == original
        assert road.road_split_lane_idx == 3
        assert [lane.split_right for lane in road.lanes] == [False] * 3 + [True] * 2
        assert bpy.context.scene == active_scene
    finally:
        bpy.data.scenes.remove(other_scene)
