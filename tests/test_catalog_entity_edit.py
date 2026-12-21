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

import bpy
import pytest

from addon import esmini_preview
from addon import popup_entity_edit_properties as edit

from .test_entity_catalog import place, visual_parts, write_catalog


def polygon_materials(obj):
    return {obj.data.materials[p.material_index].name for p in obj.data.polygons}


def test_catalog_info_lists_catalog_and_entry(tmp_path, catalog_scene):
    del catalog_scene
    catalog = write_catalog(tmp_path / 'assets')
    root, _ = place(catalog, 'sedan')

    info = edit.catalog_info(root)

    assert info == {'Catalog': 'VehicleCatalog', 'Entry': 'sedan',
                    'Category': 'car', 'File': str(catalog)}


def test_builtin_entities_have_no_catalog_info():
    obj = bpy.data.objects.new('plain', None)
    try:
        assert edit.catalog_info(obj) is None
    finally:
        bpy.data.objects.remove(obj)


def test_editing_catalog_entity_keeps_its_look(tmp_path, catalog_scene):
    del catalog_scene
    catalog = write_catalog(tmp_path / 'assets', glb_bounds=None)
    root, _ = place(catalog, 'sedan')
    before = polygon_materials(root)

    edit.apply_entity_edit(root, 'ego', 33.0, (0.1, 0.9, 0.1, 1.0))

    assert root.name == 'ego'
    assert root.data.name == 'ego'
    assert root['speed_initial'] == pytest.approx(33.0)
    assert polygon_materials(root) == before
    assert root['entity_subtype'] == 'catalog'
    assert root['catalog_entry'] == 'sedan'


def test_renaming_catalog_entity_keeps_trajectory_owner(tmp_path, catalog_scene):
    del catalog_scene
    catalog = write_catalog(tmp_path / 'assets', glb_bounds=None)
    root, _ = place(catalog, 'sedan')
    from addon import helpers
    trajectory = bpy.data.objects.new('trajectory', None)
    helpers.link_object_openscenario(bpy.context, trajectory, subcategory='trajectories')
    trajectory['owner_name'] = root.name

    edit.apply_entity_edit(root, 'ego', 30.0, (0.9, 0.1, 0.1, 1.0))

    assert trajectory['owner_name'] == 'ego'


def test_preview_collects_catalog_entity_root_only(tmp_path, catalog_scene):
    del catalog_scene
    catalog = write_catalog(tmp_path / 'assets')
    root, _ = place(catalog, 'sedan')
    assert visual_parts(root)

    states = esmini_preview._collect_entities_for_preview()

    assert [state.name for state in states] == [root.name]
    assert states[0].object_ref is root
