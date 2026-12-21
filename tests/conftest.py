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

import pytest

try:
    import bpy
except ImportError:  # pure tests can run without Blender
    bpy = None


if bpy is not None:
    import addon

    @pytest.fixture
    def catalog_scene(tmp_path, monkeypatch):
        '''Fresh scene with the addon registered and its config isolated.'''
        monkeypatch.setattr(addon, '_get_config_file_path', lambda: tmp_path / 'config.json')
        addon.register()
        collections_before = set(bpy.data.collections)
        previous = bpy.context.window.scene
        scene = bpy.data.scenes.new('Catalog entity test')
        bpy.context.window.scene = scene
        yield scene
        bpy.context.window.scene = previous
        # The addon finds its collections by name, so remove the ones this test
        # created together with their objects (including model libraries).
        for collection in set(bpy.data.collections) - collections_before:
            for obj in list(collection.objects):
                bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.collections.remove(collection)
        for obj in list(scene.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.scenes.remove(scene)
        addon.unregister()
