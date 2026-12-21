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

import json

import bpy
import pytest

import addon
from addon import popup_entity_catalog
from addon.popup_entity_properties import DSC_OT_popup_entity_properties


@pytest.fixture
def config_file(tmp_path, monkeypatch):
    '''Keep tests away from the real Blender user config.'''
    path = tmp_path / 'config.json'
    monkeypatch.setattr(addon, '_get_config_file_path', lambda: path)
    return path


@pytest.fixture
def registered_addon(config_file):
    addon.register()
    yield config_file
    addon.unregister()


def test_catalog_operators_register_and_unregister(registered_addon):
    del registered_addon
    assert hasattr(bpy.types, 'DSC_OT_popup_entity_catalog')
    assert hasattr(bpy.types, 'DSC_OT_catalog_path_add')
    assert hasattr(bpy.types, 'DSC_OT_catalog_path_remove')


def test_preferences_have_catalog_paths():
    annotations = addon.DSC_AddonPreferences.__annotations__
    assert 'catalog_paths' in annotations


def test_entity_properties_popup_carries_catalog_selection():
    annotations = DSC_OT_popup_entity_properties.__annotations__
    assert 'catalog_path' in annotations
    assert 'catalog_entry' in annotations


@pytest.mark.parametrize('existing, new, expected', [
    ([], '/a/V.xosc', ['/a/V.xosc']),
    (['/a/V.xosc'], '/a/V.xosc', None),
    (['/a/V.xosc'], '/a/../a/V.xosc', None),
    (['/a/V.xosc'], '/b', ['/a/V.xosc', '/b']),
    (['/a'], '', None),
    (['/a'], '   ', None),
    # Unresolved blend-relative path (blend file not saved yet)
    (['/a'], '//catalogs/V.xosc', None),
    (['/a'], 'relative/V.xosc', None),
])
def test_with_added_path_rejects_empty_and_duplicates(existing, new, expected):
    assert popup_entity_catalog.with_added_path(existing, new) == expected


def test_format_dimensions():
    entry = type('E', (), {'bounding_box': type('B', (), {
        'length': 4.674, 'width': 2.086, 'height': 1.494})()})()

    assert popup_entity_catalog.format_dimensions(entry) == '4.67 × 2.09 × 1.49 m'


# --- catalog path storage (config isolated) ---------------------------------

def test_set_and_get_catalog_paths_use_config_without_prefs(config_file):
    popup_entity_catalog.set_catalog_paths(bpy.context, ['/a/V.xosc', '/b'])

    assert popup_entity_catalog.get_catalog_paths(bpy.context) == ['/a/V.xosc', '/b']
    assert json.loads(config_file.read_text()) == {'catalog_paths': ['/a/V.xosc', '/b']}


def test_saving_esmini_path_keeps_catalog_paths(config_file):
    popup_entity_catalog.set_catalog_paths(bpy.context, ['/a/V.xosc'])

    addon._save_esmini_library_path_to_config('/lib/esmini.so')

    assert json.loads(config_file.read_text()) == {
        'catalog_paths': ['/a/V.xosc'], 'esmini_library_path': '/lib/esmini.so'}
    assert addon._load_esmini_library_path_from_config() == '/lib/esmini.so'


def test_remove_operator_drops_path_and_ignores_bad_index(registered_addon):
    del registered_addon
    popup_entity_catalog.set_catalog_paths(bpy.context, ['/a/V.xosc', '/b'])

    assert bpy.ops.dsc.catalog_path_remove(index=5) == {'CANCELLED'}
    assert bpy.ops.dsc.catalog_path_remove(index=0) == {'FINISHED'}
    assert popup_entity_catalog.get_catalog_paths(bpy.context) == ['/b']


def test_add_operator_registers_file_and_folder(registered_addon, tmp_path):
    del registered_addon
    catalog = tmp_path / 'V.xosc'
    catalog.write_text('<OpenSCENARIO/>', encoding='utf-8')

    assert bpy.ops.dsc.catalog_path_add(filepath=str(catalog)) == {'FINISHED'}
    assert bpy.ops.dsc.catalog_path_add(
        folder=True, directory=str(tmp_path) + '/') == {'FINISHED'}
    assert bpy.ops.dsc.catalog_path_add(filepath=str(catalog)) == {'CANCELLED'}
    assert popup_entity_catalog.get_catalog_paths(bpy.context) == [
        str(catalog), str(tmp_path)]
