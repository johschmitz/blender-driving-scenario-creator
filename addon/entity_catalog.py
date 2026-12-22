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
Place a vehicle or pedestrian from an OpenSCENARIO catalog entry.
'''

from collections.abc import Callable
from pathlib import Path

import bpy

from . import (catalog_model, entity_catalog_geometry, helpers, preview_wheels,
               xosc_catalog)
from .entity import entity
from .entity_base import DSC_OT_entity

# entity_subtype of catalog entities. Keeps built-in subtype behavior
# (trailer hitches, paint materials, generated catalog entries) away.
CATALOG_SUBTYPE = xosc_catalog.CATALOG_ENTITY_SUBTYPE

Report = Callable[[set[str], str], None]


def load_entry(catalog_path: str | Path, entry_name: str) -> xosc_catalog.CatalogEntry:
    '''
        Read one entry from a catalog. Raises xosc_catalog.CatalogError.
    '''
    catalog = xosc_catalog.load_catalog(Path(catalog_path))
    for candidate in catalog.entries:
        if candidate.name == entry_name:
            return candidate
    reason = dict(catalog.skipped).get(entry_name)
    message = f'Entry {entry_name} not found in {catalog_path}'
    raise xosc_catalog.CatalogError(f'{message}: {reason}' if reason else message)


def make_catalog_entity(context, entry: xosc_catalog.CatalogEntry,
                        report: Report) -> entity:
    '''
        The entity model the placement operator creates objects from.
    '''
    def get_vertices_edges_faces():
        return entity_catalog_geometry.box_mesh(entry.bounding_box)

    def get_wheel_configs():
        return entity_catalog_geometry.wheel_configs(entry)

    def setup_entity_object(context, obj):
        setup_catalog_object(context, obj, entry, report)

    return entity(context, entry.kind, CATALOG_SUBTYPE, get_vertices_edges_faces,
                  get_wheel_configs=get_wheel_configs,
                  setup_entity_object=setup_entity_object)


def setup_catalog_object(context, obj, entry: xosc_catalog.CatalogEntry,
                         report: Report) -> None:
    '''
        Store the catalog entry on the entity root and add its display model.
    '''
    obj['catalog_category'] = entry.category
    obj['catalog_name'] = entry.catalog_name
    obj['catalog_entry'] = entry.name
    obj['catalog_path'] = str(entry.catalog_path)
    # Copy at placement time, so export works even if the catalog changes.
    obj['catalog_entry_xml'] = entry.xml
    if entry.front_axle is not None:
        obj[preview_wheels.MAX_STEERING_KEY] = entry.front_axle.max_steering

    model_path = xosc_catalog.resolve_model_geometry(entry.model3d_path)
    if model_path is None:
        return
    try:
        catalog_model.add_visual_model(context, obj, model_path, entry)
    except catalog_model.ModelImportError as error:
        report({'WARNING'}, str(error))
        return
    # Show the model inside an outline of the catalog bounding box.
    obj.display_type = 'WIRE'
    for child in obj.children:
        if child.name.startswith('wheel_'):
            child.display_type = 'WIRE'
    helpers.select_activate_object(context, obj)


class DSC_OT_entity_catalog(DSC_OT_entity):
    bl_idname = 'dsc.entity_catalog'
    bl_label = 'Catalog entity'
    bl_description = 'Place a vehicle or pedestrian from an OpenSCENARIO catalog'
    bl_options = {'REGISTER', 'UNDO'}

    entity_type = 'vehicle'
    entity_subtype = CATALOG_SUBTYPE

    catalog_path: bpy.props.StringProperty(
        name='Catalog path', options={'HIDDEN', 'SKIP_SAVE'})
    catalog_entry: bpy.props.StringProperty(
        name='Catalog entry', options={'HIDDEN', 'SKIP_SAVE'})

    def invoke(self, context, event):
        try:
            self._entry = load_entry(self.catalog_path, self.catalog_entry)
        except xosc_catalog.CatalogError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        # Pedestrians snap to walking lanes, vehicles to driving lanes.
        self.entity_type = self._entry.kind
        return super().invoke(context, event)

    def create_object_model(self, context):
        self.entity = make_catalog_entity(context, self._entry, self.report)
