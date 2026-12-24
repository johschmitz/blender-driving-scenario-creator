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

import xml.etree.ElementTree as ET
from pathlib import Path

import bpy
import pytest

from addon import helpers

from .test_entity_catalog import place, write_catalog
from .test_openmaterial import entity as builtin_entity


def export(tmp_path, openmaterial=False, **options):
    target = tmp_path / 'export'
    result = bpy.ops.dsc.export_driving_scenario(
        directory=str(target), mesh_file_type='glb', openmaterial_export=openmaterial,
        openmaterial_author='Test', openmaterial_license='CC0-1.0',
        openmaterial_copyright='Test', **options)
    assert result == {'FINISHED'}
    return target


def scenario_objects(target):
    scenario = ET.parse(target / 'xosc' / 'bdsc_export.xosc')
    return {obj.get('name'): obj.find('CatalogReference')
            for obj in scenario.iter('ScenarioObject')}


def catalog_entries(target, kind='vehicles', name='VehicleCatalog'):
    root = ET.parse(target / 'catalogs' / kind / f'{name}.xosc').getroot()
    return {element.get('name'): element for element in root.find('Catalog')}


@pytest.mark.parametrize('openmaterial', [False, True])
@pytest.mark.parametrize('mode, options', [
    ('copy', {}),
    ('relative', {'copy_entity_models': False}),
    ('absolute', {'copy_entity_models': False, 'absolute_entity_model_paths': True}),
    ('copy', {'copy_entity_models': True, 'absolute_entity_model_paths': True}),
])
def test_catalog_entities_reference_one_merged_entry(tmp_path, catalog_scene, openmaterial,
                                                    mode, options):
    del catalog_scene
    catalog = write_catalog(tmp_path / 'assets')
    source_dir = tmp_path / 'assets' / 'models' / 'sedan'
    (source_dir / 'sedan.xoma').write_text('{"materialMappingUri": "../map.xomm"}')
    (source_dir.parent / 'map.xomm').write_text('{"materialMapping": [["paint", "paint.xomp"]]}')
    (source_dir.parent / 'paint.xomp').write_text('{}')
    first, _ = place(catalog, 'sedan', x=0.0)
    second, _ = place(catalog, 'sedan', x=20.0)

    target = export(tmp_path, openmaterial, **options)

    references = scenario_objects(target)
    for obj in (first, second):
        assert references[obj.name].get('catalogName') == 'VehicleCatalog'
        assert references[obj.name].get('entryName') == 'sedan'
    entries = catalog_entries(target)
    assert list(entries) == ['sedan']
    suffix = '.xoma' if openmaterial else '.glb'
    reference = Path(entries['sedan'].get('model3d'))
    assert reference.is_absolute() == (mode == 'absolute')
    model = (target / 'xosc' / reference).resolve()
    source = (source_dir / f'sedan{suffix}').resolve()
    if mode == 'copy':
        assert model.is_relative_to((target / 'models' / 'entities').resolve())
        assert model.read_bytes() == source.read_bytes()
        if openmaterial:
            assert model.with_suffix('.glb').is_file()
            assert (model.parent.parent / 'map.xomm').is_file()
            assert (model.parent.parent / 'paint.xomp').is_file()
        else:
            assert reference.as_posix() == '../models/entities/sedan.glb'
            assert list(model.parent.glob('*.glb')) == [model]
    else:
        assert model == source
        assert not (target / 'models' / 'entities' / 'catalog').exists()


def test_catalog_and_builtin_entities_share_the_catalog(tmp_path, catalog_scene):
    catalog = write_catalog(tmp_path / 'assets', model='models/sedan/shared.xoma')
    placed, _ = place(catalog, 'sedan')
    car = builtin_entity(catalog_scene, 'car')
    car.name = 'shared'
    collection = helpers.ensure_subcollection_openscenario(bpy.context, 'entities')
    for part in [car, *car.children_recursive]:
        collection.objects.link(part)
    car['speed_initial'] = 20

    target = export(tmp_path)

    assert set(catalog_entries(target)) == {car.name, 'sedan'}
    model_dir = target / 'models' / 'entities'
    assert (model_dir / 'shared.glb').is_file()
    reference = catalog_entries(target)['sedan'].get('model3d')
    copied = (target / 'xosc' / reference).resolve()
    assert reference == '../models/entities/shared_1.glb'
    assert copied.read_bytes() == (tmp_path / 'assets/models/sedan/shared.glb').read_bytes()
    references = scenario_objects(target)
    assert references[car.name].get('entryName') == car.name
    assert references[placed.name].get('entryName') == 'sedan'


def test_name_clash_with_builtin_entity_stops_export(tmp_path, catalog_scene):
    catalog = write_catalog(tmp_path / 'assets')
    place(catalog, 'sedan')
    car = builtin_entity(catalog_scene, 'car')
    collection = helpers.ensure_subcollection_openscenario(bpy.context, 'entities')
    for part in [car, *car.children_recursive]:
        collection.objects.link(part)
    car['speed_initial'] = 20
    car.name = 'sedan'

    with pytest.raises(RuntimeError, match='sedan'):
        bpy.ops.dsc.export_driving_scenario(directory=str(tmp_path / 'export'),
                                            mesh_file_type='glb')


def test_pedestrian_only_scene_creates_pedestrian_catalog(tmp_path, catalog_scene):
    del catalog_scene
    catalog = write_catalog(tmp_path / 'assets', glb_bounds=None)
    walker, _ = place(catalog, 'walker')

    target = export(tmp_path)

    assert list(catalog_entries(target, 'pedestrians', 'PedestrianCatalog')) == ['walker']
    reference = scenario_objects(target)[walker.name]
    assert reference.get('catalogName') == 'PedestrianCatalog'
    assert reference.get('entryName') == 'walker'


@pytest.mark.parametrize('openmaterial', [False, True])
def test_initial_position_is_the_root_position(tmp_path, catalog_scene, openmaterial):
    del catalog_scene
    catalog = write_catalog(tmp_path / 'assets')
    root, _ = place(catalog, 'sedan', x=12.5)

    target = export(tmp_path, openmaterial)

    scenario = ET.parse(target / 'xosc' / 'bdsc_export.xosc')
    private = next(p for p in scenario.iter('Private') if p.get('entityRef') == root.name)
    position = private.find('.//WorldPosition')
    assert float(position.get('x')) == pytest.approx(12.5)
    assert float(position.get('y')) == pytest.approx(5.0)


def test_openmaterial_export_writes_no_asset_for_catalog_entity(tmp_path, catalog_scene):
    del catalog_scene
    catalog = write_catalog(tmp_path / 'assets')
    root, _ = place(catalog, 'sedan')

    target = export(tmp_path, openmaterial=True)

    assert not list((target / 'models' / 'entities').glob(f'{root.name}*'))


def test_missing_model_still_exports(tmp_path, catalog_scene):
    del catalog_scene
    catalog = write_catalog(tmp_path / 'assets')
    place(catalog, 'sedan')
    for path in (tmp_path / 'assets' / 'models' / 'sedan').iterdir():
        path.unlink()

    target = export(tmp_path, openmaterial=True)

    assert catalog_entries(target)['sedan'].get('model3d') == 'models/sedan/sedan.xoma'


# --- review fixes -----------------------------------------------------------

def test_exporting_twice_into_one_folder_replaces_the_catalog(tmp_path, catalog_scene):
    del catalog_scene
    catalog = write_catalog(tmp_path / 'assets')
    place(catalog, 'sedan')
    export(tmp_path)

    target = export(tmp_path)

    assert list(catalog_entries(target)) == ['sedan']


def test_reexport_drops_entries_of_removed_catalog_entities(tmp_path, catalog_scene):
    del catalog_scene
    catalog = write_catalog(tmp_path / 'assets')
    first, _ = place(catalog, 'sedan')
    place(catalog, 'walker')
    export(tmp_path)
    bpy.data.objects.remove(first, do_unlink=True)
    place(catalog, 'walker')

    target = export(tmp_path)

    assert list(catalog_entries(target, 'pedestrians', 'PedestrianCatalog')) == ['walker']


@pytest.mark.parametrize('key', ['catalog_entry_xml', 'entity_type'])
def test_missing_catalog_properties_stop_export_with_message(tmp_path, catalog_scene, key):
    del catalog_scene
    catalog = write_catalog(tmp_path / 'assets')
    root, _ = place(catalog, 'sedan')
    del root[key]

    with pytest.raises(RuntimeError, match=root.name):
        bpy.ops.dsc.export_driving_scenario(directory=str(tmp_path / 'export'),
                                            mesh_file_type='glb')


def test_scenario_uses_entry_name_from_stored_entry(tmp_path, catalog_scene):
    del catalog_scene
    catalog = write_catalog(tmp_path / 'assets')
    root, _ = place(catalog, 'sedan')
    root['catalog_entry'] = 'renamed_by_hand'

    target = export(tmp_path)

    assert scenario_objects(target)[root.name].get('entryName') == 'sedan'


def test_heavy_truck_connections_patch_after_merge(tmp_path, catalog_scene):
    catalog = write_catalog(tmp_path / 'assets')
    place(catalog, 'sedan')
    truck = builtin_entity(catalog_scene, 'heavyTruck')
    collection = helpers.ensure_subcollection_openscenario(bpy.context, 'entities')
    for part in [truck, *truck.children_recursive]:
        collection.objects.link(part)
    truck['speed_initial'] = 20

    target = export(tmp_path)

    assert set(catalog_entries(target)) == {truck.name, 'sedan'}
