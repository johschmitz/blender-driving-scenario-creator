from mathutils import Vector

from addon.export import add_entity_initial_actions


class InitRecorder:
    def __init__(self):
        self.actions = []

    def add_init_action(self, entity_name, action):
        self.actions.append((entity_name, action))


def test_initial_actions_set_entity_pose_and_movement():
    init = InitRecorder()

    add_entity_initial_actions(
        init, 'Car', {'speed_initial': 36.0}, Vector((1.0, 2.0, 0.0)), 0.5)

    assert len(init.actions) == 4
    assert [type(action).__name__ for _, action in init.actions] == [
        'TeleportAction', 'TeleportAction', 'AbsoluteSpeedAction',
        'RelativeLaneChangeAction',
    ]

def test_zero_initial_speed_skips_relative_lane_change_action():
    init = InitRecorder()

    add_entity_initial_actions(
        init, 'ParkedCar', {'speed_initial': 0.0},
        Vector((1.0, 2.0, 0.0)), 0.5)

    assert [type(action).__name__ for _, action in init.actions] == [
        'TeleportAction', 'TeleportAction', 'AbsoluteSpeedAction',
    ]
