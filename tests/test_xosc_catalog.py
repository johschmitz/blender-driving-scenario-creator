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
import os
import pathlib
import shutil
import sys
import xml.etree.ElementTree as ET

import pytest

MODULE_PATH = pathlib.Path(__file__).parents[1] / 'addon' / 'xosc_catalog.py'
SPEC = importlib.util.spec_from_file_location('xosc_catalog', MODULE_PATH)
xosc_catalog = importlib.util.module_from_spec(SPEC)
# Register before executing so dataclasses can resolve the module.
sys.modules[SPEC.name] = xosc_catalog
SPEC.loader.exec_module(xosc_catalog)

FIXTURES = pathlib.Path(__file__).parent / 'fixtures' / 'catalogs'
VEHICLE_CATALOG = FIXTURES / 'vehicles' / 'VehicleCatalog.xosc'
PEDESTRIAN_CATALOG = FIXTURES / 'pedestrians' / 'PedestrianCatalog.xosc'


def entry_by_name(catalog, name):
    return next(entry for entry in catalog.entries if entry.name == name)


def write_catalog(path, body, name='VehicleCatalog'):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<OpenSCENARIO>\n'
        '<FileHeader revMajor="1" revMinor="3" date="2026-12-21T00:00:00" '
        'description="t" author="t"/>\n'
        f'<Catalog name="{name}">{body}</Catalog>\n</OpenSCENARIO>\n',
        encoding='utf-8')
    return path


VEHICLE_BODY = '''
<Vehicle name="{name}" vehicleCategory="car" mass="1000"{model}>
  <BoundingBox><Center x="1.0" y="0.0" z="0.7"/>
    <Dimensions length="4.0" width="1.8" height="1.4"/></BoundingBox>
  <Performance maxSpeed="50" maxDeceleration="8" maxAcceleration="5"/>
  <Axles>
    <FrontAxle maxSteering="0.5" wheelDiameter="0.6" trackWidth="1.5"
               positionX="2.5" positionZ="0.3"/>
    <RearAxle maxSteering="0" wheelDiameter="0.6" trackWidth="1.5"
              positionX="0" positionZ="0.3"/>
  </Axles>
  <Properties/>
</Vehicle>'''


def vehicle(name='car_a', model3d=None):
    model = f' model3d="{model3d}"' if model3d else ''
    return VEHICLE_BODY.format(name=name, model=model)


# --- load_catalog: vehicles -------------------------------------------------

def test_reads_catalog_name_and_supported_entries():
    catalog = xosc_catalog.load_catalog(VEHICLE_CATALOG)

    assert catalog.name == 'VehicleCatalog'
    assert catalog.path == VEHICLE_CATALOG
    assert [entry.name for entry in catalog.entries] == ['test_sedan', 'test_truck']


def test_reads_vehicle_bounding_box_axles_and_category():
    catalog = xosc_catalog.load_catalog(VEHICLE_CATALOG)
    sedan = entry_by_name(catalog, 'test_sedan')

    assert sedan.kind == 'vehicle'
    assert sedan.category == 'car'
    assert sedan.catalog_name == 'VehicleCatalog'
    assert sedan.catalog_path == VEHICLE_CATALOG
    assert sedan.bounding_box.center == pytest.approx((1.4, 0.0, 0.75))
    assert sedan.bounding_box.length == pytest.approx(4.6)
    assert sedan.bounding_box.width == pytest.approx(1.9)
    assert sedan.bounding_box.height == pytest.approx(1.5)
    assert sedan.front_axle.position_x == pytest.approx(2.8)
    assert sedan.front_axle.max_steering == pytest.approx(0.6)
    assert sedan.rear_axle.wheel_diameter == pytest.approx(0.65)
    assert sedan.rear_axle.track_width == pytest.approx(1.6)
    assert sedan.rear_axle.position_z == pytest.approx(0.325)
    assert sedan.additional_axles == ()


def test_reads_scale_mode_and_raw_model3d():
    catalog = xosc_catalog.load_catalog(VEHICLE_CATALOG)
    sedan = entry_by_name(catalog, 'test_sedan')
    truck = entry_by_name(catalog, 'test_truck')

    assert sedan.scale_mode == 'ModelToBB'
    assert sedan.model3d == '../models/vehicles/test_sedan/test_sedan.xoma'
    assert truck.scale_mode is None
    assert truck.model3d is None
    assert truck.model3d_path is None


def test_resolves_parameter_defaults():
    catalog = xosc_catalog.load_catalog(VEHICLE_CATALOG)
    truck = entry_by_name(catalog, 'test_truck')

    assert truck.category == 'truck'
    assert truck.bounding_box.length == pytest.approx(8.5)
    assert truck.front_axle.position_z == pytest.approx(0.5)
    assert len(truck.additional_axles) == 1
    assert truck.additional_axles[0].position_x == pytest.approx(1.4)
    assert truck.additional_axles[0].position_z == pytest.approx(0.5)


def test_keeps_entry_xml_verbatim_with_parameters():
    catalog = xosc_catalog.load_catalog(VEHICLE_CATALOG)
    truck = entry_by_name(catalog, 'test_truck')

    element = ET.fromstring(truck.xml)
    assert element.tag == 'Vehicle'
    assert element.get('name') == 'test_truck'
    assert element.get('mass') == '$Mass'
    assert element.find('ParameterDeclarations') is not None


def test_skips_trailers_and_unsupported_entry_types():
    catalog = xosc_catalog.load_catalog(VEHICLE_CATALOG)

    skipped = dict(catalog.skipped)
    assert set(skipped) == {'test_trailer', 'test_cone'}
    assert 'trailer' in skipped['test_trailer']
    assert 'MiscObject' in skipped['test_cone']


# --- load_catalog: pedestrians ----------------------------------------------

def test_reads_pedestrian_entry():
    catalog = xosc_catalog.load_catalog(PEDESTRIAN_CATALOG)
    walker = entry_by_name(catalog, 'test_walker')

    assert catalog.name == 'PedestrianCatalog'
    assert walker.kind == 'pedestrian'
    assert walker.category == 'pedestrian'
    assert walker.bounding_box.height == pytest.approx(1.8)
    assert walker.front_axle is None
    assert walker.rear_axle is None
    assert walker.additional_axles == ()
    assert walker.model3d == '../models/pedestrians/test_walker.glb'


def test_reads_legacy_pedestrian_model_attribute(tmp_path):
    path = write_catalog(tmp_path / 'Peds.xosc', '''
<Pedestrian name="old" pedestrianCategory="pedestrian" mass="70" model="walker.osgb">
  <BoundingBox><Center x="0" y="0" z="0.9"/>
    <Dimensions length="0.5" width="0.6" height="1.8"/></BoundingBox>
  <Properties/>
</Pedestrian>''', name='PedestrianCatalog')

    walker = xosc_catalog.load_catalog(path).entries[0]

    assert walker.model3d == 'walker.osgb'


# --- load_catalog: invalid input --------------------------------------------

def test_malformed_xml_raises_catalog_error(tmp_path):
    path = tmp_path / 'broken.xosc'
    path.write_text('<OpenSCENARIO><Catalog name="x">', encoding='utf-8')

    with pytest.raises(xosc_catalog.CatalogError, match='broken.xosc'):
        xosc_catalog.load_catalog(path)


def test_file_without_catalog_raises_catalog_error(tmp_path):
    path = tmp_path / 'scenario.xosc'
    path.write_text('<OpenSCENARIO><Entities/></OpenSCENARIO>', encoding='utf-8')

    with pytest.raises(xosc_catalog.CatalogError, match='no Catalog'):
        xosc_catalog.load_catalog(path)


def test_missing_file_raises_catalog_error(tmp_path):
    with pytest.raises(xosc_catalog.CatalogError, match='missing.xosc'):
        xosc_catalog.load_catalog(tmp_path / 'missing.xosc')


def test_entry_without_bounding_box_is_skipped_with_reason(tmp_path):
    path = write_catalog(tmp_path / 'V.xosc', vehicle('good') + '''
<Vehicle name="no_box" vehicleCategory="car" mass="1000">
  <Performance maxSpeed="50" maxDeceleration="8" maxAcceleration="5"/>
  <Axles>
    <FrontAxle maxSteering="0.5" wheelDiameter="0.6" trackWidth="1.5" positionX="2.5" positionZ="0.3"/>
    <RearAxle maxSteering="0" wheelDiameter="0.6" trackWidth="1.5" positionX="0" positionZ="0.3"/>
  </Axles>
  <Properties/>
</Vehicle>''')

    catalog = xosc_catalog.load_catalog(path)

    assert [entry.name for entry in catalog.entries] == ['good']
    assert 'BoundingBox' in dict(catalog.skipped)['no_box']


def test_unresolvable_parameter_skips_entry_with_reason(tmp_path):
    path = write_catalog(tmp_path / 'V.xosc', vehicle('good') + '''
<Vehicle name="bad_param" vehicleCategory="car" mass="1000">
  <BoundingBox><Center x="1" y="0" z="0.7"/>
    <Dimensions length="$Unknown" width="1.8" height="1.4"/></BoundingBox>
  <Performance maxSpeed="50" maxDeceleration="8" maxAcceleration="5"/>
  <Axles>
    <FrontAxle maxSteering="0.5" wheelDiameter="0.6" trackWidth="1.5" positionX="2.5" positionZ="0.3"/>
    <RearAxle maxSteering="0" wheelDiameter="0.6" trackWidth="1.5" positionX="0" positionZ="0.3"/>
  </Axles>
  <Properties/>
</Vehicle>''')

    catalog = xosc_catalog.load_catalog(path)

    assert [entry.name for entry in catalog.entries] == ['good']
    assert '$Unknown' in dict(catalog.skipped)['bad_param']


def test_vehicle_without_axles_is_skipped_with_reason(tmp_path):
    path = write_catalog(tmp_path / 'V.xosc', '''
<Vehicle name="no_axles" vehicleCategory="car" mass="1000">
  <BoundingBox><Center x="1" y="0" z="0.7"/>
    <Dimensions length="4" width="1.8" height="1.4"/></BoundingBox>
  <Performance maxSpeed="50" maxDeceleration="8" maxAcceleration="5"/>
  <Properties/>
</Vehicle>''')

    catalog = xosc_catalog.load_catalog(path)

    assert catalog.entries == ()
    assert 'Axles' in dict(catalog.skipped)['no_axles']


# --- model3d resolution -----------------------------------------------------

def test_model3d_resolves_relative_to_catalog_folder(tmp_path):
    model = tmp_path / 'catalogs' / 'car.xoma'
    model.parent.mkdir(parents=True)
    model.write_text('{}', encoding='utf-8')
    path = write_catalog(tmp_path / 'catalogs' / 'V.xosc', vehicle(model3d='car.xoma'))

    entry = xosc_catalog.load_catalog(path).entries[0]

    assert entry.model3d_path == model.resolve()


def test_model3d_resolves_from_parent_folder_like_asset_repo(tmp_path):
    # asam-openx-assets: xosc/Catalogs/Vehicles/VehicleCatalog.xosc uses
    # "../models/..." which only exists relative to xosc/.
    model = tmp_path / 'models' / 'vehicles' / 'car' / 'car.xoma'
    model.parent.mkdir(parents=True)
    model.write_text('{}', encoding='utf-8')
    path = write_catalog(tmp_path / 'xosc' / 'Catalogs' / 'Vehicles' / 'VehicleCatalog.xosc',
                         vehicle(model3d='../models/vehicles/car/car.xoma'))

    entry = xosc_catalog.load_catalog(path).entries[0]

    assert entry.model3d_path == model.resolve()


def test_model3d_absolute_path(tmp_path):
    model = tmp_path / 'abs' / 'car.glb'
    model.parent.mkdir()
    model.write_bytes(b'glTF')
    path = write_catalog(tmp_path / 'V.xosc', vehicle(model3d=str(model)))

    entry = xosc_catalog.load_catalog(path).entries[0]

    assert entry.model3d_path == model.resolve()


def test_model3d_not_found_keeps_raw_value(tmp_path):
    path = write_catalog(tmp_path / 'V.xosc', vehicle(model3d='nowhere/car.xoma'))

    entry = xosc_catalog.load_catalog(path).entries[0]

    assert entry.model3d == 'nowhere/car.xoma'
    assert entry.model3d_path is None


@pytest.mark.parametrize('siblings, expected', [
    (('car.glb', 'car.gltf'), 'car.glb'),
    (('car.gltf',), 'car.gltf'),
    ((), None),
])
def test_resolve_model_geometry_from_xoma(tmp_path, siblings, expected):
    xoma = tmp_path / 'car.xoma'
    xoma.write_text('{}', encoding='utf-8')
    for name in siblings:
        (tmp_path / name).write_bytes(b'x')

    result = xosc_catalog.resolve_model_geometry(xoma)

    assert result == (tmp_path / expected if expected else None)


def test_resolve_model_geometry_direct_and_unsupported(tmp_path):
    glb = tmp_path / 'car.glb'
    glb.write_bytes(b'x')
    osgb = tmp_path / 'car.osgb'
    osgb.write_bytes(b'x')

    assert xosc_catalog.resolve_model_geometry(glb) == glb
    assert xosc_catalog.resolve_model_geometry(osgb) is None
    assert xosc_catalog.resolve_model_geometry(None) is None
    assert xosc_catalog.resolve_model_geometry(tmp_path / 'gone.glb') is None


@pytest.mark.parametrize('siblings, expected', [
    (('car.glb', 'car.osgb'), 'car.glb'),
    (('car.osgb',), 'car.osgb'),
    ((), None),
])
def test_resolve_simulator_model_from_xoma(tmp_path, siblings, expected):
    xoma = tmp_path / 'car.xoma'
    xoma.write_text('{}', encoding='utf-8')
    for name in siblings:
        (tmp_path / name).write_bytes(b'x')

    result = xosc_catalog.resolve_simulator_model(xoma)

    assert result == (tmp_path / expected if expected else None)


def test_resolve_simulator_model_direct(tmp_path):
    osgb = tmp_path / 'car.osgb'
    osgb.write_bytes(b'x')

    assert xosc_catalog.resolve_simulator_model(osgb) == osgb
    assert xosc_catalog.resolve_simulator_model(None) is None


# --- load_catalogs ----------------------------------------------------------

def test_load_catalogs_reads_files_and_folders_without_recursion(tmp_path):
    folder = tmp_path / 'catalogs'
    folder.mkdir()
    shutil.copy(VEHICLE_CATALOG, folder / 'VehicleCatalog.xosc')
    write_catalog(folder / 'More.xosc', vehicle('extra'), name='MoreVehicles')
    (folder / 'notes.txt').write_text('not a catalog', encoding='utf-8')
    write_catalog(folder / 'nested' / 'Deep.xosc', vehicle('deep'), name='Deep')

    results = xosc_catalog.load_catalogs([folder, PEDESTRIAN_CATALOG])

    names = [result.catalog.name for result in results]
    assert names == ['MoreVehicles', 'VehicleCatalog', 'PedestrianCatalog']
    assert all(result.error is None for result in results)


def test_load_catalogs_reports_errors_without_hiding_others(tmp_path):
    broken = tmp_path / 'broken.xosc'
    broken.write_text('<OpenSCENARIO>', encoding='utf-8')
    missing = tmp_path / 'missing'

    results = xosc_catalog.load_catalogs([broken, VEHICLE_CATALOG, missing])

    assert [result.path for result in results] == [broken, VEHICLE_CATALOG, missing]
    assert results[0].catalog is None and 'broken.xosc' in results[0].error
    assert results[1].error is None and results[1].catalog.name == 'VehicleCatalog'
    assert results[2].catalog is None and 'missing' in results[2].error


def test_load_catalogs_folder_without_catalog_files_reports_error(tmp_path):
    results = xosc_catalog.load_catalogs([tmp_path])

    assert len(results) == 1
    assert results[0].catalog is None
    assert 'no .xosc' in results[0].error


def test_entries_are_immutable():
    entry = xosc_catalog.load_catalog(VEHICLE_CATALOG).entries[0]

    with pytest.raises(AttributeError):
        entry.name = 'changed'


# --- review fixes -----------------------------------------------------------

def test_parameterized_model3d_is_resolved(tmp_path):
    model = tmp_path / 'car.glb'
    model.write_bytes(b'glTF')
    path = write_catalog(tmp_path / 'V.xosc', vehicle(model3d='$Model').replace(
        '<BoundingBox>',
        '<ParameterDeclarations><ParameterDeclaration name="Model" '
        'parameterType="string" value="car.glb"/></ParameterDeclarations>'
        '<BoundingBox>'))

    entry = xosc_catalog.load_catalog(path).entries[0]

    assert entry.model3d == 'car.glb'
    assert entry.model3d_path == model.resolve()


def test_model3d_parameter_without_default_keeps_entry(tmp_path):
    path = write_catalog(tmp_path / 'V.xosc', vehicle(model3d='$Missing'))

    catalog = xosc_catalog.load_catalog(path)

    assert [entry.name for entry in catalog.entries] == ['car_a']
    assert catalog.entries[0].model3d == '$Missing'
    assert catalog.entries[0].model3d_path is None


def test_model3d_with_windows_separators(tmp_path):
    model = tmp_path / 'models' / 'car.glb'
    model.parent.mkdir()
    model.write_bytes(b'glTF')
    path = write_catalog(tmp_path / 'xosc' / 'V.xosc',
                         vehicle(model3d='..\\models\\car.glb'))

    entry = xosc_catalog.load_catalog(path).entries[0]

    assert entry.model3d_path == model.resolve()


def test_overlong_model3d_does_not_break_the_catalog(tmp_path):
    path = write_catalog(tmp_path / 'V.xosc', vehicle(model3d='m' * 400 + '.glb'))

    entry = xosc_catalog.load_catalog(path).entries[0]

    assert entry.model3d_path is None


@pytest.mark.parametrize('value', ['nan', 'inf', '-inf', '1_0', '0', '-2'])
def test_invalid_dimensions_skip_entry(tmp_path, value):
    body = vehicle('bad').replace('length="4.0"', f'length="{value}"')
    path = write_catalog(tmp_path / 'V.xosc', vehicle('good') + body)

    catalog = xosc_catalog.load_catalog(path)

    assert [entry.name for entry in catalog.entries] == ['good']
    assert 'length' in dict(catalog.skipped)['bad']


@pytest.mark.parametrize('value', ['nan', 'inf', '1_0'])
def test_invalid_numbers_skip_entry(tmp_path, value):
    body = vehicle('bad').replace('positionX="2.5"', f'positionX="{value}"')
    path = write_catalog(tmp_path / 'V.xosc', vehicle('good') + body)

    catalog = xosc_catalog.load_catalog(path)

    assert [entry.name for entry in catalog.entries] == ['good']
    assert 'positionX' in dict(catalog.skipped)['bad']


def test_negative_and_exponent_numbers_are_valid(tmp_path):
    body = vehicle('ok').replace('y="0.0"', 'y="-1.5e-1"')
    path = write_catalog(tmp_path / 'V.xosc', body)

    entry = xosc_catalog.load_catalog(path).entries[0]

    assert entry.bounding_box.center[1] == pytest.approx(-0.15)


def test_duplicate_entry_names_keep_the_first(tmp_path):
    path = write_catalog(tmp_path / 'V.xosc', vehicle('twin') + vehicle('twin'))

    catalog = xosc_catalog.load_catalog(path)

    assert [entry.name for entry in catalog.entries] == ['twin']
    assert 'duplicate' in dict(catalog.skipped)['twin']


def test_scenario_file_in_catalog_folder_reports_error(tmp_path):
    (tmp_path / 'scenario.xosc').write_text(
        '<OpenSCENARIO><FileHeader/><Entities/></OpenSCENARIO>', encoding='utf-8')
    write_catalog(tmp_path / 'V.xosc', vehicle('car'))

    results = xosc_catalog.load_catalogs([tmp_path])

    assert results[0].catalog is not None
    assert results[1].catalog is None and 'no Catalog' in results[1].error


# --- CatalogCache -----------------------------------------------------------

def test_cache_reuses_catalog_until_file_changes(tmp_path):
    path = write_catalog(tmp_path / 'V.xosc', vehicle('first'))
    cache = xosc_catalog.CatalogCache()

    first = cache.load([path])[0].catalog
    again = cache.load([path])[0].catalog
    write_catalog(path, vehicle('second'))
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    changed = cache.load([path])[0].catalog

    assert again is first
    assert [entry.name for entry in changed.entries] == ['second']


def test_cache_picks_up_new_files_in_folder(tmp_path):
    write_catalog(tmp_path / 'A.xosc', vehicle('a'), name='A')
    cache = xosc_catalog.CatalogCache()
    assert [r.catalog.name for r in cache.load([tmp_path])] == ['A']

    write_catalog(tmp_path / 'B.xosc', vehicle('b'), name='B')

    assert [r.catalog.name for r in cache.load([tmp_path])] == ['A', 'B']


def test_cache_reports_errors_and_recovers(tmp_path):
    path = tmp_path / 'V.xosc'
    path.write_text('<OpenSCENARIO>', encoding='utf-8')
    cache = xosc_catalog.CatalogCache()
    assert cache.load([path])[0].error is not None

    write_catalog(path, vehicle('fixed'))
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))

    assert cache.load([path])[0].catalog.entries[0].name == 'fixed'


# --- filter_entries ---------------------------------------------------------

@pytest.mark.parametrize('text, expected', [
    ('', ['test_sedan', 'test_truck']),
    ('   ', ['test_sedan', 'test_truck']),
    ('SEDAN', ['test_sedan']),
    ('truck', ['test_truck']),
    ('vehiclecat', ['test_sedan', 'test_truck']),
    ('bicycle', []),
])
def test_filter_entries_matches_name_category_and_catalog(text, expected):
    catalog = xosc_catalog.load_catalog(VEHICLE_CATALOG)

    result = xosc_catalog.filter_entries(catalog.entries, text)

    assert [entry.name for entry in result] == expected


def test_cache_forgets_files_no_longer_requested(tmp_path):
    first = write_catalog(tmp_path / 'A.xosc', vehicle('a'), name='A')
    second = write_catalog(tmp_path / 'B.xosc', vehicle('b'), name='B')
    cache = xosc_catalog.CatalogCache()
    cache.load([first, second])

    cache.load([second])

    assert cache.cached_paths() == {second}
