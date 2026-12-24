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
import pathlib
import sys
import xml.etree.ElementTree as ET

import pytest

ADDON = pathlib.Path(__file__).parents[1] / 'addon'


def load(name):
    spec = importlib.util.spec_from_file_location(name, ADDON / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


xosc_catalog = load('xosc_catalog')
catalog_export = load('catalog_export')

VEHICLE = ('<Vehicle name="{name}" vehicleCategory="car" mass="1000"{model}>'
           '<BoundingBox><Center x="1" y="0" z="0.7"/>'
           '<Dimensions length="4" width="1.8" height="1.4"/></BoundingBox>'
           '<Performance maxSpeed="50" maxDeceleration="8" maxAcceleration="5"/>'
           '<Axles><FrontAxle maxSteering="0.5" wheelDiameter="0.6" trackWidth="1.5" '
           'positionX="2.5" positionZ="0.3"/><RearAxle maxSteering="0" '
           'wheelDiameter="0.6" trackWidth="1.5" positionX="0" positionZ="0.3"/>'
           '</Axles><Properties/></Vehicle>')
PEDESTRIAN = ('<Pedestrian name="{name}" pedestrianCategory="pedestrian" mass="70"'
              '{model}><BoundingBox><Center x="0" y="0" z="0.9"/>'
              '<Dimensions length="0.5" width="0.6" height="1.8"/></BoundingBox>'
              '<Properties/></Pedestrian>')


def vehicle_xml(name='sedan', model3d=None):
    return VEHICLE.format(name=name, model=f' model3d="{model3d}"' if model3d else '')


def placed(name, kind, xml, catalog_path, catalog_name='VehicleCatalog'):
    return catalog_export.PlacedEntity(
        object_name=name, kind=kind, entry_xml=xml, catalog_name=catalog_name,
        catalog_path=None if catalog_path is None else pathlib.Path(catalog_path))


@pytest.fixture
def assets(tmp_path):
    '''asam-openx-assets layout: xosc/Catalogs/Vehicles + models/...'''
    catalog = tmp_path / 'assets' / 'xosc' / 'Catalogs' / 'Vehicles' / 'VehicleCatalog.xosc'
    catalog.parent.mkdir(parents=True)
    catalog.write_text('<OpenSCENARIO/>', encoding='utf-8')
    model = tmp_path / 'assets' / 'models' / 'car' / 'car.xoma'
    model.parent.mkdir(parents=True)
    model.write_text('{}', encoding='utf-8')
    scenario_dir = tmp_path / 'export' / 'xosc'
    scenario_dir.mkdir(parents=True)
    return catalog, model, scenario_dir


# --- relative_path -----------------------------------------------------------

def test_relative_path_uses_forward_slashes(tmp_path):
    target = tmp_path / 'a' / 'b' / 'car.glb'

    result = catalog_export.relative_path(target, tmp_path / 'x' / 'xosc')

    assert result == '../../a/b/car.glb'


# --- with_model3d ------------------------------------------------------------

def test_with_model3d_sets_and_drops_attribute():
    xml = vehicle_xml(model3d='old.xoma')

    assert ET.fromstring(catalog_export.with_model3d(xml, 'new.glb')).get('model3d') == 'new.glb'
    assert ET.fromstring(catalog_export.with_model3d(xml, None)).get('model3d') is None


def test_with_model3d_replaces_legacy_pedestrian_model():
    xml = PEDESTRIAN.format(name='walker', model=' model="old.osgb"')

    element = ET.fromstring(catalog_export.with_model3d(xml, 'new.glb'))

    assert element.get('model') is None
    assert element.get('model3d') == 'new.glb'


# --- collect_entries ---------------------------------------------------------

def test_openmaterial_export_points_at_xoma_relative_to_scenario(assets):
    catalog, model, scenario_dir = assets
    xml = vehicle_xml(model3d='../models/car/car.xoma')

    result = catalog_export.collect_entries(
        [placed('sedan_1', 'vehicle', xml, catalog)], scenario_dir, openmaterial=True)

    element = ET.fromstring(result.entries['vehicle']['sedan'])
    assert (scenario_dir / element.get('model3d')).resolve() == model.resolve()
    assert result.warnings == []


def test_simulator_export_points_at_sibling_glb(assets):
    catalog, model, scenario_dir = assets
    model.with_suffix('.glb').write_bytes(b'glTF')
    xml = vehicle_xml(model3d='../models/car/car.xoma')

    result = catalog_export.collect_entries(
        [placed('sedan_1', 'vehicle', xml, catalog)], scenario_dir, openmaterial=False)

    element = ET.fromstring(result.entries['vehicle']['sedan'])
    assert (scenario_dir / element.get('model3d')).resolve() == model.with_suffix('.glb').resolve()


def test_simulator_export_drops_model_without_simulator_file(assets):
    catalog, _, scenario_dir = assets
    xml = vehicle_xml(model3d='../models/car/car.xoma')

    result = catalog_export.collect_entries(
        [placed('sedan_1', 'vehicle', xml, catalog)], scenario_dir, openmaterial=False)

    assert ET.fromstring(result.entries['vehicle']['sedan']).get('model3d') is None
    assert result.warnings == []


def test_copy_models_numbers_repeated_filename_collisions(assets):
    catalog, model, scenario_dir = assets
    other = model.parent.parent / 'other' / 'car.glb'
    other.parent.mkdir()
    other.write_bytes(b'other model')
    model.with_suffix('.glb').write_bytes(b'first model')
    model_dir = scenario_dir.parent / 'models' / 'entities'
    model_dir.mkdir(parents=True)
    (model_dir / 'car.glb').write_bytes(b'built-in model')

    result = catalog_export.collect_entries([
        placed('first', 'vehicle', vehicle_xml('first', '../models/car/car.xoma'), catalog),
        placed('second', 'vehicle', vehicle_xml('second', '../models/other/car.glb'), catalog),
    ], scenario_dir, openmaterial=False, model_dir=model_dir, generated_model_stems=('car',))

    assert (model_dir / 'car.glb').read_bytes() == b'built-in model'
    for name, filename, content in [('first', 'car_1.glb', b'first model'),
                                    ('second', 'car_2.glb', b'other model')]:
        element = ET.fromstring(result.entries['vehicle'][name])
        assert element.get('model3d') == f'../models/entities/{filename}'
        assert (model_dir / filename).read_bytes() == content


@pytest.mark.parametrize('openmaterial', [True, False])
def test_missing_model_warns_and_keeps_raw_path_for_openmaterial(assets, openmaterial):
    catalog, _, scenario_dir = assets
    xml = vehicle_xml(model3d='../models/gone/gone.xoma')

    result = catalog_export.collect_entries(
        [placed('sedan_1', 'vehicle', xml, catalog)], scenario_dir, openmaterial)

    element = ET.fromstring(result.entries['vehicle']['sedan'])
    expected = '../models/gone/gone.xoma' if openmaterial else None
    assert element.get('model3d') == expected
    assert len(result.warnings) == 1
    assert 'sedan_1' in result.warnings[0] and 'gone.xoma' in result.warnings[0]


def test_entry_used_twice_is_merged_once(assets):
    catalog, _, scenario_dir = assets
    xml = vehicle_xml()

    result = catalog_export.collect_entries(
        [placed('a', 'vehicle', xml, catalog), placed('b', 'vehicle', xml, catalog)],
        scenario_dir, openmaterial=True)

    assert list(result.entries['vehicle']) == ['sedan']


def test_different_entries_with_same_name_are_an_error(assets):
    catalog, _, scenario_dir = assets
    other = vehicle_xml().replace('mass="1000"', 'mass="2000"')

    with pytest.raises(catalog_export.CatalogExportError, match='sedan'):
        catalog_export.collect_entries(
            [placed('a', 'vehicle', vehicle_xml(), catalog),
             placed('b', 'vehicle', other, catalog)],
            scenario_dir, openmaterial=True)


def test_pedestrians_are_collected_separately(assets):
    catalog, _, scenario_dir = assets
    walker = PEDESTRIAN.format(name='walker', model='')

    result = catalog_export.collect_entries(
        [placed('w', 'pedestrian', walker, catalog, 'PedestrianCatalog')],
        scenario_dir, openmaterial=True)

    assert list(result.entries['pedestrian']) == ['walker']
    assert result.entries['vehicle'] == {}


def test_invalid_snapshot_is_an_error(assets):
    catalog, _, scenario_dir = assets

    with pytest.raises(catalog_export.CatalogExportError, match='sedan_1'):
        catalog_export.collect_entries(
            [placed('sedan_1', 'vehicle', '<Vehicle name="x"', catalog)],
            scenario_dir, openmaterial=True)


# --- merge_into_catalog ------------------------------------------------------

def test_merge_creates_catalog_file(tmp_path):
    path = tmp_path / 'catalogs' / 'vehicles' / 'VehicleCatalog.xosc'

    catalog_export.merge_into_catalog(path, 'VehicleCatalog', {'sedan': vehicle_xml()})

    catalog = xosc_catalog.load_catalog(path)
    assert catalog.name == 'VehicleCatalog'
    assert [entry.name for entry in catalog.entries] == ['sedan']
    root = ET.parse(path).getroot()
    assert root.find('FileHeader') is not None


def test_merge_appends_to_generated_catalog(tmp_path):
    path = tmp_path / 'VehicleCatalog.xosc'
    catalog_export.merge_into_catalog(path, 'VehicleCatalog', {'car_1': vehicle_xml('car_1')})

    catalog_export.merge_into_catalog(path, 'VehicleCatalog', {'sedan': vehicle_xml()})

    names = [entry.name for entry in xosc_catalog.load_catalog(path).entries]
    assert names == ['car_1', 'sedan']


def test_merge_rejects_name_clash_with_generated_entry(tmp_path):
    path = tmp_path / 'VehicleCatalog.xosc'
    catalog_export.merge_into_catalog(path, 'VehicleCatalog', {'sedan': vehicle_xml()})

    with pytest.raises(catalog_export.CatalogExportError, match='sedan'):
        catalog_export.merge_into_catalog(path, 'VehicleCatalog', {'sedan': vehicle_xml()})


# --- review fixes -----------------------------------------------------------

def test_kind_must_match_the_entry(assets):
    catalog, _, scenario_dir = assets

    with pytest.raises(catalog_export.CatalogExportError, match='sedan_1'):
        catalog_export.collect_entries(
            [placed('sedan_1', 'pedestrian', vehicle_xml(), catalog)],
            scenario_dir, openmaterial=True)


def test_entry_names_are_returned_per_object(assets):
    catalog, _, scenario_dir = assets

    result = catalog_export.collect_entries(
        [placed('a', 'vehicle', vehicle_xml(), catalog),
         placed('b', 'vehicle', vehicle_xml('van'), catalog)],
        scenario_dir, openmaterial=True)

    assert result.entry_names == {'a': 'sedan', 'b': 'van'}


def test_unknown_catalog_path_warns_about_relative_model(tmp_path):
    scenario_dir = tmp_path / 'xosc'
    xml = vehicle_xml(model3d='../models/car/car.xoma')

    result = catalog_export.collect_entries(
        [placed('sedan_1', 'vehicle', xml, None)], scenario_dir, openmaterial=True)

    assert ET.fromstring(result.entries['vehicle']['sedan']).get('model3d') == \
        '../models/car/car.xoma'
    assert len(result.warnings) == 1


def test_merge_can_replace_a_stale_catalog_file(tmp_path):
    path = tmp_path / 'VehicleCatalog.xosc'
    catalog_export.merge_into_catalog(path, 'VehicleCatalog', {'sedan': vehicle_xml()})

    catalog_export.merge_into_catalog(path, 'VehicleCatalog', {'van': vehicle_xml('van')},
                                      replace_existing=True)

    assert [e.name for e in xosc_catalog.load_catalog(path).entries] == ['van']
