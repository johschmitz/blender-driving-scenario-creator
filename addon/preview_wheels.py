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

'''
Steer and roll entity wheels with the wheel state esmini reports.

A wheel joint is an object rotated about its own origin, in the axes of its
parent: steering about +Z (positive turns left), rolling about +Y (positive
rolls forward). Two kinds of wheels exist:

- Wheel objects (built-in vehicles, catalog axle placeholders): one object
  named wheel_* below the entity root that both steers and rolls.
- OpenMATERIAL 3D wheel rigs of catalog models: a steering empty carrying
  the parts that only follow the steering (e.g. brake calipers) and a
  rolling empty below it carrying the parts that also roll (rim, tire).
'''

from dataclasses import dataclass

from mathutils import Matrix, Vector

# esmini integrates the roll angle over this fixed radius
# (WHEEL_RADIUS in ScenarioEngine.cpp).
ESMINI_WHEEL_RADIUS = 0.35
WHEEL_PREFIX = 'wheel_'
# dsc_component values of OpenMATERIAL wheel rig empties.
WHEEL_STEERING = 'wheel_steering'
WHEEL_ROLLING = 'wheel_rolling'
# Custom property on a rig empty: index of its axle, 0 is the front axle.
WHEEL_AXLE_KEY = 'dsc_wheel_axle'
# Custom property on entity roots: maxSteering of the front axle.
MAX_STEERING_KEY = 'dsc_front_axle_max_steering'
# Built-in subtypes whose front axle can't steer.
NON_STEERING_SUBTYPES = frozenset({'semiTrailer'})
# Wheels within this X distance of the frontmost wheel are on the front axle.
AXLE_TOLERANCE = 1e-3
MIN_WHEEL_RADIUS = 1e-3


@dataclass(frozen=True)
class WheelJoint:
    obj: object
    rest_matrix: Matrix
    steers: bool
    # Factor from esmini's roll angle to this wheel's roll angle, 0 if the
    # joint does not roll.
    roll_factor: float


def joint_matrix(rest_matrix: Matrix, steering: float, rolling: float) -> Matrix:
    '''
        rest_matrix rotated about its own origin, in the parent axes:
        first rolling about Y, then steering about Z.
    '''
    location = rest_matrix.to_translation()
    rotation = Matrix.Rotation(steering, 4, 'Z') @ Matrix.Rotation(rolling, 4, 'Y')
    return (Matrix.Translation(location) @ rotation
            @ Matrix.Translation(-location) @ rest_matrix)


def roll_factor(radius: float) -> float:
    return ESMINI_WHEEL_RADIUS / max(radius, MIN_WHEEL_RADIUS)


def front_axle_steers(root) -> bool:
    max_steering = root.get(MAX_STEERING_KEY)
    if max_steering is not None:
        return max_steering > 0.0
    return root.get('entity_subtype') not in NON_STEERING_SUBTYPES


def collect_wheel_joints(root) -> list[WheelJoint]:
    '''
        Joints of all wheels below an entity root, in their rest pose.
    '''
    if root.get('entity_type') != 'vehicle':
        return []
    steers = front_axle_steers(root)
    to_root = root.matrix_world.inverted()
    joints = _wheel_object_joints(root, steers, to_root)
    joints += _rig_joints(root, steers, to_root)
    return joints


def apply_wheel_state(joints, wheel_angle: float, wheel_rotation: float) -> None:
    for joint in joints:
        steering = wheel_angle if joint.steers else 0.0
        rolling = wheel_rotation * joint.roll_factor
        joint.obj.matrix_basis = joint_matrix(joint.rest_matrix, steering, rolling)


def restore_wheels(joints) -> None:
    for joint in joints:
        joint.obj.matrix_basis = joint.rest_matrix.copy()


def _wheel_object_joints(root, steers, to_root) -> list[WheelJoint]:
    wheels = [child for child in root.children
              if child.name.startswith(WHEEL_PREFIX) and child.type == 'MESH']
    if not wheels:
        return []
    front_x = max(wheel.matrix_basis.translation.x for wheel in wheels)
    return [WheelJoint(
        obj=wheel,
        rest_matrix=wheel.matrix_basis.copy(),
        steers=steers and front_x - wheel.matrix_basis.translation.x < AXLE_TOLERANCE,
        roll_factor=roll_factor(_radius([wheel], to_root)))
        for wheel in wheels]


def _rig_joints(root, steers, to_root) -> list[WheelJoint]:
    joints = []
    for obj in root.children_recursive:
        component = obj.get('dsc_component')
        if component == WHEEL_STEERING:
            if steers and obj.get(WHEEL_AXLE_KEY) == 0:
                joints.append(WheelJoint(obj, obj.matrix_basis.copy(), True, 0.0))
        elif component == WHEEL_ROLLING:
            parts = [part for part in obj.children_recursive if part.type == 'MESH']
            if parts:
                joints.append(WheelJoint(obj, obj.matrix_basis.copy(), False,
                                         roll_factor(_radius(parts, to_root))))
    return joints


def _radius(objects, to_root) -> float:
    '''
        Half the height of the objects in the entity frame.
    '''
    heights = [(to_root @ obj.matrix_world @ Vector(corner)).z
               for obj in objects for corner in obj.bound_box]
    return (max(heights) - min(heights)) / 2.0
