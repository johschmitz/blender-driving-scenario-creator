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
Registered OpenSCENARIO entity catalogs (addon preferences) and the
"From catalog" popup that lists their vehicle and pedestrian entries.
'''

import os
from pathlib import Path

import bpy

from . import addon_config, xosc_catalog

CATALOG_PATHS_CONFIG_KEY = 'catalog_paths'
ENTRY_ICONS = {'vehicle': 'AUTO', 'pedestrian': 'USER'}

_catalog_cache = xosc_catalog.CatalogCache()


def with_added_path(existing: list[str], new: str) -> list[str] | None:
    '''
        Return existing plus the normalized new path, or None if new is
        empty, not absolute or already registered. A blend-relative '//'
        path that Blender couldn't resolve (file not saved) is not absolute.
    '''
    candidate = new.strip()
    if not candidate or candidate.startswith('//') or not os.path.isabs(candidate):
        return None
    normalized = os.path.normpath(candidate)
    # normcase: on Windows C:\A and c:\a are the same folder.
    known = {os.path.normcase(os.path.normpath(path)) for path in existing}
    if os.path.normcase(normalized) in known:
        return None
    return [*existing, normalized]


def format_dimensions(entry: xosc_catalog.CatalogEntry) -> str:
    box = entry.bounding_box
    return f'{box.length:.2f} × {box.width:.2f} × {box.height:.2f} m'


def _addon_preferences(context):
    # Imported here: the package imports this module during registration.
    from . import _resolve_addon_preferences
    return _resolve_addon_preferences(context)


def _config_file() -> Path | None:
    from . import _get_config_file_path
    return _get_config_file_path()


def get_catalog_paths(context) -> list[str]:
    '''
        Registered catalog files and folders. Falls back to the config file
        when the addon preferences aren't available.
    '''
    prefs = _addon_preferences(context)
    if prefs is not None:
        return [item.path for item in prefs.catalog_paths if item.path]
    config_file = _config_file()
    if config_file is None:
        return []
    return addon_config.read_string_list(config_file, CATALOG_PATHS_CONFIG_KEY)


def set_catalog_paths(context, paths: list[str]) -> None:
    '''
        Store catalog paths in the preferences and the config file, which
        keeps them even if the preferences are never saved.
    '''
    prefs = _addon_preferences(context)
    if prefs is not None:
        prefs.catalog_paths.clear()
        for path in paths:
            prefs.catalog_paths.add().path = path
    config_file = _config_file()
    if config_file is not None:
        addon_config.update_config(config_file, **{CATALOG_PATHS_CONFIG_KEY: list(paths)})


def restore_catalog_paths(context) -> None:
    '''
        Fill empty preferences from the config file after registration.
    '''
    prefs = _addon_preferences(context)
    config_file = _config_file()
    if prefs is None or config_file is None or len(prefs.catalog_paths) > 0:
        return
    for path in addon_config.read_string_list(config_file, CATALOG_PATHS_CONFIG_KEY):
        prefs.catalog_paths.add().path = path


def draw_catalog_preferences(layout, prefs) -> None:
    box = layout.box()
    box.label(text='OpenSCENARIO entity catalogs (files or folders with .xosc files)')
    for index, item in enumerate(prefs.catalog_paths):
        row = box.row(align=True)
        icon = 'FILE_FOLDER' if os.path.isdir(item.path) else 'FILE'
        row.label(text=item.path, icon=icon)
        row.operator('dsc.catalog_path_remove', text='', icon='X').index = index
    row = box.row(align=True)
    row.operator('dsc.catalog_path_add', text='Add file…', icon='FILE').folder = False
    row.operator('dsc.catalog_path_add', text='Add folder…',
                 icon='FILE_FOLDER').folder = True


class DSC_catalog_path_item(bpy.types.PropertyGroup):
    path: bpy.props.StringProperty(name='Path')


class DSC_OT_catalog_path_add(bpy.types.Operator):
    bl_idname = 'dsc.catalog_path_add'
    bl_label = 'Add catalog'
    bl_description = 'Register an OpenSCENARIO catalog file or a folder of catalog files'
    bl_options = {'INTERNAL'}

    folder: bpy.props.BoolProperty(options={'HIDDEN', 'SKIP_SAVE'})
    filepath: bpy.props.StringProperty(subtype='FILE_PATH', options={'SKIP_SAVE'})
    directory: bpy.props.StringProperty(subtype='DIR_PATH', options={'SKIP_SAVE'})
    filter_glob: bpy.props.StringProperty(default='*.xosc', options={'HIDDEN'})
    filter_folder: bpy.props.BoolProperty(default=True, options={'HIDDEN'})

    def invoke(self, context, event):
        del event
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        selected = self.directory if self.folder else self.filepath
        paths = with_added_path(get_catalog_paths(context), bpy.path.abspath(selected))
        if paths is None:
            self.report({'INFO'}, 'Catalog path is empty, relative or already registered')
            return {'CANCELLED'}
        set_catalog_paths(context, paths)
        return {'FINISHED'}


class DSC_OT_catalog_path_remove(bpy.types.Operator):
    bl_idname = 'dsc.catalog_path_remove'
    bl_label = 'Remove catalog'
    bl_description = 'Unregister this catalog file or folder'
    bl_options = {'INTERNAL'}

    index: bpy.props.IntProperty(options={'HIDDEN'})

    def execute(self, context):
        paths = get_catalog_paths(context)
        if not 0 <= self.index < len(paths):
            return {'CANCELLED'}
        del paths[self.index]
        set_catalog_paths(context, paths)
        return {'FINISHED'}


class DSC_OT_popup_entity_catalog(bpy.types.Operator):
    bl_idname = 'dsc.popup_entity_catalog'
    bl_label = 'From catalog'
    bl_description = 'Place a vehicle or pedestrian from an OpenSCENARIO catalog'

    filter_text: bpy.props.StringProperty(
        name='Search', description='Filter entries by name, category or catalog',
        options={'TEXTEDIT_UPDATE', 'SKIP_SAVE'})

    def execute(self, context):
        del context
        return {'FINISHED'}

    def invoke(self, context, event):
        del event
        self.results = _catalog_cache.load(get_catalog_paths(context))
        return context.window_manager.invoke_popup(self, width=600)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, 'filter_text', text='', icon='VIEWZOOM')
        results = getattr(self, 'results', None)
        if results is None:
            # draw without invoke, e.g. on redo
            results = self.results = _catalog_cache.load(get_catalog_paths(context))
        if not results:
            box = layout.box()
            box.label(text='No catalogs registered.', icon='INFO')
            box.operator('dsc.esmini_open_preferences',
                         text='Add catalogs in the add-on preferences',
                         icon='PREFERENCES')
            return
        for result in results:
            self._draw_result(layout.box(), result)

    def _draw_result(self, box, result):
        if result.catalog is None:
            box.label(text=result.path.name, icon='ERROR')
            box.label(text=result.error)
            return
        catalog = result.catalog
        box.label(text=f'{catalog.name} ({catalog.path.name})', icon='ASSET_MANAGER')
        entries = xosc_catalog.filter_entries(catalog.entries, self.filter_text)
        if not entries:
            box.label(text='No matching entries')
        for entry in entries:
            self._draw_entry(box.row(align=True), entry)
        for name, reason in catalog.skipped:
            box.label(text=f'Skipped {name}: {reason}', icon='INFO')

    @staticmethod
    def _draw_entry(row, entry):
        split = row.split(factor=0.45)
        split.label(text=entry.name, icon=ENTRY_ICONS[entry.kind])
        split = split.split(factor=0.3)
        split.label(text=entry.category)
        split = split.split(factor=0.65)
        split.label(text=format_dimensions(entry))
        operator = split.operator('dsc.popup_entity_properties', text='Place')
        operator.entity_type = entry.kind
        operator.entity_subtype = 'catalog'
        operator.catalog_path = str(entry.catalog_path)
        operator.catalog_entry = entry.name
