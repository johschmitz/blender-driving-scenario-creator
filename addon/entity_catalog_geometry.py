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
Geometry for catalog entities, in the OpenSCENARIO reference frame of the
entry: origin at the reference point (rear axle for vehicles), +X forward,
+Y left, +Z up. Pure Python without bpy.
'''

import math

Vector3 = tuple[float, float, float]
MeshData = tuple[list[Vector3], list[tuple[int, int]], list[tuple[int, ...]]]
WheelConfig = tuple[str, Vector3, list[Vector3], list[tuple[int, int]],
                    list[tuple[int, ...]]]

WHEEL_SEGMENTS = 16
# Catalogs give no tire width, so derive one from the diameter.
WHEEL_WIDTH_RATIO = 0.35
# Model extents below this are treated as flat and never scaled.
MIN_MODEL_EXTENT = 1e-6
MODEL_TO_BOUNDING_BOX = 'ModelToBB'

_BOX_FACES = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
              (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
_BOX_EDGES = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6),
              (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)]


def box_mesh(bounding_box) -> MeshData:
    '''
        Closed box with outward faces spanning the catalog BoundingBox.
    '''
    cx, cy, cz = bounding_box.center
    hx = bounding_box.length / 2.0
    hy = bounding_box.width / 2.0
    hz = bounding_box.height / 2.0
    x0, x1, y0, y1, z0, z1 = cx - hx, cx + hx, cy - hy, cy + hy, cz - hz, cz + hz
    vertices = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
                (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    return vertices, list(_BOX_EDGES), list(_BOX_FACES)


def wheel_configs(entry) -> list[WheelConfig]:
    '''
        One wheel per axle side, in the format entity.create_object_3d
        expects: (name, position, vertices, edges, faces).
    '''
    if entry.front_axle is None or entry.rear_axle is None:
        return []
    axles = [('front', entry.front_axle), ('rear', entry.rear_axle)]
    axles += [(f'additional_{index}', axle)
              for index, axle in enumerate(entry.additional_axles, start=1)]
    configs = []
    for axle_name, axle in axles:
        vertices, edges, faces = _wheel_mesh(axle.wheel_diameter)
        for side, sign in (('left', 1.0), ('right', -1.0)):
            position = (axle.position_x, sign * axle.track_width / 2.0, axle.position_z)
            configs.append((f'wheel_{axle_name}_{side}', position,
                            list(vertices), list(edges), list(faces)))
    return configs


def model_alignment(model_low: Vector3, model_high: Vector3, bounding_box,
                    scale_mode: str | None) -> tuple[Vector3, Vector3]:
    '''
        Scale and translation that put a model's bounding box center on the
        catalog BoundingBox center. Only scaleMode ModelToBB scales the
        model, per axis, to the catalog dimensions.
    '''
    target = (bounding_box.length, bounding_box.width, bounding_box.height)
    scale = []
    for axis in range(3):
        extent = model_high[axis] - model_low[axis]
        if (scale_mode == MODEL_TO_BOUNDING_BOX and extent > MIN_MODEL_EXTENT
                and target[axis] > MIN_MODEL_EXTENT):
            scale.append(target[axis] / extent)
        else:
            scale.append(1.0)
    translation = tuple(
        bounding_box.center[axis]
        - scale[axis] * (model_low[axis] + model_high[axis]) / 2.0
        for axis in range(3))
    return tuple(scale), translation


def _wheel_mesh(diameter: float) -> MeshData:
    '''
        Cylinder around the Y axis, centered on the wheel position.
    '''
    radius = diameter / 2.0
    half_width = diameter * WHEEL_WIDTH_RATIO / 2.0
    count = WHEEL_SEGMENTS
    vertices = []
    for y in (-half_width, half_width):
        for index in range(count):
            angle = 2.0 * math.pi * index / count
            vertices.append((radius * math.cos(angle), y, radius * math.sin(angle)))
    faces = [(index, (index + 1) % count, count + (index + 1) % count, count + index)
             for index in range(count)]
    faces.append(tuple(range(count)))
    faces.append(tuple(reversed(range(count, 2 * count))))
    return vertices, [], faces
