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

import importlib.util
import math
import pathlib
import sys

import pytest

ADDON = pathlib.Path(__file__).parents[1] / 'addon'


def load(name):
    spec = importlib.util.spec_from_file_location(name, ADDON / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


xosc_catalog = load('xosc_catalog')
geometry = load('entity_catalog_geometry')

FIXTURES = pathlib.Path(__file__).parent / 'fixtures' / 'catalogs'


def entry(name, catalog='vehicles/VehicleCatalog.xosc'):
    loaded = xosc_catalog.load_catalog(FIXTURES / catalog)
    return next(e for e in loaded.entries if e.name == name)


def bounds(vertices):
    return (tuple(min(v[i] for v in vertices) for i in range(3)),
            tuple(max(v[i] for v in vertices) for i in range(3)))


# --- box ---------------------------------------------------------------------

def test_box_spans_the_catalog_bounding_box():
    box = entry('test_sedan').bounding_box

    vertices, edges, faces = geometry.box_mesh(box)

    low, high = bounds(vertices)
    assert low == pytest.approx((1.4 - 2.3, -0.95, 0.0))
    assert high == pytest.approx((1.4 + 2.3, 0.95, 1.5))
    assert len(vertices) == 8
    assert len(faces) == 6 and all(len(face) == 4 for face in faces)
    assert len(edges) == 12


def test_box_faces_point_outward():
    vertices, _, faces = geometry.box_mesh(entry('test_sedan').bounding_box)
    center = [sum(v[i] for v in vertices) / 8 for i in range(3)]

    for face in faces:
        a, b, c = (vertices[i] for i in face[:3])
        u = [b[i] - a[i] for i in range(3)]
        w = [c[i] - a[i] for i in range(3)]
        normal = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2],
                  u[0] * w[1] - u[1] * w[0])
        face_center = [sum(vertices[i][k] for i in face) / 4 for k in range(3)]
        outward = [face_center[k] - center[k] for k in range(3)]
        assert sum(normal[k] * outward[k] for k in range(3)) > 0


# --- wheels ------------------------------------------------------------------

def test_wheels_follow_axles():
    configs = geometry.wheel_configs(entry('test_sedan'))

    positions = {name: position for name, position, *_ in configs}
    assert positions == {
        'wheel_front_left': pytest.approx((2.8, 0.8, 0.325)),
        'wheel_front_right': pytest.approx((2.8, -0.8, 0.325)),
        'wheel_rear_left': pytest.approx((0.0, 0.8, 0.325)),
        'wheel_rear_right': pytest.approx((0.0, -0.8, 0.325)),
    }


def test_wheel_mesh_has_axle_diameter():
    _, _, vertices, _, faces = geometry.wheel_configs(entry('test_sedan'))[0]

    radii = {round(math.hypot(v[0], v[2]), 6) for v in vertices}
    assert radii == {round(0.65 / 2, 6)}
    widths = {round(v[1], 6) for v in vertices}
    assert len(widths) == 2
    assert all(len(face) >= 3 for face in faces)


def test_additional_axles_get_wheels():
    names = [name for name, *_ in geometry.wheel_configs(entry('test_truck'))]

    assert names[-2:] == ['wheel_additional_1_left', 'wheel_additional_1_right']
    assert len(names) == 6


def test_pedestrians_have_no_wheels():
    walker = entry('test_walker', 'pedestrians/PedestrianCatalog.xosc')

    assert geometry.wheel_configs(walker) == []


# --- model alignment ---------------------------------------------------------

def test_alignment_centers_model_without_scaling():
    box = entry('test_sedan').bounding_box

    scale, translation = geometry.model_alignment(
        (-2.0, -1.0, 0.0), (2.0, 1.0, 1.4), box, scale_mode=None)

    assert scale == pytest.approx((1.0, 1.0, 1.0))
    assert translation == pytest.approx((1.4, 0.0, 0.75 - 0.7))


@pytest.mark.parametrize('mode', ['None', 'BBToModel'])
def test_alignment_other_scale_modes_do_not_scale(mode):
    box = entry('test_sedan').bounding_box

    scale, _ = geometry.model_alignment((-2, -1, 0), (2, 1, 1.4), box, mode)

    assert scale == pytest.approx((1.0, 1.0, 1.0))


def test_alignment_model_to_bb_scales_per_axis():
    box = entry('test_sedan').bounding_box  # 4.6 x 1.9 x 1.5 at (1.4, 0, 0.75)

    scale, translation = geometry.model_alignment(
        (-1.0, -0.5, 0.2), (3.0, 1.5, 1.7), box, scale_mode='ModelToBB')

    assert scale == pytest.approx((4.6 / 4.0, 1.9 / 2.0, 1.5 / 1.5))
    # Scaled model center goes onto the catalog box center.
    center = (1.0 * scale[0], 0.5 * scale[1], 0.95 * scale[2])
    assert translation == pytest.approx(
        (1.4 - center[0], 0.0 - center[1], 0.75 - center[2]))


def test_alignment_keeps_flat_axes_unscaled():
    box = entry('test_sedan').bounding_box

    scale, _ = geometry.model_alignment(
        (-2.0, -1.0, 0.0), (2.0, 1.0, 0.0), box, scale_mode='ModelToBB')

    assert scale[2] == pytest.approx(1.0)


def test_alignment_never_scales_to_zero():
    box = type('Box', (), {'center': (0.0, 0.0, 0.0), 'length': 4.0,
                           'width': 0.0, 'height': 1.0})()

    scale, _ = geometry.model_alignment((-1, -1, 0), (1, 1, 1), box, 'ModelToBB')

    assert scale == pytest.approx((2.0, 1.0, 1.0))
