# SPDX-License-Identifier: GPL-3.0-or-later
# For the GPLv3 output exception, see LICENSE.md in the project or release.
"""ASAM OpenMATERIAL 3D 1.1.0 export adapters.

Authoring objects are never reparented or split. Evaluated meshes are copied into
an isolated, temporary collection; all resources are released even on failure.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from math import pi
from pathlib import Path
import struct
import uuid

import bpy
import bmesh
from mathutils import Matrix, Vector

from .xosc_catalog import CATALOG_ENTITY_SUBTYPE

VERSION = '1.1.0'
# Built-in model attribution: author from entity source history and addon bl_info.
# No model-specific copyright year is stated in those sources.
BUILTIN_ENTITY_AUTHOR = 'Johannes Schmitz'
BUILTIN_ENTITY_COPYRIGHT = 'Copyright (C) Johannes Schmitz'
SCHEMA = ('https://raw.githubusercontent.com/asam-ev/OpenMATERIAL-3D/'
          'refs/tags/v1.1.0/schemas/asset_schema.json')
ENVIRONMENT_PARENTS = {
    'Grp_Terrain': 'Grp_Root',
    'Grp_Environment_Objects': 'Grp_Root',
    'Grp_Buildings': 'Grp_Environment_Objects',
    'Grp_Vegetation': 'Grp_Environment_Objects',
    'Grp_Road_Network': 'Grp_Root',
    'Grp_Drivable_Area': 'Grp_Road_Network',
    'Grp_Sidewalks': 'Grp_Road_Network',
    'Grp_Road_Marks': 'Grp_Road_Network',
    'Grp_Road_Objects': 'Grp_Road_Network',
    'Grp_Signals': 'Grp_Road_Network',
}
CLASSIFICATIONS = set(ENVIRONMENT_PARENTS) - {'Grp_Road_Network'}
VEHICLE_CATEGORIES = {'car': 'car', 'van': 'van', 'bus': 'bus',
                      'heavyTruck': 'truck', 'semiTrailer': 'semitrailer',
                      'motorcycle': 'motorbike', 'bicycle': 'bicycle'}
GEOMETRY_TYPES = {'MESH', 'CURVE', 'SURFACE', 'FONT', 'META'}


class ExportError(ValueError):
    pass


def builtin_entity_license():
    from . import bl_info

    version = '.'.join(map(str, bl_info['version']))
    return (
        f'https://github.com/johschmitz/blender-driving-scenario-creator/blob/v{version}/'
        'LICENSE.md#additional-permission-for-procedurally-generated-output-gplv3-section-7'
    )


def entity_roots(scene):
    return [o for o in scene.objects if o.get('dsc_type') == 'entity'
            and o.parent is None]


def environment_objects(scene):
    excluded = set()
    for obj in scene.objects:
        if obj.get('dsc_category') == 'OpenSCENARIO':
            excluded.add(obj)
            excluded.update(obj.children_recursive)
    return [o for o in scene.objects if o not in excluded
            and (o.type in GEOMETRY_TYPES or o.instance_type == 'COLLECTION')]


def collection_classifications(scene):
    """Collect categories from every membership and collection ancestor."""
    result = {}

    def visit(collection, inherited):
        categories = inherited | ({collection.name} if collection.name in CLASSIFICATIONS else set())
        for obj in collection.objects:
            if categories:
                result.setdefault(obj.name, set()).update(categories)
        for child in collection.children:
            visit(child, categories)

    visit(scene.collection, set())
    return result


def is_ancestor(parent, child):
    while child in ENVIRONMENT_PARENTS:
        child = ENVIRONMENT_PARENTS[child]
        if child == parent:
            return True
    return False


def classifications(scene):
    memberships = collection_classifications(scene)
    result, errors = {}, []
    for obj in environment_objects(scene):
        if obj.instance_type == 'COLLECTION':
            errors.append(f'{obj.name}: collection instance; make instances real before export')
            continue
        if obj.get('dsc_category') == 'OpenDRIVE':
            kind = obj.get('dsc_type', '')
            if kind.startswith('road_') or kind in {'junction_area', 'junction_connecting_road'}:
                result[obj.name] = 'INTERNAL'
                continue
        categories = memberships.get(obj.name, set())
        categories = {c for c in categories
                      if not any(is_ancestor(c, other) for other in categories)}
        if not categories:
            errors.append(f'{obj.name}: missing classification')
        elif len(categories) > 1:
            errors.append(f'{obj.name}: conflicting classifications: {", ".join(sorted(categories))}')
        else:
            result[obj.name] = next(iter(categories))
    for obj in entity_roots(scene):
        if obj.get('entity_subtype') == CATALOG_ENTITY_SUBTYPE:
            # Catalog entities reference their existing asset; nothing to export.
            continue
        if '/' in obj.name or '\\' in obj.name:
            errors.append(f'{obj.name}: entity name must not contain path separators')
        kind, subtype = obj.get('entity_type'), obj.get('entity_subtype')
        if not ((kind == 'vehicle' and subtype in VEHICLE_CATEGORIES)
                or (kind == 'pedestrian' and subtype in {'adult', 'child', 'pedestrian'})):
            errors.append(f'{obj.name}: unsupported entity; only built-in vehicles and pedestrians are supported')
    if errors:
        raise ExportError('OpenMATERIAL export needs attention:\n' + '\n'.join(sorted(errors)))
    return result


def material_name(mesh, polygon):
    index = polygon.material_index
    return mesh.materials[index].name if index < len(mesh.materials) and mesh.materials[index] else ''


def environment_group(obj, material):
    kind = obj.get('road_object_type')
    if kind in {'stencil', 'stop_line', 'parking_spots'}:
        return 'Grp_Road_Marks'
    if obj.get('dsc_type') == 'road_object':
        if material.startswith('sign_plate_'):
            return f'Grp_Sign_{obj["id_odr"]}'
        if material in {'traffic_light_red', 'traffic_light_yellow', 'traffic_light_green'}:
            return f'Grp_Traffic_Light_{obj["id_odr"]}/Grp_Bulb_' + str(
                {'traffic_light_green': 0, 'traffic_light_yellow': 1, 'traffic_light_red': 2}[material])
        return 'Grp_Road_Objects'
    return {'road_mark_white': 'Grp_Road_Marks', 'road_mark_yellow': 'Grp_Road_Marks',
            'road_walking': 'Grp_Sidewalks', 'road_curb': 'Grp_Sidewalks',
            'grass': 'Grp_Terrain', 'guard_rail_metal': 'Grp_Road_Objects'}.get(
                material, 'Grp_Drivable_Area')


def bounds(objects):
    points = [obj.matrix_world @ v.co for obj in objects if obj.type == 'MESH'
              for v in obj.data.vertices]
    if not points:
        raise ExportError('Asset has no exportable mesh geometry')
    return {axis: [min(p[i] for p in points), max(p[i] for p in points)]
            for i, axis in enumerate('xyz')}


class Asset:
    def __init__(self, context):
        self.context = context
        self.collection = bpy.data.collections.new('__DSC_OpenMATERIAL_export')
        context.scene.collection.children.link(self.collection)
        self.objects, self.meshes, self.armatures = [], [], []
        self.names = {}
        self.root = self.node('Grp_Root')
        self.axles = []
        self.offset = Vector((0, 0, 0))

    def node(self, name, parent=None, location=(0, 0, 0), data=None):
        # Blender names are global. Export names are restored in the glTF JSON,
        # without temporarily renaming any user objects.
        obj = bpy.data.objects.new('__XOM_' + name, data)
        self.objects.append(obj)
        self.names[obj.name] = name
        self.collection.objects.link(obj)
        obj.parent = parent
        obj.location = location
        return obj

    def evaluated_mesh(self, source, matrix):
        evaluated = source.evaluated_get(self.context.evaluated_depsgraph_get())
        mesh = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True,
                                               depsgraph=self.context.evaluated_depsgraph_get())
        self.meshes.append(mesh)
        mesh.transform(matrix)
        return mesh

    def split(self, mesh, classify, parent_for, name):
        groups = {}
        for poly in mesh.polygons:
            groups.setdefault(classify(poly), []).append(poly.index)
        result = []
        for group, indices in groups.items():
            part = mesh.copy()
            self.meshes.append(part)
            bm = bmesh.new()
            try:
                bm.from_mesh(part)
                bm.faces.ensure_lookup_table()
                keep = set(indices)
                bmesh.ops.delete(bm, geom=[f for f in bm.faces if f.index not in keep], context='FACES')
                bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context='VERTS')
                bm.to_mesh(part)
            finally:
                bm.free()
            part.update()
            parent = parent_for(group, part)
            obj = self.node(f'{name}_{group}', parent, data=part)
            # Part coordinates were baked into asset space; express relative to parent.
            self.context.view_layer.update()
            obj.matrix_world = Matrix.Identity(4)
            result.append(obj)
        return result

    def environment(self, sources, categories):
        groups = {'Grp_Root': self.root}
        for name, parent in ENVIRONMENT_PARENTS.items():
            groups[name] = self.node(name, groups[parent])
        for source in sources:
            mesh = self.evaluated_mesh(source, source.matrix_world)
            if not mesh.polygons:
                continue
            category = categories[source.name]

            # Signal frames use the center of the face and its outward normal.
            # Built-in signal fronts point along local -X, poles sit behind them.
            if category == 'INTERNAL':
                signal_vertices = {}
                for polygon in mesh.polygons:
                    group = environment_group(source, material_name(mesh, polygon)).split('/')[0]
                    if group.startswith(('Grp_Sign_', 'Grp_Traffic_Light_')):
                        signal_vertices.setdefault(group, set()).update(polygon.vertices)
                for group, indices in signal_vertices.items():
                    local = [source.matrix_world.inverted() @ mesh.vertices[i].co for i in indices]
                    center = Vector((min(v.x for v in local),
                                     (min(v.y for v in local) + max(v.y for v in local)) / 2,
                                     (min(v.z for v in local) + max(v.z for v in local)) / 2))
                    node = self.node(group, groups['Grp_Signals'])
                    node.matrix_world = (source.matrix_world @ Matrix.Translation(center)
                                         @ Matrix.Rotation(pi, 4, 'Z'))
                    groups[group] = node

            def parent_for(group, part):
                if '/' in group:
                    signal, bulb = group.split('/')
                    if group not in groups:
                        center = sum((v.co for v in part.vertices), Vector()) / len(part.vertices)
                        node = self.node(bulb, groups[signal])
                        self.context.view_layer.update()
                        node.matrix_world = Matrix.Translation(center) @ groups[signal].matrix_world.to_quaternion().to_matrix().to_4x4()
                        groups[group] = node
                return groups[group]

            self.split(mesh, lambda p: environment_group(source, material_name(mesh, p))
                       if category == 'INTERNAL' else category, parent_for, source.name)

    def entity(self, source):
        # Strip authored placement but retain scale and evaluated deformation.
        _, rotation, _ = source.matrix_world.decompose()
        placement = Matrix.Translation(source.matrix_world.translation) @ rotation.to_matrix().to_4x4()
        inverse = placement.inverted()
        parts = []
        for obj in [source, *source.children_recursive]:
            if obj.type == 'MESH':
                parts.append((obj, self.evaluated_mesh(obj, inverse @ obj.matrix_world)))
        points = [v.co for _, mesh in parts for v in mesh.vertices]
        if not points:
            raise ExportError(f'{source.name}: entity has no geometry')
        self.offset = Vector(((min(v.x for v in points) + max(v.x for v in points)) / 2,
                              (min(v.y for v in points) + max(v.y for v in points)) / 2,
                              min(v.z for v in points)))
        for _, mesh in parts:
            mesh.transform(Matrix.Translation(-self.offset))
        if source['entity_type'] == 'vehicle':
            self.vehicle(source, parts)
        else:
            self.human(source, parts)

    def vehicle(self, source, parts):
        exterior = self.node('Grp_Exterior', self.root)
        static = self.node('Grp_Exterior_Static', exterior)
        dynamic = self.node('Grp_Exterior_Dynamic', exterior)
        wheels = [(obj, mesh) for obj, mesh in parts if obj.name.startswith('wheel_')]
        if not wheels:
            raise ExportError(f'{source.name}: built-in vehicle wheel geometry is missing; recreate the entity')
        centers = {obj.name: sum((v.co for v in mesh.vertices), Vector()) / len(mesh.vertices)
                   for obj, mesh in wheels}
        axle_x = sorted({round(p.x, 4) for p in centers.values()}, reverse=True)
        for axle_index, x in enumerate(axle_x):
            row = sorted([(obj, mesh) for obj, mesh in wheels
                          if round(centers[obj.name].x, 4) == x], key=lambda item: centers[item[0].name].y)
            radius = max(v.co.z for _, mesh in row for v in mesh.vertices) - min(v.co.z for _, mesh in row for v in mesh.vertices)
            self.axles.append({'maxSteering': 0.523599 if axle_index == 0 else 0.0,
                               'wheelDiameter': radius,
                               'trackWidth': centers[row[-1][0].name].y - centers[row[0][0].name].y,
                               'positionX': x, 'positionZ': centers[row[0][0].name].z})
            for wheel_index, (obj, mesh) in enumerate(row):
                suffix = f'{axle_index}_{wheel_index}'
                center = centers[obj.name]
                wheel = self.node('Grp_Wheel_' + suffix, dynamic, center)
                self.node('Grp_Wheel_Steering_' + suffix, wheel)
                rotating = self.node('Grp_Wheel_Steering_Rotating_' + suffix, wheel)
                mesh.transform(Matrix.Translation(-center))
                self.node('Wheel_' + suffix, rotating, data=mesh)
        # DSC places entities at their reference rear axle (the first tandem
        # axle for trailers), which need not be the rearmost physical axle.
        self.rear_axle = min(self.axles,
                             key=lambda a: abs(a['positionX'] + self.offset.x))
        rear = self.rear_axle
        self.node('Grp_Rear_Axle_Center', dynamic, (rear['positionX'], 0, rear['positionZ']))
        light_nodes = {}
        for obj, mesh in parts:
            if obj.name in centers:
                continue

            def classify(poly):
                material = material_name(mesh, poly)
                if material in {'entity_detail_headlight', 'entity_detail_taillight', 'entity_detail_indicator'}:
                    side = 'Left' if poly.center.y >= 0 else 'Right'
                    kind = {'entity_detail_headlight': 'Low_Beam', 'entity_detail_taillight': 'Tail',
                            'entity_detail_indicator': 'Indicator'}[material]
                    index = 1 if kind == 'Indicator' and poly.center.x < 0 else 0
                    return f'Grp_Light_{kind}_{side}_{index}'
                return 'Grp_Exterior_Static'

            def parent_for(group, part):
                if group == 'Grp_Exterior_Static':
                    return static
                if group not in light_nodes:
                    center = sum((v.co for v in part.vertices), Vector()) / len(part.vertices)
                    light_nodes[group] = self.node(group, dynamic, center)
                    if '_Tail_' in group or ('_Indicator_' in group and center.x < 0):
                        light_nodes[group].rotation_euler.z = pi
                return light_nodes[group]

            self.split(mesh, classify, parent_for, obj.name)

    def human(self, source, parts):
        """Rig the included low-poly adult/child, with export-only skin weights."""
        armature_data = bpy.data.armatures.new('__XOM_human')
        self.armatures.append(armature_data)
        armature = self.node('Armature', self.root, data=armature_data)
        self.context.view_layer.objects.active = armature
        armature.select_set(True)
        scale = (0.72 if source.get('entity_subtype') == 'child' else 1.0)
        scale_vector = source.matrix_world.to_scale() * scale
        skeleton = [('Root', None, (0, 0, 0), (0, .1, 0)),
                    ('Hip', 'Root', (0, 0, .85), (0, 0, .95)),
                    ('Lower_Spine', 'Hip', (0, 0, .95), (0, 0, 1.2)),
                    ('Upper_Spine', 'Lower_Spine', (0, 0, 1.2), (0, 0, 1.45)),
                    ('Neck', 'Upper_Spine', (0, 0, 1.45), (0, 0, 1.55)),
                    ('Head', 'Neck', (0, 0, 1.55), (0, 0, 1.77))]
        for side, sign in [('Left', 1), ('Right', -1)]:
            def point(x, y, z):
                return (x, y * sign, z)
            for name, parent, head, tail in [
                ('Eye', 'Head', point(.102, .04, 1.667), point(.13, .04, 1.667)),
                ('Shoulder', 'Lower_Spine', point(0, .08, 1.40), point(0, .25, 1.40)),
                ('Upper_Arm', 'Shoulder', point(0, .25, 1.40), point(0, .28, 1.12)),
                ('Lower_Arm', 'Upper_Arm', point(0, .28, 1.12), point(0, .28, .82)),
                ('Hand', 'Lower_Arm', point(0, .28, .82), point(0, .28, .74)),
                ('Full_Fingers', 'Hand', point(0, .28, .74), point(0, .28, .70)),
                ('Full_Thumb', 'Hand', point(.02, .25, .78), point(.02, .25, .72)),
                ('Upper_Leg', 'Hip', point(0, .085, .85), point(0, .085, .43)),
                ('Lower_Leg', 'Upper_Leg', point(0, .085, .43), point(0, .085, .045)),
                ('Foot', 'Lower_Leg', point(0, .085, .045), point(.12, .085, .022)),
                ('Full_Toes', 'Foot', point(.12, .085, .022), point(.20, .085, .022))]:
                parent_name = parent if parent in {'Head', 'Lower_Spine', 'Hip'} else parent + '_' + side
                skeleton.append((name + '_' + side, parent_name, head, tail))
        bpy.ops.object.mode_set(mode='EDIT')
        try:
            for name, parent, head, tail in skeleton:
                bone = armature_data.edit_bones.new(name)
                bone.head = Vector(head) * scale_vector - self.offset
                bone.tail = Vector(tail) * scale_vector - self.offset
                if parent:
                    bone.parent = armature_data.edit_bones[parent]
                # Blender bones point along local Y; align_roll aligns local Z.
                forward = Vector((0, 0, 1)) if name.startswith(('Eye_', 'Foot_', 'Full_Toes_')) else Vector((1, 0, 0))
                bone.align_roll(forward.cross(bone.tail - bone.head))
        finally:
            bpy.ops.object.mode_set(mode='OBJECT')
        for obj, mesh in parts:
            bm = bmesh.new()
            try:
                bm.from_mesh(mesh)
                for height in (.43, 1.12):
                    bmesh.ops.bisect_plane(
                        bm, geom=list(bm.verts) + list(bm.edges) + list(bm.faces),
                        dist=1e-6, plane_co=(0, 0, height * scale_vector.z - self.offset.z),
                        plane_no=(0, 0, 1), clear_inner=False, clear_outer=False)
                bm.to_mesh(mesh)
            finally:
                bm.free()
            mesh.update()

            def classify(poly):
                name = material_name(mesh, poly)
                if 'pedestrian_hair' in name:
                    return 'Hair'
                if 'pedestrian_skin' in name or 'pedestrian_eyes' in name:
                    return 'Body'
                return 'Clothing'
            meshes = self.split(mesh, classify, lambda group, part: armature, obj.name)
            for part in meshes:
                group = classify(part.data.polygons[0])
                self.names[part.name] = group + '_' + obj.name
                vertex_groups = {name: part.vertex_groups.new(name=name) for name, *_ in skeleton}
                for vertex in part.data.vertices:
                    p = Vector((vertex.co[i] + self.offset[i]) / scale_vector[i] for i in range(3))
                    side = 'Left' if p.y >= 0 else 'Right'
                    if group == 'Body' and 1.65 < p.z < 1.69 and p.x > .09:
                        bone = 'Eye_' + side
                    elif p.z >= 1.55:
                        bone = 'Head'
                    elif p.z >= 1.45:
                        bone = 'Neck'
                    elif abs(p.y) > .235:
                        bone = ('Upper_Arm' if p.z > 1.12 else 'Lower_Arm' if p.z > .82 else 'Hand') + '_' + side
                    elif p.z < .82:
                        bone = ('Foot' if p.z < .05 else 'Lower_Leg' if p.z < .43 else 'Upper_Leg') + '_' + side
                    else:
                        bone = 'Upper_Spine' if p.z > 1.2 else 'Lower_Spine' if p.z > .95 else 'Hip'
                    vertex_groups[bone].add([vertex.index], 1.0, 'REPLACE')
                modifier = part.modifiers.new('OpenMATERIAL skeleton', 'ARMATURE')
                modifier.object = armature

    def metadata(self, name, object_class, options, subtype=None):
        self.context.view_layer.update()
        meshes = [o for o in self.objects if o.type == 'MESH']
        triangle_count = 0
        for obj in meshes:
            obj.data.calc_loop_triangles()
            triangle_count += len(obj.data.loop_triangles)
        if not triangle_count:
            raise ExportError(f'{name}: asset has no triangles')
        resolutions, normal_maps = set(), False
        for obj in meshes:
            for material in obj.data.materials:
                if material and material.node_tree:
                    for node in material.node_tree.nodes:
                        if node.type == 'TEX_IMAGE' and node.image and node.image.size[0]:
                            # Schema describes resolution classes, not exact image dimensions.
                            size = max(node.image.size)
                            resolutions.add('1K' if size <= 1024 else '2K' if size <= 2048 else '4K')
                        if node.type == 'NORMAL_MAP':
                            normal_maps = True
        if object_class == 'environment':
            author = options.openmaterial_author
            copyright_notice = options.openmaterial_copyright
            license_id = options.openmaterial_license
        else:
            author = BUILTIN_ENTITY_AUTHOR
            copyright_notice = BUILTIN_ENTITY_COPYRIGHT
            license_id = builtin_entity_license()
        # Keep identifiers stable for repeat exports from the same source. Moving
        # the blend file (or export directory for an unsaved scene) changes them.
        metadata = {
            'name': name,
            'uuid': str(uuid.uuid5(uuid.NAMESPACE_URL, f'{bpy.data.filepath or options.directory}/{object_class}/{name}')),
            'assetVersion': '1.0.0', 'openMaterial3dVersion': VERSION,
            'copyrights': [copyright_notice],
            'license': license_id, 'authors': [author],
            'modelCreationTool': 'Blender Driving Scenario Creator',
            'creationDate': datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'),
            'assetType': 'object', 'objectClass': object_class, 'animated': False,
            'pbrMaterialWorkflow': 'metallic', 'triangleCount': triangle_count,
            'meshCount': len(meshes), 'textureResolutions': sorted(resolutions) or [''],
            'normalMapFormat': 'OpenGL' if normal_maps else 'none', 'boundingBox': bounds(meshes),
        }
        if object_class == 'vehicle':
            metadata['vehicleClassData'] = {
                'vehicleCategory': VEHICLE_CATEGORIES[subtype],
                'performance': {'maxSpeed': 69, 'maxAcceleration': 10, 'maxDeceleration': 10},
                'axles': {'frontAxle': self.axles[0], 'rearAxle': self.rear_axle,
                          'additionalAxles': [a for a in self.axles[1:] if a is not self.rear_axle]}}
        elif object_class == 'human':
            metadata['humanClassData'] = {'mass': 80}
        return {'$schema': SCHEMA, 'metadata': metadata}

    def export(self, path, options, object_class, subtype=None):
        path = Path(str(path) + '.' + options.mesh_file_type)
        path.parent.mkdir(parents=True, exist_ok=True)
        metadata = self.metadata(path.stem, object_class, options, subtype)
        bpy.ops.object.select_all(action='DESELECT')
        for obj in self.objects:
            obj.select_set(True)
        self.context.view_layer.objects.active = self.root
        # Keep the authored OpenMATERIAL/OpenDRIVE frame: X longitudinal,
        # Y lateral, Z up. Blender's export_yup maps (x, y, z) to (x, z, -y).
        # An additional heading rotation would misalign both OSI overlays and
        # the wheel geometry with the consumer's rotation axes.
        result = bpy.ops.export_scene.gltf(
            filepath=str(path), export_format='GLB' if path.suffix == '.glb' else 'GLTF_SEPARATE',
            use_selection=True, use_active_scene=True, export_yup=True, export_animations=False,
            export_copyright='\n'.join(metadata['metadata']['copyrights']),
            export_skins=True, export_def_bones=False, export_all_influences=False,
            export_cameras=False, export_lights=False, export_extras=False)
        if 'FINISHED' not in result:
            raise ExportError(f'Could not export {path.name}')
        rewrite_gltf(path, self.names, metadata)
        path.with_suffix('.xoma').write_text(json.dumps(metadata, indent=4) + '\n', encoding='utf-8')
        return metadata['metadata']

    def close(self):
        for obj in reversed(self.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        for mesh in self.meshes:
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        for armature in self.armatures:
            if armature.users == 0:
                bpy.data.armatures.remove(armature)
        bpy.data.collections.remove(self.collection)


def rewrite_gltf(path, names, metadata):
    """Restore semantic names and derive counts from the delivered glTF."""
    chunks = []
    if path.suffix == '.glb':
        data = path.read_bytes()
        offset = 12
        while offset < len(data):
            size, kind = struct.unpack_from('<II', data, offset)
            chunks.append((kind, data[offset + 8:offset + 8 + size]))
            offset += 8 + size
        document = json.loads(chunks[0][1])
    else:
        document = json.loads(path.read_text(encoding='utf-8'))
    for node in document.get('nodes', []):
        node['name'] = names.get(node.get('name'), node.get('name', 'Node'))
    metadata['metadata']['meshCount'] = len(document.get('meshes', []))
    metadata['metadata']['triangleCount'] = sum(
        document['accessors'][primitive['indices']]['count'] // 3
        for mesh in document.get('meshes', []) for primitive in mesh['primitives']
        if primitive.get('mode', 4) == 4)
    encoded = json.dumps(document, separators=(',', ':')).encode('utf-8')
    if path.suffix == '.glb':
        encoded += b' ' * (-len(encoded) % 4)
        chunks[0] = (chunks[0][0], encoded)
        body = b''.join(struct.pack('<II', len(payload), kind) + payload for kind, payload in chunks)
        path.write_bytes(struct.pack('<4sII', b'glTF', 2, 12 + len(body)) + body)
    else:
        path.write_bytes(encoded)


@contextmanager
def temporary_asset(context):
    selection = list(context.selected_objects)
    active = context.view_layer.objects.active
    if context.mode != 'OBJECT':
        raise ExportError('Switch to Object Mode before exporting OpenMATERIAL')
    asset = Asset(context)
    try:
        yield asset
    finally:
        asset.close()
        for obj in selection:
            obj.select_set(True)
        context.view_layer.objects.active = active


def export_environment(context, options, categories):
    sources = environment_objects(context.scene)
    if not sources:
        return False
    with temporary_asset(context) as asset:
        asset.environment(sources, categories)
        asset.export(Path(options.directory) / 'models/static_scene/bdsc_export', options, 'environment')
    return True


def export_entity(context, options, source, path):
    with temporary_asset(context) as asset:
        asset.entity(source)
        reference = asset.offset.copy()
        if source['entity_type'] == 'vehicle':
            reference.x += asset.rear_axle['positionX']
        metadata = asset.export(path, options,
                                'vehicle' if source['entity_type'] == 'vehicle' else 'human',
                                source['entity_subtype'])
        # Exporter bookkeeping only: this is not written into the XOMA metadata.
        metadata['_authored_reference_offset'] = tuple(reference)
        return metadata
