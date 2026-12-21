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
Display models for catalog entities. Each glTF file is imported once into a
library collection that is not linked to any scene, so it never reaches the
environment export. Placed entities get their own objects that reuse the
library meshes.
'''

from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix

from . import entity_catalog_geometry, helpers

# Custom properties on library collections: resolved glTF path, its
# modification time to notice changed files, and the model bounds measured
# at import (min xyz, max xyz) so later edits can't shift placements.
LIBRARY_KEY = 'dsc_catalog_model'
LIBRARY_MTIME_KEY = 'dsc_catalog_model_mtime'
LIBRARY_BOUNDS_KEY = 'dsc_catalog_model_bounds'
# Custom property on library objects: world matrix at import, flattened.
IMPORT_MATRIX_KEY = 'dsc_import_matrix'
# dsc_component values of the display objects under an entity root.
VISUAL_ROOT = 'visual_model_root'
VISUAL_PART = 'visual_model'
# Prefix of display part names, so no part is taken for an entity wheel.
VISUAL_PREFIX = 'visual_'


class ModelImportError(Exception):
    '''The display model can't be imported.'''


def add_visual_model(context, root, model_path: Path, entry) -> list:
    '''
        Add the display model under root, aligned to the catalog bounding
        box. Returns the created mesh objects. Raises ModelImportError.
    '''
    parts, (low, high) = _library_parts(context, Path(model_path))
    scale, translation = entity_catalog_geometry.model_alignment(
        low, high, entry.bounding_box, entry.scale_mode)

    # The alignment goes on an empty so a non-uniform ModelToBB scale works
    # with rotated parts (object transforms can't hold shear).
    visual_root = bpy.data.objects.new(f'{VISUAL_PREFIX}{root.name}', None)
    visual_root.empty_display_size = 0.1
    visual_root['dsc_component'] = VISUAL_ROOT
    _attach(context, visual_root, root,
            Matrix.Translation(translation) @ Matrix.Diagonal((*scale, 1.0)))

    objects = []
    for mesh, matrix in parts:
        obj = bpy.data.objects.new(f'{VISUAL_PREFIX}{mesh.name}', mesh)
        obj.show_in_front = True
        obj['dsc_component'] = VISUAL_PART
        _attach(context, obj, visual_root, matrix)
        objects.append(obj)
    return objects


def _attach(context, obj, parent, matrix_local: Matrix) -> None:
    helpers.link_object_openscenario(context, obj, subcategory='entities')
    obj.parent = parent
    obj.matrix_parent_inverse.identity()
    obj.matrix_basis = matrix_local


def _library_parts(context, path: Path):
    '''
        ([(mesh, matrix)], (low, high)) of the model, importing it if the
        library is missing, outdated or has lost its meshes.
    '''
    try:
        key = str(path.resolve())
        modified = path.stat().st_mtime_ns
    except OSError as error:
        raise ModelImportError(f'Could not read {path}: {error}') from error
    library = next((collection for collection in bpy.data.collections
                    if collection.get(LIBRARY_KEY) == key), None)
    if library is not None and not _library_is_usable(library, modified):
        # Keep the old meshes for existing entities, but let the outdated
        # library be freed once nothing uses it.
        library[LIBRARY_KEY] = ''
        library.use_fake_user = False
        library = None
    if library is None:
        library = _import_library(context, path, key, modified)
    bounds = library[LIBRARY_BOUNDS_KEY]
    return _mesh_parts(library), (tuple(bounds[:3]), tuple(bounds[3:]))


def _library_is_usable(library, modified: int) -> bool:
    return (library.get(LIBRARY_MTIME_KEY) == str(modified)
            and library.get(LIBRARY_BOUNDS_KEY) is not None
            and bool(_mesh_parts(library)))


def _mesh_parts(library) -> list:
    parts = []
    for obj in library.objects:
        if obj.type != 'MESH' or obj.data is None:
            continue
        stored = obj.get(IMPORT_MATRIX_KEY)
        matrix = (Matrix([stored[row * 4:row * 4 + 4] for row in range(4)])
                  if stored is not None else obj.matrix_world.copy())
        parts.append((obj.data, matrix))
    return parts


def _model_bounds(parts) -> list[float]:
    '''
        [min x, min y, min z, max x, max y, max z] over all vertices.
    '''
    points = []
    for mesh, matrix in parts:
        coordinates = np.empty(len(mesh.vertices) * 3)
        mesh.vertices.foreach_get('co', coordinates)
        transform = np.array(matrix)
        points.append(coordinates.reshape(-1, 3) @ transform[:3, :3].T + transform[:3, 3])
    points = np.concatenate(points)
    return [*points.min(axis=0).tolist(), *points.max(axis=0).tolist()]


def _run_gltf_import(path: Path) -> set[str]:
    if not hasattr(bpy.types, 'IMPORT_SCENE_OT_gltf'):
        raise ModelImportError(
            f'Could not import {path}: enable the glTF 2.0 format add-on')
    return bpy.ops.import_scene.gltf(filepath=str(path))


def _import_library(context, path: Path, key: str, modified: int):
    selected = list(context.selected_objects)
    active = context.view_layer.objects.active
    scene = context.scene
    frames = (scene.frame_start, scene.frame_end, scene.frame_current)
    before = set(bpy.data.objects)
    try:
        try:
            result = _run_gltf_import(path)
            reason = 'the importer did not finish'
        except ModelImportError:
            raise
        except Exception as error:  # noqa: BLE001 - any importer failure
            result = {'CANCELLED'}
            reason = f'{type(error).__name__}: {error}'
        imported = [obj for obj in bpy.data.objects if obj not in before]
        if 'FINISHED' not in result:
            raise ModelImportError(f'Could not import {path}: {reason}')
        context.view_layer.update()
        for obj in imported:
            obj[IMPORT_MATRIX_KEY] = [value for row in obj.matrix_world for value in row]
        library = _collect_library(path, key, modified, imported)
        if not _mesh_parts(library):
            raise ModelImportError(f'{path} contains no meshes')
        library[LIBRARY_BOUNDS_KEY] = _model_bounds(_mesh_parts(library))
        return library
    except ModelImportError:
        for obj in [obj for obj in bpy.data.objects if obj not in before]:
            bpy.data.objects.remove(obj, do_unlink=True)
        raise
    finally:
        scene.frame_start, scene.frame_end, scene.frame_current = frames
        _restore_selection(context, selected, active)


def _collect_library(path: Path, key: str, modified: int, imported: list):
    library = bpy.data.collections.new(f'DSC catalog model {path.stem}')
    library[LIBRARY_KEY] = key
    library[LIBRARY_MTIME_KEY] = str(modified)
    # Not linked to any scene, so keep it alive with a fake user.
    library.use_fake_user = True
    for obj in imported:
        for collection in list(obj.users_collection):
            collection.objects.unlink(obj)
        library.objects.link(obj)
    return library


def _restore_selection(context, selected, active) -> None:
    for obj in context.selected_objects:
        obj.select_set(False)
    for obj in selected:
        if obj.name in context.view_layer.objects:
            obj.select_set(True)
    if active is not None and active.name in context.view_layer.objects:
        context.view_layer.objects.active = active
