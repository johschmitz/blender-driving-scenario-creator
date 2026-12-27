from http.client import HTTPException
from pathlib import Path
import tempfile

import bpy
from bpy.props import BoolProperty, StringProperty
import numpy as np

from . import osm_import
from .osm_import import REFERENCE_KEY


def link_reference_mesh(collection, name, vertices, edges, faces, bounds, attribution=None):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, edges, faces)
    obj = bpy.data.objects.new(name, mesh)
    obj[REFERENCE_KEY] = True
    obj['osm_bbox'] = bounds
    if attribution is None:
        obj['osm_attribution'] = '\u00a9 OpenStreetMap contributors | https://www.openstreetmap.org/copyright'
    else:
        obj['satellite_attribution'] = attribution
    collection.objects.link(obj)
    return obj


def build_satellite_image(tile_spec, tiles):
    x0, x1 = tile_spec['x0'], tile_spec['x1']
    y0, y1 = tile_spec['y0'], tile_spec['y1']
    cols = x1 - x0 + 1
    rows = y1 - y0 + 1

    canvas = None
    tile_w = tile_h = 0
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        for ty in range(y0, y1 + 1):
            for tx in range(x0, x1 + 1):
                tile_file = tmp_path / f'{tx}_{ty}.img'
                tile_file.write_bytes(tiles[(tx, ty)])
                tile_img = bpy.data.images.load(str(tile_file), check_existing=False)
                try:
                    w, h = tile_img.size
                    if w <= 0 or h <= 0:
                        raise ValueError(f'Failed to decode satellite tile {tx}/{ty}.')
                    if canvas is None:
                        tile_w, tile_h = w, h
                        canvas = np.zeros((rows * tile_h, cols * tile_w, 4), dtype=np.float32)
                    elif (w, h) != (tile_w, tile_h):
                        raise ValueError('Satellite tiles returned inconsistent dimensions.')
                    buf = np.empty(w * h * 4, dtype=np.float32)
                    tile_img.pixels.foreach_get(buf)
                    tile_arr = buf.reshape((h, w, 4))
                finally:
                    bpy.data.images.remove(tile_img)
                row_from_bottom = (rows - 1) - (ty - y0)
                col = tx - x0
                y_start = row_from_bottom * tile_h
                x_start = col * tile_w
                canvas[y_start:y_start + tile_h, x_start:x_start + tile_w] = tile_arr

    (px0, px1, bot_py0, bot_py1), mercator_bounds = osm_import.crop_pixel_bounds(
        tile_spec, tile_w, tile_h)
    cropped = np.ascontiguousarray(canvas[bot_py0:bot_py1, px0:px1])
    crop_h, crop_w = cropped.shape[:2]

    image = bpy.data.images.new('OSM Satellite', width=crop_w, height=crop_h, alpha=False)
    image.pixels.foreach_set(cropped.ravel())
    image.pack()
    return image, mercator_bounds


def link_satellite_mesh(collection, image, vertices, faces, uvs, bounds):
    obj = link_reference_mesh(
        collection, 'OSM Satellite', vertices, [], faces, bounds,
        attribution=osm_import.SATELLITE_ATTRIBUTION)
    mesh = obj.data
    uv_layer = mesh.uv_layers.new(name='UVMap')
    for loop in mesh.loops:
        uv_layer.data[loop.index].uv = uvs[loop.vertex_index]

    material = bpy.data.materials.new(name='OSM Satellite')
    if material.node_tree is None:
        material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    bsdf = next(node for node in nodes if node.type == 'BSDF_PRINCIPLED')
    tex_node = nodes.new('ShaderNodeTexImage')
    tex_node.image = image
    tex_node.extension = 'EXTEND'
    nodes.active = tex_node
    links.new(tex_node.outputs['Color'], bsdf.inputs['Base Color'])
    if 'Roughness' in bsdf.inputs:
        bsdf.inputs['Roughness'].default_value = 1.0
    mesh.materials.append(material)
    return obj

def scene_has_sun_light(scene):
    return any(
        obj.type == 'LIGHT' and obj.data is not None and obj.data.type == 'SUN'
        for obj in scene.objects
    )


def ensure_sun_light(scene):
    if scene_has_sun_light(scene):
        return None
    light_data = bpy.data.lights.new(name='Sun', type='SUN')
    light_data.energy = 3.0
    light_obj = bpy.data.objects.new(name='Sun', object_data=light_data)
    light_obj.location = (0.0, 0.0, 50.0)
    light_obj.rotation_euler = (0.0, 0.0, 0.0)
    target_collection = scene.collection.children.get('Collection')
    if target_collection is None:
        target_collection = bpy.data.collections.new('Collection')
        scene.collection.children.link(target_collection)
    target_collection.objects.link(light_obj)
    return light_obj


def set_viewport_shading_rendered(context):
    space = getattr(context, 'space_data', None)
    if space is not None and space.type == 'VIEW_3D':
        space.shading.type = 'RENDERED'
        return True
    screen = getattr(context, 'screen', None)
    if screen is None:
        return False
    updated = False
    for area in screen.areas:
        if area.type == 'VIEW_3D' and area.spaces.active is not None:
            area.spaces.active.shading.type = 'RENDERED'
            updated = True
    return updated


class DSC_OT_import_osm(bpy.types.Operator):
    bl_idname = 'dsc.import_osm'
    bl_label = 'Download OpenStreetMap data'
    bl_description = 'Download georeferenced satellite imagery, OSM buildings, and OSM road centerlines'
    bl_options = {'REGISTER', 'UNDO'}

    south: StringProperty(
        name='South',
        description='Minimum latitude in decimal degrees',
        default='48.17355',
    )
    west: StringProperty(
        name='West',
        description='Minimum longitude in decimal degrees',
        default='11.5887',
    )
    north: StringProperty(
        name='North',
        description='Maximum latitude in decimal degrees',
        default='48.1800',
    )
    east: StringProperty(
        name='East',
        description='Maximum longitude in decimal degrees',
        default='11.5977',
    )
    import_satellite: BoolProperty(
        name='Satellite imagery',
        description='Download georeferenced satellite imagery plane',
        default=True,
    )
    import_buildings: BoolProperty(
        name='Buildings (2.5D)',
        description='Download OSM building footprints extruded to 2.5D',
        default=True,
    )
    import_roads: BoolProperty(
        name='Roads (vector)',
        description='Download OSM highway centerlines as wire edges',
        default=False,
    )
    add_sun: BoolProperty(
        name='Add sun light',
        description='Add a sun light source if the scene does not already have one',
        default=True,
    )

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=480)

    def draw(self, context):
        self.layout.operator('wm.url_open', text='Get bounding box values', icon='URL').url = (
            'https://www.openstreetmap.org/export')
        self.layout.label(text='Geodetic bounding box (WGS84, decimal degrees)')
        grid = self.layout.grid_flow(row_major=True, columns=3, even_columns=True, even_rows=True)
        for bound in (None, 'north', None, 'west', None, 'east', None, 'south', None):
            cell = grid.column(align=True)
            if bound is None:
                cell.label(text='')
            else:
                cell.label(text=bound.capitalize())
                cell.prop(self, bound, text='')
        box = self.layout.box()
        box.label(text='Data layers')
        row = box.row(align=True)
        row.prop(self, 'import_satellite')
        row.prop(self, 'import_buildings')
        row.prop(self, 'import_roads')
        box.prop(self, 'add_sun')

    def execute(self, context):
        scene = context.scene
        if not (self.import_satellite or self.import_buildings or self.import_roads):
            self.report({'ERROR'}, 'Select at least one data layer to download.')
            return {'CANCELLED'}
        try:
            bounds = osm_import.parse_bounds((self.south, self.west, self.north, self.east))
            georeference = scene.get(osm_import.GEOREFERENCE_KEY) or osm_import.local_georeference(bounds)
            transformer = osm_import.make_transformer(georeference)
            mercator_transformer = (
                osm_import.make_mercator_transformer(georeference) if self.import_satellite else None
            )
        except ImportError:
            self.report({'ERROR'}, 'OSM import requires pyproj in Blender Python.')
            return {'CANCELLED'}
        except (ValueError, RuntimeError) as error:
            self.report({'ERROR'}, f'Invalid OSM bounds or projection: {error}')
            return {'CANCELLED'}

        road_vertices, road_edges = [], []
        building_vertices, building_faces, building_count = [], [], 0
        satellite_tiles = None
        if context.window:
            context.window.cursor_set('WAIT')
        try:
            if self.import_roads or self.import_buildings:
                elements = osm_import.download_osm_data(
                    bounds,
                    include_roads=self.import_roads,
                    include_buildings=self.import_buildings,
                )
                if self.import_roads:
                    road_vertices, road_edges = osm_import.project_highways(elements, transformer)
                if self.import_buildings:
                    building_vertices, building_faces, building_count = osm_import.project_buildings(
                        elements, transformer)
            if self.import_satellite:
                satellite_tiles = osm_import.download_satellite_tiles(bounds)
        except ImportError:
            self.report({'ERROR'}, 'OSM downloads require truststore in Blender Python.')
            return {'CANCELLED'}
        except (OSError, HTTPException, ValueError, RuntimeError, KeyError, TypeError) as error:
            self.report({'ERROR'}, f'OSM import failed: {error}')
            return {'CANCELLED'}
        finally:
            if context.window:
                context.window.cursor_set('DEFAULT')

        if not road_edges and not building_faces and satellite_tiles is None:
            self.report({'WARNING'}, 'No OSM road or building geometry found in the bounding box.')
            return {'CANCELLED'}

        satellite_image = None
        satellite_mesh_data = None
        if satellite_tiles is not None:
            try:
                tile_spec, tiles = satellite_tiles
                satellite_image, mercator_bounds = build_satellite_image(tile_spec, tiles)
                cols = tile_spec['x1'] - tile_spec['x0'] + 1
                rows = tile_spec['y1'] - tile_spec['y0'] + 1
                satellite_mesh_data = osm_import.project_satellite_grid(
                    mercator_bounds, mercator_transformer, cols, rows)
            except (OSError, ValueError, RuntimeError) as error:
                self.report({'ERROR'}, f'Satellite image processing failed: {error}')
                return {'CANCELLED'}

        collection = next((child for child in scene.collection.children if child.get(REFERENCE_KEY)), None)
        if collection is None:
            collection = bpy.data.collections.new('OSM Reference')
            collection[REFERENCE_KEY] = True
            scene.collection.children.link(collection)

        imported_parts = []
        if satellite_image is not None and satellite_mesh_data is not None:
            sat_vertices, sat_faces, sat_uvs = satellite_mesh_data
            link_satellite_mesh(collection, satellite_image, sat_vertices, sat_faces, sat_uvs, bounds)
            imported_parts.append(f'satellite imagery ({satellite_image.size[0]}x{satellite_image.size[1]} px)')
        if building_faces:
            link_reference_mesh(collection, 'OSM Buildings', building_vertices, [], building_faces, bounds)
            imported_parts.append(f'{building_count} buildings')
        if road_edges:
            roads = link_reference_mesh(collection, 'OSM Roads', road_vertices, road_edges, [], bounds)
            roads.display_type = 'WIRE'
            imported_parts.append(f'{len(road_edges)} road segments')
        if self.add_sun and ensure_sun_light(scene) is not None:
            imported_parts.append('sun light')

        set_viewport_shading_rendered(context)
        scene[osm_import.GEOREFERENCE_KEY] = georeference
        self.report({'INFO'}, f'Imported {", ".join(imported_parts)}.')
        return {'FINISHED'}