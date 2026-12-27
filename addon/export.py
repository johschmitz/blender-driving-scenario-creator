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
# For the GPLv3 output exception, see LICENSE.md in the project or release.

import bpy
from . import helpers
from . import openmaterial

from scenariogeneration import xosc
from scenariogeneration import xodr

from mathutils import Vector
from math import cos, pi, copysign, isfinite, radians, sin

import pathlib
import subprocess
import json
import xml.etree.ElementTree as ET
from .scenario_nodes import write_node_storyboard
from .entity_connections import (
    add_connections_to_vehicle_catalog,
    order_entities_for_scenario,
)
from . import catalog_export
from . entity_catalog import CATALOG_SUBTYPE
from .osm_import import GEOREFERENCE_KEY, REFERENCE_KEY


def add_entity_initial_actions(init, entity_name, obj, position_world, heading_world):
    """Add the entity's Blender pose and initial movement setup to Init."""
    init.add_init_action(entity_name,
        xosc.TeleportAction(
            xosc.WorldPosition(
                x=position_world.x, y=position_world.y, z=position_world.z,
                h=heading_world)))
    init.add_init_action(entity_name,
        xosc.TeleportAction(
            xosc.RelativeRoadPosition(0, 0, entity_name,
                xosc.Orientation(h=heading_world, p=0, r=0,
                    reference=xosc.ReferenceContext.absolute))))
    init.add_init_action(entity_name,
        xosc.AbsoluteSpeedAction(helpers.kmh_to_ms(obj['speed_initial']),
            xosc.TransitionDynamics(xosc.DynamicsShapes.step,
                                    xosc.DynamicsDimension.time, 1)))
    if obj['speed_initial'] > 0.0:
        init.add_init_action(entity_name,
            xosc.RelativeLaneChangeAction(0, entity_name,
                xosc.TransitionDynamics(xosc.DynamicsShapes.cubic,
                                        xosc.DynamicsDimension.rate, 2.0)))


class DSC_ParkingSpaceObject(xodr.Object):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.marking_corner_pairs = []

    def add_marking(self, corner_start, corner_end, width=0.12):
        self.marking_corner_pairs.append((corner_start, corner_end, width))

    def get_element(self):
        element = super().get_element()
        markings = ET.SubElement(element, 'markings')
        for corner_start, corner_end, width in self.marking_corner_pairs:
            marking = ET.SubElement(markings, 'marking', {
                'width': str(width),
                'color': 'white',
                'zOffset': '0.005',
                'spaceLength': '0.0',
                'lineLength': '1.0',
                'startOffset': '0.0',
                'stopOffset': '0.0',
            })
            ET.SubElement(marking, 'cornerReference', {'id': str(corner_start)})
            ET.SubElement(marking, 'cornerReference', {'id': str(corner_end)})
        ET.SubElement(element, 'parkingSpace', {'access': 'all'})
        return element


def get_parking_spot_layout(road_obj, lane_side, lane_index, lane_inset,
                            first_center_s, spot_length, spot_width,
                            num_spots, spot_angle_degrees):
    total_length = road_obj['geometry_total_length']
    if lane_side == 'right':
        spot_angle_degrees *= -1.0
    spot_angle = radians(spot_angle_degrees)
    cos_angle = cos(spot_angle)
    sin_angle = sin(spot_angle)
    cos_angle_abs = abs(cos_angle)
    sin_angle_abs = abs(sin_angle)
    marking_width = 0.12
    half_station_extent = (
        spot_length * cos_angle_abs + spot_width * sin_angle_abs
        + marking_width * (cos_angle_abs + sin_angle_abs)) / 2.0
    maximum_center_s = total_length - half_station_extent
    if maximum_center_s < half_station_extent:
        return [], spot_angle_degrees
    first_center_s = min(
        maximum_center_s, max(half_station_extent, first_center_s))

    def lane_edges(s):
        s = max(0.0, min(total_length, s))
        widths_start = road_obj['lanes_left_widths_start'] if lane_side == 'left' else road_obj['lanes_right_widths_start']
        widths_end = road_obj['lanes_left_widths_end'] if lane_side == 'left' else road_obj['lanes_right_widths_end']
        widths = helpers._interpolate_lane_widths(widths_start, widths_end, s, total_length)
        lane_offset = helpers.calculate_lane_offset(s, road_obj['lane_offset_coefficients'], total_length)
        width = widths[lane_index]
        if lane_side == 'left':
            inner = lane_offset + sum(widths[:lane_index])
            return inner + lane_inset, inner + width - lane_inset
        inner = lane_offset - sum(widths[:lane_index])
        return inner - lane_inset, inner - width + lane_inset

    def lane_width(s):
        s = max(0.0, min(total_length, s))
        widths_start = road_obj['lanes_left_widths_start'] if lane_side == 'left' else road_obj['lanes_right_widths_start']
        widths_end = road_obj['lanes_left_widths_end'] if lane_side == 'left' else road_obj['lanes_right_widths_end']
        widths = helpers._interpolate_lane_widths(widths_start, widths_end, s, total_length)
        return max(0.0, widths[lane_index] - 2.0 * lane_inset)

    def lane_center(s):
        edges = lane_edges(s)
        return (edges[0] + edges[1]) / 2.0

    if sin_angle_abs <= 1e-8:
        pitch = spot_length
    else:
        pitch = spot_width / sin_angle_abs
    centers = [first_center_s]
    for _ in range(1, num_spots):
        previous_s = centers[-1]
        next_s = previous_s + pitch
        if (lane_width(previous_s) <= 0.0 or next_s > maximum_center_s
                or lane_width(next_s) <= 0.0):
            break
        centers.append(next_s)

    corner_offsets = (
        (-spot_length / 2.0, -spot_width / 2.0),
        (-spot_length / 2.0, spot_width / 2.0),
        (spot_length / 2.0, spot_width / 2.0),
        (spot_length / 2.0, -spot_width / 2.0),
    )
    layout = []
    for spot_s in centers:
        corners = []
        for offset_s, offset_t in corner_offsets:
            corner_s = spot_s + offset_s * cos_angle - offset_t * sin_angle
            corner_t = lane_center(corner_s) + offset_s * sin_angle + offset_t * cos_angle
            corners.append((corner_s, corner_t))
        layout.append((spot_s, lane_center(spot_s), corners))
    return layout, spot_angle_degrees

from scenariogeneration.xosc.position import ClothoidSpline, ClothoidSplineSegment

def register_lane_type_walking():
    """
        The OpenDRIVE lane type "walking" (which replaces the deprecated
        "sidewalk") is not part of the LaneType enumeration of the
        scenariogeneration package (as of version 0.16.5). Register it
        dynamically so that it can be exported with the correct type name.
    """
    if hasattr(xodr.LaneType, 'walking'):
        return xodr.LaneType.walking
    try:
        member = object.__new__(xodr.LaneType)
        member._name_ = 'walking'
        member._value_ = max(m.value for m in xodr.LaneType) + 1
        member.__objclass__ = xodr.LaneType
        # Needs to be inserted into the class dict before the member map since
        # the enum metaclass refuses to overwrite existing members
        type.__setattr__(xodr.LaneType, 'walking', member)
        xodr.LaneType._member_map_['walking'] = member
        xodr.LaneType._value2member_map_[member._value_] = member
        xodr.LaneType._member_names_.append('walking')
        return member
    except Exception as e:
        print('Could not register OpenDRIVE lane type "walking", '
              'falling back to "sidewalk":', e)
        return xodr.LaneType.sidewalk

mapping_lane_type = {
    'driving': xodr.LaneType.driving,
    #'bidirectional': xodr.LaneType.bidirectional,
    #'bus': xodr.LaneType.bus,
    'stop': xodr.LaneType.stop,
    'parking': xodr.LaneType.parking,
    'biking': xodr.LaneType.biking,
    #'restricted': xodr.LaneType.restricted,
    #'roadWorks': xodr.LaneType.roadWorks,
    'border': xodr.LaneType.border,
    'curb': xodr.LaneType.curb,
    #'sidewalk': xodr.LaneType.sidewalk,
    'walking': register_lane_type_walking(),
    'shoulder': xodr.LaneType.shoulder,
    'median': xodr.LaneType.median,
    'entry': xodr.LaneType.entry,
    'exit': xodr.LaneType.exit,
    'onRamp': xodr.LaneType.onRamp,
    'offRamp': xodr.LaneType.offRamp,
    #'connectingRamp': xodr.LaneType.connectingRamp,
    'none': xodr.LaneType.none,
}

mapping_road_mark_type = {
    'none': xodr.RoadMarkType.none,
    'solid': xodr.RoadMarkType.solid,
    'broken': xodr.RoadMarkType.broken,
    'solid_solid': xodr.RoadMarkType.solid_solid,
    #'solid_broken': xodr.RoadMarkType.solid_broken,
    #'broken_solid': xodr.RoadMarkType.broken_solid,
}

mapping_road_mark_weight = {
    'standard': xodr.RoadMarkWeight.standard,
    'bold': xodr.RoadMarkWeight.bold,
}

mapping_road_mark_color = {
    'white': xodr.RoadMarkColor.white,
    'yellow': xodr.RoadMarkColor.yellow,
}


def _resolve_vehicle_category(category_key, *candidate_names):
    for name in candidate_names:
        if hasattr(xosc.VehicleCategory, name):
            return getattr(xosc.VehicleCategory, name)

    # Keep addon load robust across scenariogeneration versions.
    # If a category is missing, fall back to a generic vehicle enum.
    if hasattr(xosc.VehicleCategory, 'car'):
        print("[DSC] VehicleCategory '{}' not available (checked: {}). Falling back to 'car'."
              .format(category_key, ', '.join(candidate_names)))
        return xosc.VehicleCategory.car

    # Last-resort fallback for very old/unknown enum layouts.
    first_attr = next(
        (name for name in dir(xosc.VehicleCategory)
         if not name.startswith('_') and not callable(getattr(xosc.VehicleCategory, name))),
        None)
    if first_attr is not None:
        print("[DSC] VehicleCategory '{}' not available. Falling back to '{}'."
              .format(category_key, first_attr))
        return getattr(xosc.VehicleCategory, first_attr)

    raise AttributeError("VehicleCategory has no usable enum members.")


mapping_vehicle_type = {
    'car': _resolve_vehicle_category('car', 'car'),
    # TODO: Remove the legacy alias once the supported library exposes motorcycle.
    'motorcycle': _resolve_vehicle_category('motorcycle', 'motorcycle', 'motorbike'),
    'bicycle': _resolve_vehicle_category('bicycle', 'bicycle'),
    'bus': _resolve_vehicle_category('bus', 'bus'),
    'heavyTruck': _resolve_vehicle_category('heavyTruck', 'heavyTruck', 'heavy_truck', 'truck'),
    'semiTrailer': _resolve_vehicle_category(
        'semiTrailer', 'semiTrailer', 'semitrailer', 'semi_trailer', 'trailer', 'truck'),
    'van': _resolve_vehicle_category('van', 'van', 'car'),
}

mapping_pedestrian_type = {
    'pedestrian': xosc.PedestrianCategory.pedestrian,
    'adult': xosc.PedestrianCategory.pedestrian,
    'child': xosc.PedestrianCategory.pedestrian,
}

mapping_contact_point = {
    'cp_start_l': xodr.ContactPoint.start,
    'cp_start_r': xodr.ContactPoint.start,
    'cp_end_l': xodr.ContactPoint.end,
    'cp_end_r': xodr.ContactPoint.end,
}

class DSC_OT_export(bpy.types.Operator):
    bl_idname = 'dsc.export_driving_scenario'
    bl_label = 'Export driving scenario'
    bl_description = 'Export driving scenario as OpenDRIVE, OpenSCENARIO and Mesh (e.g. OSGB, FBX, glTF 2.0)'

    directory: bpy.props.StringProperty(
        name='Export directory', description='Target directory for export.')

    mesh_file_type : bpy.props.EnumProperty(
        items=(('fbx', '.fbx', '', 0),
               ('glb', '.glb', '', 1),
               ('gltf', '.gltf', '', 2),
               ('osgb', '.osgb', '', 3),
              ),
        default='osgb',
    )

    copy_entity_models: bpy.props.BoolProperty(
        name='Copy Entity Models to Output', default=True,
        description='Copy referenced catalog entity models into the export folder')
    absolute_entity_model_paths: bpy.props.BoolProperty(
        name='Absolute Entity Model Paths', default=False,
        description='Use absolute paths to external catalog entity models')

    openmaterial_export: bpy.props.BoolProperty(
        name='OpenMATERIAL 3D 1.1.0', default=False,
        description='Export standard asset hierarchies and XOMA metadata (glTF/GLB only)')
    openmaterial_author: bpy.props.StringProperty(
        name='Scene author', default='', description='Author of the exported static scene only')
    openmaterial_copyright: bpy.props.StringProperty(
        name='Scene copyright', default='', description='Copyright notice for the exported static scene only')
    openmaterial_license: bpy.props.StringProperty(
        name='Scene license', default='',
        description='Static scene license: SPDX identifier, license URL or filename')

    @property
    def model_reference_extension(self):
        return 'xoma' if self.openmaterial_export else self.mesh_file_type

    dsc_export_filename = 'bdsc_export'

    @classmethod
    def poll(cls, context):
        return True

    def draw(self, context):
        layout = self.layout
        row = layout.row()
        row.label(text="Mesh file:")
        row.prop(self, "mesh_file_type", expand=True)
        layout.prop(self, 'copy_entity_models')
        if not self.copy_entity_models:
            layout.prop(self, 'absolute_entity_model_paths')
        layout.prop(self, 'openmaterial_export')
        if self.openmaterial_export:
            if self.mesh_file_type not in {'gltf', 'glb'}:
                layout.label(text='Select glTF or GLB for OpenMATERIAL export', icon='ERROR')
            layout.label(text='Static scene metadata')
            layout.prop(self, 'openmaterial_author')
            layout.prop(self, 'openmaterial_copyright')
            layout.prop(self, 'openmaterial_license')
            layout.label(text='Built-in entities retain their original attribution.')

    def execute(self, context):
        selection = list(context.selected_objects)
        active = context.view_layer.objects.active
        try:
            if self.openmaterial_export:
                if self.mesh_file_type not in {'gltf', 'glb'}:
                    raise openmaterial.ExportError('OpenMATERIAL export requires glTF or GLB')
                if context.mode != 'OBJECT':
                    raise openmaterial.ExportError('Switch to Object Mode before exporting OpenMATERIAL')
                self._openmaterial_categories = openmaterial.classifications(context.scene)
                self._openmaterial_reference_offsets = {}
            if self.export_entity_models(context) is False:
                return {'CANCELLED'}
            if self.openmaterial_export:
                self._openmaterial_environment = openmaterial.export_environment(
                    context, self, self._openmaterial_categories)
            else:
                self.export_static_scene_model()
            if self.export_openscenario() is False:
                return {'CANCELLED'}
            return {'FINISHED'}
        except (openmaterial.ExportError, OSError, RuntimeError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        finally:
            if self.openmaterial_export:
                for obj in context.selected_objects:
                    obj.select_set(False)
                for obj in selection:
                    obj.select_set(True)
                context.view_layer.objects.active = active

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def export_static_scene_model(self):
        '''
            Export the scene mesh to file
        '''
        file_path = pathlib.Path(self.directory) / 'models'/ 'static_scene' / 'bdsc_export.suffix'
        file_path.parent.mkdir(parents=True, exist_ok=True)
        bpy.ops.object.select_all(action='SELECT')
        for obj in bpy.context.selected_objects:
            if obj.get(REFERENCE_KEY):
                obj.select_set(False)
        if helpers.collection_exists(['OpenSCENARIO']):
            for obj in bpy.data.collections['OpenSCENARIO'].objects:
                obj.select_set(False)
            for child in bpy.data.collections['OpenSCENARIO'].children:
                for obj in child.objects:
                    obj.select_set(False)
            for obj in bpy.data.collections['OpenDRIVE'].objects:
                if 'dsc_type' in obj and obj['dsc_type'] == 'junction_connecting_road':
                    if 'dsc_roundabout_id' not in obj or not obj.data.polygons:
                        obj.select_set(False)
        self.export_mesh(file_path)
        bpy.ops.object.select_all(action='DESELECT')

    def export_entity_models(self, context):
        '''
            Export vehicle models to files.
        '''
        model_dir = pathlib.Path(self.directory) / 'models' / 'entities' / 'vehicle.obj'
        model_dir.parent.mkdir(parents=True, exist_ok=True)
        vehicle_catalog_path = pathlib.Path(self.directory) / 'catalogs' / 'vehicles' / 'VehicleCatalog.xosc'
        vehicle_catalog_path.parent.mkdir(parents=True, exist_ok=True)
        pedestrian_catalog_path = pathlib.Path(self.directory) / 'catalogs' / 'pedestrians' / 'PedestrianCatalog.xosc'
        pedestrian_catalog_path.parent.mkdir(parents=True, exist_ok=True)
        # Select a vehicle
        bpy.ops.object.select_all(action='DESELECT')
        self._catalog_entry_names = {}
        if helpers.collection_exists(['OpenSCENARIO','entities']):
            vehicle_catalog_file_created = False
            pedestrian_catalog_file_created = False
            catalog_entities = []
            generated_model_stems = []
            for obj in bpy.data.collections['OpenSCENARIO'].children['entities'].objects:
                # Skip child objects (e.g. wheels, body); they are exported with their parent
                if obj.parent is not None or obj.name not in context.scene.objects:
                    continue
                if 'dsc_type' not in obj or obj['dsc_type'] != 'entity':
                    continue
                if obj.get('entity_subtype') == CATALOG_SUBTYPE:
                    # The catalog entry is merged below; its model already exists.
                    catalog_entities.append(obj)
                    continue
                print('Export entity object model for', obj.name)
                model_path = pathlib.Path(self.directory) / 'models' / 'entities' / str(obj.name)
                generated_model_stems.append(model_path.name)
                asset_metadata = None
                if self.openmaterial_export:
                    asset_metadata = openmaterial.export_entity(context, self, obj, model_path)
                    self._openmaterial_reference_offsets[obj.name] = asset_metadata.pop('_authored_reference_offset')
                else:
                    has_wheel_children = any(
                        c.name.startswith('wheel_') for c in obj.children)
                    if has_wheel_children:
                        # Build esmini-compatible hierarchy:
                        #   empty (root) -> body (mesh) + wheel children
                        # Create parent empty copy at origin
                        root_export = bpy.data.objects.new(obj.name, None)
                        helpers.link_object_openscenario(context, root_export, subcategory=None)
                        # Copy body mesh, rename to "body"
                        body_export = obj.copy()
                        body_export.data = obj.data.copy()
                        body_export.name = 'body'
                        body_export.data.name = 'body'
                        helpers.link_object_openscenario(context, body_export, subcategory=None)
                        body_export.parent = root_export
                        body_export.matrix_parent_inverse.identity()
                        body_export.location = (0, 0, 0)
                        body_export.rotation_euler = (0, 0, 0)
                        copies = [root_export, body_export]
                        child_copies = {}
                        # Copy wheel and modifier-cage children.
                        for child in obj.children:
                            child_export = child.copy()
                            if child_export.data is not None:
                                child_export.data = child_export.data.copy()
                            helpers.link_object_openscenario(context, child_export, subcategory=None)
                            child_export.parent = root_export
                            child_export.matrix_parent_inverse.identity()
                            # Keep the wheel's local offset
                            child_export.location = child.location.copy()
                            child_export.rotation_euler = child.rotation_euler.copy()
                            copies.append(child_export)
                            child_copies[child.name] = child_export
                        # Reconnect modifiers to the copied lattice cage so its
                        # local deformation remains correct in the export hierarchy.
                        for exported in (body_export, *child_copies.values()):
                            for modifier in exported.modifiers:
                                if (modifier.type == 'LATTICE' and modifier.object
                                        and modifier.object.name in child_copies):
                                    modifier.object = child_copies[modifier.object.name]
                        # Select all copies for export
                        bpy.ops.object.select_all(action='DESELECT')
                        for c in copies:
                            c.select_set(True)
                        bpy.context.view_layer.objects.active = root_export
                    else:
                        # No children — simple single-mesh entity (pedestrian, etc.)
                        copies = []
                        obj_export = obj.copy()
                        if obj_export.data is not None:
                            obj_export.data = obj_export.data.copy()
                        helpers.link_object_openscenario(context, obj_export, subcategory=None)
                        copies.append(obj_export)
                        bpy.ops.object.select_all(action='DESELECT')
                        obj_export.select_set(True)
                        bpy.context.view_layer.objects.active = obj_export
                        bpy.ops.object.location_clear()
                        bpy.ops.object.rotation_clear()
                    # Export then delete copies
                    self.export_mesh(model_path)
                    bpy.ops.object.select_all(action='DESELECT')
                    for c in copies:
                        c.select_set(True)
                    bpy.ops.object.delete()
                if obj['entity_type'] == 'vehicle':
                    # Add vehicle to vehicle catalog
                    # TODO store in and read vehicle parameters from object
                    bounding_box = xosc.BoundingBox(2,5,1.8,2.0,0,0.9)
                    axle_front = xosc.Axle(0.523599,0.8,1.554,2.98,0.4)
                    axle_rear = xosc.Axle(0,0.8,1.525,0,0.4)
                    if asset_metadata is not None:
                        box = asset_metadata['boundingBox']
                        axles = asset_metadata['vehicleClassData']['axles']
                        rear_x = axles['rearAxle']['positionX']
                        bounding_box = xosc.BoundingBox(
                            box['y'][1] - box['y'][0], box['x'][1] - box['x'][0],
                            box['z'][1] - box['z'][0], -rear_x, 0,
                            (box['z'][0] + box['z'][1]) / 2)
                        def catalog_axle(axle):
                            return xosc.Axle(axle['maxSteering'], axle['wheelDiameter'],
                                             axle['trackWidth'], axle['positionX'] - rear_x,
                                             axle['positionZ'])
                        axle_front = catalog_axle(axles['frontAxle'])
                        axle_rear = catalog_axle(axles['rearAxle'])
                    vehicle = xosc.Vehicle(obj.name,mapping_vehicle_type[obj['entity_subtype']],
                        bounding_box,axle_front,axle_rear,69,10,10,
                        model3d=('../models/entities/' + obj.name + '.xoma')
                        if self.openmaterial_export else None)
                    if asset_metadata is not None:
                        for axle in axles['additionalAxles']:
                            vehicle.add_axle(catalog_axle(axle))
                    if not self.openmaterial_export:
                        vehicle.add_property_file('../models/entities/' + obj.name + '.' + self.model_reference_extension)
                    vehicle.add_property('control','internal')
                    vehicle.add_property('model_id','0')
                    if not vehicle_catalog_file_created:
                        # Create new catalog with first vehicle
                        vehicle.dump_to_catalog(vehicle_catalog_path,'VehicleCatalog',
                            'DSC vehicle catalog','Blender Driving Scenario Creator')
                        vehicle_catalog_file_created = True
                    else:
                        vehicle.append_to_catalog(vehicle_catalog_path)
                elif obj['entity_type'] == 'pedestrian':
                    # Add pedestrian to pedestrian catalog
                    # TODO store in and read pedestrian bounding box from object
                    bounding_box = xosc.BoundingBox(0.4,0.6,1.8,0,0,0.6)
                    if asset_metadata is not None:
                        box = asset_metadata['boundingBox']
                        bounding_box = xosc.BoundingBox(
                            box['y'][1] - box['y'][0], box['x'][1] - box['x'][0],
                            box['z'][1] - box['z'][0], 0, 0,
                            (box['z'][0] + box['z'][1]) / 2)
                    pedestrian = xosc.Pedestrian(obj.name,80,mapping_pedestrian_type[obj['entity_subtype']],
                        bounding_box, model=('../models/entities/' + obj.name + '.xoma')
                        if self.openmaterial_export else None)
                    if not self.openmaterial_export:
                        pedestrian.add_property_file('../models/entities/' + obj.name + '.' + self.model_reference_extension)
                    pedestrian.add_property('model_id','0')
                    if not pedestrian_catalog_file_created:
                        # Create new catalog with first pedestrian
                        pedestrian.dump_to_catalog(pedestrian_catalog_path,'PedestrianCatalog',
                            'DSC pedestrian catalog','Blender Driving Scenario Creator')
                        pedestrian_catalog_file_created = True
                    else:
                        pedestrian.append_to_catalog(pedestrian_catalog_path)
                else:
                    print('Unknown entity type:', obj['entity_type'])
                    self.report({'ERROR'}, 'Unknown entity type: {}'.format(obj['entity_type']))
                    return False

            # Catalog files not written by this export are left over from an
            # earlier one and get replaced.
            generated = {'vehicle': vehicle_catalog_file_created,
                         'pedestrian': pedestrian_catalog_file_created}
            if not self.export_catalog_entries(
                    catalog_entities, vehicle_catalog_path, pedestrian_catalog_path,
                    generated, tuple(generated_model_stems)):
                return False
            return self.export_vehicle_connections(context, vehicle_catalog_path)

    def export_catalog_entries(self, objects, vehicle_catalog_path, pedestrian_catalog_path,
                               generated, generated_model_stems):
        '''
            Merge the entries used by catalog entities into the exported catalogs.
        '''
        if not objects:
            return True
        placed = []
        for obj in objects:
            entry_xml = obj.get('catalog_entry_xml')
            kind = obj.get('entity_type')
            if not isinstance(entry_xml, str) or not entry_xml or kind not in catalog_export.ENTITY_KINDS:
                self.report({'ERROR'}, '{}: catalog entity data is missing. Place it again.'
                            .format(obj.name))
                return False
            catalog_path = obj.get('catalog_path')
            placed.append(catalog_export.PlacedEntity(
                object_name=obj.name, kind=kind, entry_xml=entry_xml,
                catalog_name=obj.get('catalog_name', ''),
                catalog_path=pathlib.Path(catalog_path) if catalog_path else None))
        try:
            collected = catalog_export.collect_entries(
                placed, pathlib.Path(self.directory) / 'xosc', self.openmaterial_export,
                model_dir=(pathlib.Path(self.directory) / 'models' / 'entities'
                           if self.copy_entity_models else None),
                absolute_paths=self.absolute_entity_model_paths,
                generated_model_stems=generated_model_stems)
            for kind, path, name in (('vehicle', vehicle_catalog_path, 'VehicleCatalog'),
                                     ('pedestrian', pedestrian_catalog_path, 'PedestrianCatalog')):
                if collected.entries[kind]:
                    catalog_export.merge_into_catalog(
                        path, name, collected.entries[kind],
                        replace_existing=not generated[kind])
        except catalog_export.CatalogExportError as error:
            self.report({'ERROR'}, str(error))
            return False
        for warning in collected.warnings:
            self.report({'WARNING'}, warning)
        self._catalog_entry_names = collected.entry_names
        return True

    def export_vehicle_connections(self, context, vehicle_catalog_path):
        """Patch connection anchors and attached-trailer refs into the catalog."""
        if not helpers.collection_exists(['OpenSCENARIO', 'entities']):
            return True
        records = []
        for obj in bpy.data.collections['OpenSCENARIO'].children['entities'].objects:
            if obj.parent is not None or obj.get('dsc_type') != 'entity':
                continue
            if obj.get('entity_type') != 'vehicle':
                continue
            if obj.get('entity_subtype') == CATALOG_SUBTYPE:
                continue
            records.append((obj.name, obj.get('entity_subtype'),
                            obj.get('trailer_entity')))
        if not any(record[1] in {'heavyTruck', 'semiTrailer'}
                   for record in records):
            return True
        if not add_connections_to_vehicle_catalog(vehicle_catalog_path, records):
            message = 'Could not add vehicle/trailer connection data to VehicleCatalog.'
            self.report({'ERROR'}, message)
            print('[DSC] ' + message)
            return False
        return True

    def export_mesh(self, file_path):
        '''
            Export a mesh to file
        '''
        if self.mesh_file_type == 'osgb':
            # Since Blender has no native .osgb support export .obj and then convert
            file_path_obj = file_path.with_suffix('.obj')
            file_path_mtl = file_path.with_suffix('.mtl')
            file_path_obj.parent.mkdir(parents=True, exist_ok=True)
            file_paths_textures = set()
            # Export texture files of all selected objects
            for obj in bpy.context.selected_objects:
                # Loop through each material slot of the object
                for slot in obj.material_slots:
                    # Get the material from the slot
                    mat = slot.material
                    # Check if the material uses nodes
                    if mat.use_nodes:
                        # Loop through each node in the material's node tree
                        for node in mat.node_tree.nodes:
                            # Check if the node is a texture image node
                            if node.type == 'TEX_IMAGE' and node.image:
                                # Construct the output file path
                                file_path_texture = pathlib.Path(file_path.parent /
                                                            node.image.name).with_suffix('.png')
                                # Save the image to the output path
                                node.image.save_render(str(file_path_texture))
                                print('Exported texture:', file_path_texture)
                                file_paths_textures.add(file_path_texture)
            bpy.ops.wm.obj_export(filepath=str(file_path_obj),
                                  export_animation=False,
                                  forward_axis='NEGATIVE_Z', up_axis='Y',
                                  global_scale=1.0, apply_modifiers=True, export_eval_mode='DAG_EVAL_VIEWPORT',
                                  export_selected_objects=True, export_uv=True, export_normals=True,
                                  export_colors=False, export_materials=True, export_pbr_extensions=False,
                                  path_mode='AUTO', export_triangulated_mesh=True,
                                  export_curves_as_nurbs=False, export_object_groups=False,
                                  export_material_groups=False, export_vertex_groups=False,
                                  export_smooth_groups=False, smooth_group_bitflags=False)
            self.convert_to_osgb(file_path_obj)
            # Remove mtl, obj and texture files
            file_path_obj.unlink()
            file_path_mtl.unlink()
            for file_path_texture in file_paths_textures:
                file_path_texture.unlink()
        elif self.mesh_file_type == 'fbx':
            file_path = file_path.with_suffix('.fbx')
            file_path.parent.mkdir(parents=True, exist_ok=True)
            bpy.ops.export_scene.fbx(filepath=str(file_path), check_existing=True, filter_glob='*.fbx',
                                     use_selection=True, use_active_collection=False, global_scale=1.0,
                                     apply_unit_scale=True, apply_scale_options='FBX_SCALE_NONE',
                                     use_space_transform=True, bake_space_transform=False,
                                     object_types={'ARMATURE', 'CAMERA', 'EMPTY', 'LIGHT', 'MESH', 'OTHER'},
                                     use_mesh_modifiers=True, use_mesh_modifiers_render=True,
                                     mesh_smooth_type='OFF', use_subsurf=False, use_mesh_edges=False,
                                     use_tspace=False, use_custom_props=False, add_leaf_bones=True,
                                     primary_bone_axis='Y', secondary_bone_axis='X',
                                     use_armature_deform_only=False, armature_nodetype='NULL',
                                     bake_anim=True, bake_anim_use_all_bones=True,
                                     bake_anim_use_nla_strips=True, bake_anim_use_all_actions=True,
                                     bake_anim_force_startend_keying=True, bake_anim_step=1.0,
                                     bake_anim_simplify_factor=1.0, path_mode='AUTO',
                                     embed_textures=False, batch_mode='OFF', use_batch_own_dir=True,
                                     use_metadata=True, axis_forward='-Z', axis_up='Y')
        elif self.mesh_file_type == 'gltf' or self.mesh_file_type == 'glb':
            if self.mesh_file_type == 'glb':
                export_format = 'GLB'
                file_path = file_path.with_suffix('.glb')
            elif self.mesh_file_type == 'gltf':
                export_format = 'GLTF_SEPARATE'
                file_path = file_path.with_suffix('.gltf')
            file_path.parent.mkdir(parents=True, exist_ok=True)
            bpy.ops.export_scene.gltf(filepath=str(file_path), check_existing=True,
                                      export_format=export_format, ui_tab='GENERAL',
                                      export_copyright='Blender Driving Scenario Creator',
                                      export_image_format='AUTO', export_texture_dir='',
                                      export_keep_originals=False, export_texcoords=True,
                                      export_normals=True,
                                      export_draco_mesh_compression_enable=False,
                                      export_draco_mesh_compression_level=6,
                                      export_draco_position_quantization=14,
                                      export_draco_normal_quantization=10,
                                      export_draco_texcoord_quantization=12,
                                      export_draco_color_quantization=10,
                                      export_draco_generic_quantization=12,
                                      export_tangents=False, export_materials='EXPORT',
                                      export_original_specular=False,
                                      use_mesh_edges=False, use_mesh_vertices=False,
                                      export_cameras=False, use_selection=True, use_visible=False,
                                      use_renderable=False, use_active_collection=False,
                                      use_active_scene=False, export_extras=False, export_yup=True,
                                      export_apply=False, export_animations=True,
                                      export_frame_range=True, export_frame_step=1,
                                      export_force_sampling=True, export_nla_strips=True,
                                      export_nla_strips_merged_animation_name='Animation',
                                      export_def_bones=False, export_optimize_animation_size=False,
                                      export_anim_single_armature=True, export_current_frame=False,
                                      export_skins=True, export_all_influences=False,
                                      export_morph=True, export_morph_normal=True,
                                      export_morph_tangent=False, export_lights=False,
                                      will_save_settings=False, filter_glob='*.glb;*.gltf')

    def convert_to_osgb(self, input_file_path):
        try:
            subprocess.run(['osgconv', str(input_file_path), str(input_file_path.with_suffix('.osgb'))])
        except FileNotFoundError:
            self.report({'ERROR'}, 'Executable \"osgconv\" required to produce .osgb scenegraph file. '
                'Try installing openscenegraph.')

    def export_openscenario(self):
        # OpenDRIVE (referenced by OpenSCENARIO)
        xodr_path = pathlib.Path(self.directory) / 'xodr' / (self.dsc_export_filename + '.xodr')
        xodr_path.parent.mkdir(parents=True, exist_ok=True)
        geo_reference = bpy.context.scene.get(GEOREFERENCE_KEY)
        if not isinstance(geo_reference, str) or not geo_reference.strip():
            geo_reference = None
        odr = xodr.OpenDrive('blender_dsc', geo_reference=geo_reference)
        roads = []
        guard_rail_object_id = 10000
        # Create OpenDRIVE roads from object collection
        if helpers.collection_exists(['OpenDRIVE']):
            for obj in bpy.data.collections['OpenDRIVE'].objects:
                if obj.name.startswith('road'):
                    self.clean_up_broken_road_links(obj)
                    planview = xodr.PlanView()
                    planview.set_start_point(obj['geometry'][0]['point_start'][0],
                        obj['geometry'][0]['point_start'][1],obj['geometry'][0]['heading_start'])
                    length = 0
                    for idx_section, geometry_section in enumerate(obj['geometry']):
                        if geometry_section['curve_type'] == 'spiral_triple':
                            # Create 3 OpenDRIVE geometries
                            subsections = obj['geometry_subsections'][idx_section]
                            for idx_subsection in range(3):
                                if not isfinite(subsections[idx_subsection]['length']) \
                                    or subsections[idx_subsection]['length'] <= 1e-9:
                                    continue
                                geometry = xodr.Spiral(subsections[idx_subsection]['curvature_start'],
                                                       subsections[idx_subsection]['curvature_end'],
                                                       length=subsections[idx_subsection]['length'])
                                planview.add_fixed_geometry(geom=geometry,
                                                        x_start=subsections[idx_subsection]['point_start'][0],
                                                        y_start=subsections[idx_subsection]['point_start'][1],
                                                        h_start=subsections[idx_subsection]['heading_start'],
                                                        s=length)
                                length += subsections[idx_subsection]['length']
                        else:
                            # Create 1 OpenDRIVE geometry
                            if not isfinite(geometry_section['length']) \
                                    or geometry_section['length'] <= 1e-9:
                                continue
                            if geometry_section['curve_type'] == 'line':
                                geometry = xodr.Line(geometry_section['length'])
                            elif geometry_section['curve_type'] == 'arc':
                                geometry = xodr.Arc(geometry_section['curvature_start'],
                                    length=geometry_section['length'])
                            elif geometry_section['curve_type'] == 'spiral':
                                geometry = xodr.Spiral(geometry_section['curvature_start'],
                                    geometry_section['curvature_end'], length=geometry_section['length'])
                            elif geometry_section['curve_type'] == 'parampoly3':
                                geometry = xodr.ParamPoly3(au=0,
                                                        bu=geometry_section['coefficients_u']['b'],
                                                        cu=geometry_section['coefficients_u']['c'],
                                                        du=geometry_section['coefficients_u']['d'],
                                                        av=0,
                                                        bv=geometry_section['coefficients_v']['b'],
                                                        cv=geometry_section['coefficients_v']['c'],
                                                        dv=geometry_section['coefficients_v']['d'],
                                                        prange="normalized",
                                                        length=geometry_section['length'])
                            planview.add_fixed_geometry(geom=geometry,
                                                        x_start=geometry_section['point_start'][0],
                                                        y_start=geometry_section['point_start'][1],
                                                        h_start=geometry_section['heading_start'],
                                                        s=length)
                            length += geometry_section['length']
                    lanes = self.create_lanes(obj)
                    road = xodr.Road(obj['id_odr'], planview, lanes)
                    self.add_elevation_profiles(obj, road)
                    # Add road level linking
                    if 'link_predecessor_id_l' in obj:
                        element_type = self.get_element_type_by_id(obj['link_predecessor_id_l'])
                        if obj['link_predecessor_cp_l'] == 'cp_start_l' or \
                            obj['link_predecessor_cp_l'] == 'cp_start_r':
                            cp_type = xodr.ContactPoint.start
                        elif obj['link_predecessor_cp_l'] == 'cp_end_l' or \
                                obj['link_predecessor_cp_l'] == 'cp_end_r':
                            cp_type = xodr.ContactPoint.end
                        else:
                            cp_type = None
                        if not 'id_direct_junction_start' in obj:
                            road.add_predecessor(element_type, obj['link_predecessor_id_l'], cp_type)
                    if 'link_predecessor_id_r' in obj:
                        element_type = self.get_element_type_by_id(obj['link_predecessor_id_r'])
                        if obj['link_predecessor_cp_r'] == 'cp_start_l' or \
                            obj['link_predecessor_cp_r'] == 'cp_start_r':
                            cp_type = xodr.ContactPoint.start
                        elif obj['link_predecessor_cp_r'] == 'cp_end_l' or \
                                obj['link_predecessor_cp_r'] == 'cp_end_r':
                            cp_type = xodr.ContactPoint.end
                        else:
                            cp_type = None
                        if not 'id_direct_junction_start' in obj:
                            road.add_predecessor(element_type, obj['link_predecessor_id_r'], cp_type)
                    if 'link_successor_id_l' in obj:
                        element_type = self.get_element_type_by_id(obj['link_successor_id_l'])
                        if obj['link_successor_cp_l'] == 'cp_start_l' or \
                            obj['link_successor_cp_l'] == 'cp_start_r':
                            cp_type = xodr.ContactPoint.start
                        elif obj['link_successor_cp_l'] == 'cp_end_l' or \
                                obj['link_successor_cp_l'] == 'cp_end_r':
                            cp_type = xodr.ContactPoint.end
                        else:
                            cp_type = None
                        if not 'id_direct_junction_end' in obj:
                            road.add_successor(element_type, obj['link_successor_id_l'], cp_type)
                    if 'link_successor_id_r' in obj:
                        element_type = self.get_element_type_by_id(obj['link_successor_id_r'])
                        if obj['link_successor_cp_r'] == 'cp_start_l' or \
                            obj['link_successor_cp_r'] == 'cp_start_r':
                            cp_type = xodr.ContactPoint.start
                        elif obj['link_successor_cp_r'] == 'cp_end_l' or \
                                obj['link_successor_cp_r'] == 'cp_end_r':
                            cp_type = xodr.ContactPoint.end
                        else:
                            cp_type = None
                        if not 'id_direct_junction_end' in obj:
                            road.add_successor(element_type, obj['link_successor_id_r'], cp_type)
                    if 'id_direct_junction_start' in obj:
                        # Connect to direction junction attached to the other (split) road
                        road.add_predecessor(xodr.ElementType.junction, obj['id_direct_junction_start'])
                    if 'id_direct_junction_end' in obj:
                        # Connect to direction junction attached to the other (split) road
                        road.add_successor(xodr.ElementType.junction, obj['id_direct_junction_end'])
                    # Export guard rail objects
                    left_guard_rails = list(obj.get('lanes_left_guard_rails', []))
                    right_guard_rails = list(obj.get('lanes_right_guard_rails', []))
                    left_guard_rail_offsets = list(obj.get('lanes_left_guard_rail_lateral_offsets', [1.75] * len(left_guard_rails)))
                    right_guard_rail_offsets = list(obj.get('lanes_right_guard_rail_lateral_offsets', [1.75] * len(right_guard_rails)))
                    from math import pi
                    for idx in range(len(left_guard_rails)):
                        if left_guard_rails[idx]:
                            offset = left_guard_rail_offsets[idx]
                            # Inner edge = sum of widths of lanes before this one
                            inner_start = sum(obj['lanes_left_widths_start'][i] for i in range(idx))
                            inner_end = sum(obj['lanes_left_widths_end'][i] for i in range(idx))
                            t_start = inner_start + offset
                            t_end = inner_end + offset
                            railing = xodr.Object(s=0, t=t_start, Type='barrier', subtype='guardRail',
                                                  name='railing', id=guard_rail_object_id,
                                                  zOffset=0.35, height=0.2, hdg=pi)
                            railing.repeat(repeatLength=length, repeatDistance=0,
                                           tStart=t_start, tEnd=t_end,
                                           widthStart=0.05, widthEnd=0.05,
                                           heightStart=0.2, heightEnd=0.2,
                                           zOffsetStart=0.35, zOffsetEnd=0.35)
                            road.add_object(railing)
                            guard_rail_object_id += 1
                            pole = xodr.Object(s=0, t=t_start, Type='pole',
                                               name='rail-pole', id=guard_rail_object_id,
                                               zOffset=0, height=0.55, hdg=pi)
                            pole.repeat(repeatLength=length, repeatDistance=2.0,
                                        tStart=t_start, tEnd=t_end,
                                        widthStart=0.04, widthEnd=0.04,
                                        heightStart=0.55, heightEnd=0.55,
                                        zOffsetStart=0, zOffsetEnd=0)
                            road.add_object(pole)
                            guard_rail_object_id += 1
                    for idx in range(len(right_guard_rails)):
                        if right_guard_rails[idx]:
                            offset = right_guard_rail_offsets[idx]
                            # Inner edge = sum of widths of lanes before this one
                            inner_start = sum(obj['lanes_right_widths_start'][i] for i in range(idx))
                            inner_end = sum(obj['lanes_right_widths_end'][i] for i in range(idx))
                            t_start = -(inner_start + offset)
                            t_end = -(inner_end + offset)
                            railing = xodr.Object(s=0, t=t_start, Type='barrier', subtype='guardRail',
                                                  name='railing', id=guard_rail_object_id,
                                                  zOffset=0.35, height=0.2)
                            railing.repeat(repeatLength=length, repeatDistance=0,
                                           tStart=t_start, tEnd=t_end,
                                           widthStart=0.05, widthEnd=0.05,
                                           heightStart=0.2, heightEnd=0.2,
                                           zOffsetStart=0.35, zOffsetEnd=0.35)
                            road.add_object(railing)
                            guard_rail_object_id += 1
                            pole = xodr.Object(s=0, t=t_start, Type='pole',
                                               name='rail-pole', id=guard_rail_object_id,
                                               zOffset=0, height=0.55)
                            pole.repeat(repeatLength=length, repeatDistance=2.0,
                                        tStart=t_start, tEnd=t_end,
                                        widthStart=0.04, widthEnd=0.04,
                                        heightStart=0.55, heightEnd=0.55,
                                        zOffsetStart=0, zOffsetEnd=0)
                            road.add_object(pole)
                            guard_rail_object_id += 1
                    print('Add road with ID', obj['id_odr'])
                    odr.add_road(road)
                    roads.append(road)
                if obj.name.startswith('parking_spots'):
                    road_obj = helpers.get_object_xodr_by_id(obj['id_road'])
                    if road_obj is None and isinstance(obj['id_road'], str):
                        road_obj = bpy.data.objects.get(obj['id_road'])
                    road_id = road_obj['id_odr'] if road_obj is not None else obj['id_road']
                    road_to_attach = self.get_road_by_id(roads, road_id)
                    if road_to_attach is None or road_obj is None:
                        self.report({'WARNING'}, 'Parking spots {} reference missing road {}'.format(
                            obj.name, obj['id_road']))
                        continue

                    lane_side = obj['lane_side']
                    lane_index = obj['lane_index']
                    lane_inset = obj['lane_inset']
                    spot_length = obj['length']
                    spot_width = obj.get('width', 2.5)
                    spot_angle_degrees = float(obj.get('spot_angle', 0.0))
                    num_spots = obj['num_spots']
                    layout, spot_angle_degrees = get_parking_spot_layout(
                        road_obj, lane_side, lane_index, lane_inset,
                        obj['position_s'], spot_length, spot_width,
                        num_spots, spot_angle_degrees)

                    for spot_index, (spot_s, spot_t, corners) in enumerate(layout):
                        parking_space = DSC_ParkingSpaceObject(
                            s=spot_s,
                            t=spot_t,
                            Type='parkingSpace',
                            subtype='openSpace',
                            name='parkingSpace_{}_{}'.format(obj['id_odr'], spot_index),
                            id='{}_{}'.format(obj['id_odr'], spot_index),
                            zOffset=0.0,
                            orientation=xodr.Orientation.positive if lane_side == 'left' else xodr.Orientation.negative,
                            length=spot_length,
                            width=spot_width,
                            height=0.0,
                            hdg=0.0)
                        outline = xodr.Outline(closed=True, id=spot_index)
                        for corner_index, (corner_s, corner_t) in enumerate(corners):
                            outline.add_corner(xodr.CornerRoad(
                                corner_s, corner_t, 0.001, 0.0,
                                id=corner_index))
                        parking_space.add_outline(outline)
                        shared_edge = 1 if spot_angle_degrees > 0.0 else 3
                        for edge_index in range(4):
                            if (spot_index > 0
                                    and abs(spot_angle_degrees) <= 1e-8
                                    and edge_index == 0):
                                continue
                            if (spot_index > 0
                                    and abs(abs(spot_angle_degrees) - 90.0) <= 1e-8
                                    and edge_index == shared_edge):
                                continue
                            parking_space.add_marking(
                                edge_index, (edge_index + 1) % 4)
                        road_to_attach.add_object(parking_space)
                elif obj.name.startswith('sign') or obj.name.startswith('stop_line') or obj.name.startswith('stencil'):
                    road_to_attach = self.get_road_by_id(roads, obj['id_road'])
                    print("Add signal with ID", obj['id_odr'])
                    # Calculate orientation based on road side
                    # TODO take lane offset into account when it is implemented
                    if obj['position_t'] < 0:
                        orientation = xodr.Orientation.negative
                    else:
                        orientation = xodr.Orientation.positive
                    # Do not export zero values
                    if 'value' in obj and obj['value'] is not None:
                        value = obj['value']
                    else:
                        value = None
                    # TODO implement hOffset
                    road_to_attach.add_signal(
                        xodr.Signal(
                            s=obj['position_s'],
                            t=obj['position_t'],
                            zOffset=obj['zOffset'],
                            orientation=orientation,
                            country='de',
                            Type=obj['catalog_type'],
                            subtype=obj['catalog_subtype'],
                            name=obj.name,
                            value=value,
                            id=obj['id_odr'],
                            unit='km/h',
                            width=obj['width'],
                            # TODO implement length when OpenDRIVE 1.8 is available
                            # length=obj['length'],
                            height=obj['height'],
                        )
                    )

            # Now that all roads exist create direct junctions
            for obj in bpy.data.collections['OpenDRIVE'].objects:
                if obj.name.startswith('road'):
                    if obj['road_split_type'] != 'none':
                        if ('link_predecessor_id_l' in obj and 'link_predecessor_id_r' in obj) \
                                or ('link_successor_id_l' in obj and 'link_successor_id_r' in obj):
                            if obj['road_split_type'] == 'end':
                                junction_id = obj['id_direct_junction_end']
                                road_out_id_l = obj['link_successor_id_l']
                                road_out_cp_l = obj['link_successor_cp_l']
                                road_out_id_r = obj['link_successor_id_r']
                                road_out_cp_r = obj['link_successor_cp_r']
                                road_in_cp_l = 'cp_end_l'
                                road_in_cp_r = 'cp_end_r'
                            elif obj['road_split_type'] == 'start':
                                junction_id = obj['id_direct_junction_start']
                                road_out_id_l = obj['link_predecessor_id_l']
                                road_out_cp_l = obj['link_predecessor_cp_l']
                                road_out_id_r = obj['link_predecessor_id_r']
                                road_out_cp_r = obj['link_predecessor_cp_r']
                                road_in_cp_l = 'cp_start_l'
                                road_in_cp_r = 'cp_start_r'
                            dj_creator = xodr.DirectJunctionCreator(id=junction_id,
                                name='direct_junction_' + str(junction_id))
                            road_obj_in = helpers.get_object_xodr_by_id(obj['id_odr'])
                            road_obj_out_l = helpers.get_object_xodr_by_id(road_out_id_l)
                            road_obj_out_r = helpers.get_object_xodr_by_id(road_out_id_r)
                            road_in = self.get_road_by_id(roads, obj['id_odr'])
                            road_out_l = self.get_road_by_id(roads, road_out_id_l)
                            road_out_r = self.get_road_by_id(roads, road_out_id_r)
                            lane_ids_road_in_l, lane_ids_road_out_l = \
                                self.get_lanes_ids_to_link(road_obj_in, road_in_cp_l, road_obj_out_l, road_out_cp_l)
                            lane_ids_road_in_r, lane_ids_road_out_r = \
                                self.get_lanes_ids_to_link(road_obj_in, road_in_cp_r, road_obj_out_r, road_out_cp_r)
                            print(road_in.id, road_out_l.id, road_out_r.id)
                            print(lane_ids_road_in_l, lane_ids_road_out_l, lane_ids_road_in_r, lane_ids_road_out_r)
                            if len(lane_ids_road_in_l) > 0 and len(lane_ids_road_out_l) > 0:
                                dj_creator.add_connection(road_in, road_out_l, lane_ids_road_in_l, lane_ids_road_out_l)
                            if len(lane_ids_road_in_r) > 0 and len(lane_ids_road_out_r) > 0:
                                dj_creator.add_connection(road_in, road_out_r, lane_ids_road_in_r, lane_ids_road_out_r)
                            odr.add_junction(dj_creator.junction)
                        else:
                            self.report({'ERROR'}, 'Export of direct junction connected to road with ID {}'
                                ' failed due to missing connection.'.format(obj['id_odr']))
        # Add lane level linking for all roads
        self.link_lanes(roads)
        # Create OpenDRIVE junctions from object collection
        num_junctions = 0
        if helpers.collection_exists(['OpenDRIVE']):
            for obj in bpy.data.collections['OpenDRIVE'].objects:
                # Export generic junctions
                if obj.name.startswith('junction_area'):
                    incoming_roads = []
                    junction_id = obj['id_odr']
                    # First create the basic junction
                    junction = xodr.Junction('junction_' + str(junction_id), junction_id)
                    # Second get all incoming roads
                    for joint in obj['joints']:
                        inc_road = xodr.get_road_by_id(roads, joint['id_incoming'])
                        if(inc_road != None):
                            incoming_roads.append(inc_road)
                        else:
                            self.report({'WARNING'}, 'Junction with ID {}'
                            ' is missing a connection.'.format(obj['id_odr']))
                    # Third find and export connecting roads
                    for obj_jcr in bpy.data.collections['OpenDRIVE'].objects:
                        if obj_jcr.name.startswith('junction_connecting_road'):
                            if obj_jcr['id_junction'] == junction_id:
                                if 'link_predecessor_id_l' in obj_jcr and 'link_successor_id_l' in obj_jcr:
                                    # Create a G2 continous junction connecting road with 3 OpenDRIVE geometries
                                    planview = xodr.PlanView()
                                    planview.set_start_point(obj_jcr['geometry_subsections'][0][0]['point_start'][0],
                                                                obj_jcr['geometry_subsections'][0][0]['point_start'][1],
                                                                h_start=obj_jcr['geometry_subsections'][0][0]['heading_start'],)
                                    length = 0
                                    for idx in range(3):
                                        if not isfinite(obj_jcr['geometry_subsections'][0][idx]['length']) \
                                            or obj_jcr['geometry_subsections'][0][idx]['length'] <= 1e-9:
                                            continue
                                        geometry = xodr.Spiral(obj_jcr['geometry_subsections'][0][idx]['curvature_start'],
                                                               obj_jcr['geometry_subsections'][0][idx]['curvature_end'],
                                                               length=obj_jcr['geometry_subsections'][0][idx]['length'],)
                                        planview.add_fixed_geometry(geom=geometry,
                                                        x_start=obj_jcr['geometry_subsections'][0][idx]['point_start'][0],
                                                        y_start=obj_jcr['geometry_subsections'][0][idx]['point_start'][1],
                                                        h_start=obj_jcr['geometry_subsections'][0][idx]['heading_start'],
                                                        s=length)
                                        lanes = self.create_lanes(obj_jcr)
                                        connecting_road = xodr.Road(obj_jcr['id_odr'],planview,lanes, road_type=junction_id)
                                        self.add_elevation_profiles(obj_jcr, connecting_road)
                                        # Accumulate overall length
                                        length += obj_jcr['geometry_subsections'][0][idx]['length']

                                    incoming_road = self.get_road_by_id(roads, obj_jcr['link_predecessor_id_l'])
                                    outgoing_road = self.get_road_by_id(roads, obj_jcr['link_successor_id_l'])

                                    if incoming_road != None and outgoing_road != None:
                                        # Incoming road
                                        contact_point = mapping_contact_point[obj_jcr['link_predecessor_cp_l']]
                                        if obj['joints'][obj_jcr['id_joint_start']]['contact_point_type'].startswith('cp_end'):
                                            lane_id_incoming = obj_jcr['id_lane_joint_start']
                                        else:
                                            lane_id_incoming = -obj_jcr['id_lane_joint_start']
                                        lane_offset_incoming = copysign(abs(lane_id_incoming) - 1, lane_id_incoming)
                                        connecting_road.add_predecessor(xodr.ElementType.road, incoming_road.id, contact_point, lane_offset_incoming)
                                        # Lane linking for the junction connection elements
                                        if obj_jcr['lanes_left_num'] == 1:
                                            lane_id_connecting = 1
                                        elif obj_jcr['lanes_right_num'] == 1:
                                            lane_id_connecting = -1
                                        else:
                                            self.report({'ERROR'}, 'Only single lane connecting roads are supported!')
                                        connection_in = xodr.Connection(incoming_road.id, connecting_road.id, xodr.ContactPoint.start)
                                        connection_in.add_lanelink(lane_id_incoming, lane_id_connecting)
                                        junction.add_connection(connection_in)
                                        # Create the lane linking in the road lane level
                                        xodr.create_lane_links(connecting_road, incoming_road)

                                        # Outgoing road
                                        contact_point = mapping_contact_point[obj_jcr['link_successor_cp_l']]
                                        if obj['joints'][obj_jcr['id_joint_end']]['contact_point_type'].startswith('cp_end'):
                                            lane_id_outgoing = obj_jcr['id_lane_joint_end']
                                        else:
                                            lane_id_outgoing = -obj_jcr['id_lane_joint_end']
                                        lane_offset_outgoing = copysign(abs(lane_id_outgoing) - 1, lane_id_outgoing)
                                        connecting_road.add_successor(xodr.ElementType.road, outgoing_road.id, contact_point, lane_offset_outgoing)
                                        ####
                                        # (Unfortunately) outgoing connection links should not be created
                                        # according to OpenDRIVE 1.7/1.8 standard so we don't do that here.
                                        ####
                                        # Create the lane linking in the road lane level
                                        xodr.create_lane_links(connecting_road, outgoing_road)

                                    # Junction connecting roads also need to be registered as "normal" roads
                                    odr.add_road(connecting_road)

                    # Finally add the junction
                    print('Add junction with ID', junction_id)
                    odr.add_junction(junction)

        # Create the OpenDRIVE XML file
        odr.adjust_startpoints()
        odr.write_xml(str(xodr_path))

        # OpenSCENARIO
        xosc_path = pathlib.Path(self.directory) / 'xosc' / (self.dsc_export_filename + '.xosc')
        xosc_path.parent.mkdir(parents=True, exist_ok=True)
        init = xosc.Init()
        entities = xosc.Entities()
        if helpers.collection_exists(['OpenSCENARIO','entities']):
            entity_collection = bpy.data.collections['OpenSCENARIO'].children['entities']
            entity_objects = [
                obj for obj in entity_collection.objects
                if obj.parent is None and obj.get('dsc_type') == 'entity'
            ]
            for obj in order_entities_for_scenario(entity_objects):
                # Skip child objects (e.g. wheels, body); they belong to their parent entity
                entity_name = obj.name
                print('Add entity with name', obj.name)
                position_world, heading_world = helpers.get_object_world_position_heading(obj)
                if self.openmaterial_export:
                    offset = Vector(self._openmaterial_reference_offsets.get(obj.name, (0, 0, 0)))
                    position_world += obj.matrix_world.to_quaternion() @ offset
                if obj['entity_type'] == 'vehicle':
                    catalog = 'VehicleCatalog'
                elif obj['entity_type'] == 'pedestrian':
                    catalog = 'PedestrianCatalog'
                else:
                    self.report({'ERROR'}, 'Unknown entity type {}'.format(obj['dsc_type']))
                    return False
                # Catalog entities share the merged entry of their catalog entry.
                entry_name = (self._catalog_entry_names.get(entity_name, entity_name)
                              if obj.get('entity_subtype') == CATALOG_SUBTYPE
                              else entity_name)
                entities.add_scenario_object(entity_name, xosc.CatalogReference(catalog, entry_name))
                add_entity_initial_actions(
                    init, entity_name, obj, position_world, heading_world)
        if helpers.collection_exists(['OpenSCENARIO','trajectories']):
            for obj in bpy.data.collections['OpenSCENARIO'].children['trajectories'].objects:
                if 'dsc_type' in obj and obj['dsc_type'] == 'trajectory':
                    speed_kmh = helpers.get_obj_custom_property('OpenSCENARIO', 'entities',
                        obj['owner_name'], 'speed_initial')
                    if speed_kmh == None:
                        self.report({'ERROR'}, 'Trajectory ' + obj.name + ' owner not found!')
                        break
                    if obj['dsc_subtype'] == 'polyline':
                        times, positions = self.calculate_trajectory_values(obj, helpers.kmh_to_ms(speed_kmh))
                        shape = xosc.Polyline(times, positions)
                    if obj['dsc_subtype'] == 'nurbs':
                        order = obj.data.splines[0].order_u
                        num_control_points = len(obj.data.splines[0].points)
                        shape = xosc.Nurbs(order)
                        for point in obj.data.splines[0].points:
                            point_global = obj.matrix_world @ point.co
                            control_point = xosc.ControlPoint(
                                xosc.WorldPosition(point_global.x, point_global.y, point_global.z))
                            shape.add_control_point(control_point)
                        knots = []
                        u = 0
                        for idx in range(order + num_control_points):
                            if idx >= order and idx <= num_control_points:
                                u += 1
                            knots.append(u)
                        shape.add_knots(knots)
                    if obj['dsc_subtype'] == 'clothoid_spline':
                        segment_data = json.loads(obj['clothoid_segments'])
                        start_global = obj.matrix_world @ Vector((0.0, 0.0, 0.0))
                        segments = []
                        time_end = 0.0
                        for idx, data in enumerate(segment_data):
                            time_end += data['length'] / helpers.kmh_to_ms(speed_kmh)
                            position_start = None
                            if 'position_start' in data:
                                position_start = [xosc.WorldPosition(
                                    *(obj.matrix_world @ Vector(data['position_start'])),
                                    h=data['heading'])]
                            elif idx == 0:
                                position_start = [xosc.WorldPosition(
                                    start_global.x, start_global.y, start_global.z,
                                    data['heading'])]
                            segments.append(ClothoidSplineSegment(
                                curvature_start=data['curvature_start'],
                                curvature_end=data['curvature_end'],
                                length=data['length'],
                                h_offset=0.0,
                                position_start=position_start))
                        shape = ClothoidSpline(segments=segments, time_end=time_end)
                    trajectory = xosc.Trajectory(obj.name,False)
                    trajectory.add_shape(shape)
                    action = xosc.FollowTrajectoryAction(trajectory,xosc.FollowingMode.follow,
                        None,None,None,None)
                    init.add_init_action(obj['owner_name'], action)
                    # FIXME the following does not seem to work with esmini in
                    # init, we need a separate maneuver group/act
                    # # After trajectory following get pitch and roll from road
                    # init.add_init_action(entity_name,
                    #     xosc.TeleportAction(
                    #         xosc.RelativeRoadPosition(0, 0, entity_name,
                    #             xosc.Orientation(p=0, r=0, reference=xosc.ReferenceContext.relative))))
                    # # Finally center on closest lane
                    # init.add_init_action(entity_name,
                    #     xosc.RelativeLaneChangeAction(0, entity_name,
                    #         xosc.TransitionDynamics(xosc.DynamicsShapes.cubic,
                    #                                 xosc.DynamicsDimension.rate, 2.0)))

        # Link .xodr to .xosc with relative path
        dotdot = pathlib.Path('..')
        xodr_path_relative = dotdot / xodr_path.relative_to(pathlib.Path(self.directory))
        static_scene_model_path_relative = dotdot / 'models' / 'static_scene' \
            / str('bdsc_export.' + self.model_reference_extension)
        # static_scene_model_path_relative.with_suffix(self.mesh_file_type)
        if ((self.openmaterial_export and getattr(self, '_openmaterial_environment', False))
                or (not self.openmaterial_export and helpers.collection_exists(['OpenDRIVE']))):
            road_network = xosc.RoadNetwork(str(xodr_path_relative), str(static_scene_model_path_relative))
        else:
            road_network = xosc.RoadNetwork(str(xodr_path_relative))

        storyboard = xosc.StoryBoard(init)
        catalogs = xosc.Catalog()
        catalogs.add_catalog('VehicleCatalog','../catalogs/vehicles')
        catalogs.add_catalog('PedestrianCatalog','../catalogs/pedestrians')
        scenario = xosc.Scenario('dsc_scenario','blender_dsc',xosc.ParameterDeclarations(),
            entities,storyboard,road_network,catalogs, osc_minor_version=3)
        scenario.write_xml(str(xosc_path))
        try:
            write_node_storyboard(xosc_path)
        except ValueError as error:
            self.report({'ERROR'}, str(error))
            return False

    def get_element_type_by_id(self, id):
        '''
            Return element type of an OpenDRIVE element with given ID
        '''
        for obj in bpy.data.collections['OpenDRIVE'].objects:
            if obj.name.startswith('road'):
                if obj['id_odr'] == id:
                    return xodr.ElementType.road
            elif obj.name.startswith('junction'):
                if obj['id_odr'] == id:
                    return xodr.ElementType.junction
            elif obj.name.startswith('direct_junction'):
                if obj['id_odr'] == id:
                    return xodr.ElementType.junction

    def get_road_by_id(self, roads, id):
        '''
            Return road with given ID
        '''
        for road in roads:
            if road.id == id:
                return road
        print('WARNING: No road with ID {} found. Maybe a junction?'.format(id))
        return None

    def get_road_mark(self, marking_type, weight, color, width=0.12,
                      line_length=0.0, line_space=0.0):
        '''
            Return road mark based on object lane parameters.
        '''
        if marking_type == 'none':
            # Make sure to not set a 'none' marking type
            return xodr.RoadMark(mapping_road_mark_type['none'])
        else:
            road_mark = xodr.RoadMark(marking_type=mapping_road_mark_type[marking_type],
                                      color=mapping_road_mark_color[color],
                                      marking_weight=mapping_road_mark_weight[weight])
            if width > 0.0:
                width = helpers.round_float_property(width)
                # Use the <type><line> element to define the road mark width
                if marking_type == 'broken':
                    line = xodr.RoadLine(width=width, length=line_length,
                                         space=line_space, toffset=0, soffset=0)
                else:
                    # solid and other types
                    line = xodr.RoadLine(width=width, length=0, space=0,
                                         toffset=0, soffset=0)
                road_mark.add_specific_road_line(line)
            return road_mark

    def add_lane_height(self, lane, lane_type, height_inner, height_curb):
        '''
            Add the height record lifting a lane above the road surface and
            return the height of its outer edge. A curb lane lifts all lanes
            behind it, all other lanes keep the height they are lifted to.

            OpenDRIVE interpolates linearly between the inner and the outer
            height of a lane, hence a curb with different inner and outer
            heights would describe a diagonal face. To get the vertical face of
            a square curb (form B) the whole curb lane is put on the raised
            level instead, which turns the lane border towards the road into a
            height step, just like in the generated mesh.
        '''
        if lane_type == 'curb':
            height_outer = height_inner + height_curb
            height_inner = height_outer
        else:
            height_outer = height_inner
        if height_inner != 0.0 or height_outer != 0.0:
            lane.add_height(helpers.round_float_property(height_inner),
                            helpers.round_float_property(height_outer))
        return height_outer

    def add_lane_road_mark(self, lane, mark, obj, lane_id):
        mark_range = obj.get('road_mark_ranges', {}).get(str(lane_id))
        solid_range = obj.get('road_mark_solid_ranges', {}).get(str(lane_id))
        if mark_range is None and solid_range is None:
            lane.add_roadmark(mark)
            return
        start, end = mark_range if mark_range is not None else (0.0, obj['geometry_total_length'])
        if end <= start:
            lane.add_roadmark(xodr.RoadMark(xodr.RoadMarkType.none))
            return
        if start > 0.0:
            lane.add_roadmark(xodr.RoadMark(xodr.RoadMarkType.none))
        if solid_range is not None:
            solid_start, solid_end = solid_range
            side = 'left' if lane_id > 0 else 'right'
            prefix = f'lanes_{side}_road_mark_' if lane_id else 'lane_center_road_mark_'

            def marking_property(name):
                if lane_id:
                    return obj[prefix + name + 's'][abs(lane_id) - 1]
                return obj[prefix + name]

            if start < solid_start:
                mark.soffset = start
                lane.add_roadmark(mark)
            solid = self.get_road_mark('solid', marking_property('weight'),
                                       marking_property('color'), marking_property('width'))
            solid.soffset = solid_start
            lane.add_roadmark(solid)
            if solid_end < end:
                broken = self.get_road_mark('broken', marking_property('weight'),
                    marking_property('color'), marking_property('width'),
                    obj.get('road_mark_line_length', 3.0), obj.get('road_mark_line_space', 6.0))
                broken.soffset = solid_end
                lane.add_roadmark(broken)
        else:
            mark.soffset = start
            lane.add_roadmark(mark)
        if end < obj['geometry_total_length']:
            lane.add_roadmark(xodr.RoadMark(xodr.RoadMarkType.none, soffset=end))

    def create_lanes(self, obj):
        lanes = xodr.Lanes()
        road_mark_line_length = obj.get('road_mark_line_length', 3.0)
        road_mark_line_space = obj.get('road_mark_line_space', 6.0)
        height_curb = helpers.round_float_property(obj.get('height_curb', 0.0))
        road_mark = self.get_road_mark(obj['lane_center_road_mark_type'],
                                       obj['lane_center_road_mark_weight'],
                                       obj['lane_center_road_mark_color'],
                                       obj['lane_center_road_mark_width'],
                                       road_mark_line_length,
                                       road_mark_line_space)
        lane_center = xodr.Lane()
        self.add_lane_road_mark(lane_center, road_mark, obj, 0)
        lanesection = xodr.LaneSection(0,lane_center)
        # Lane heights accumulate from the road center outwards
        height_left = 0.0
        height_right = 0.0
        for idx in range(obj['lanes_left_num']):
            a,b,c,d = self.get_lane_width_coefficients(obj['lanes_left_widths_start'][idx],
                obj['lanes_left_widths_end'][idx], obj['geometry_total_length'])
            lane = xodr.Lane(lane_type=mapping_lane_type[obj['lanes_left_types'][idx]],
                a=a, b=b, c=c, d=d)
            road_mark = self.get_road_mark(obj['lanes_left_road_mark_types'][idx],
                                           obj['lanes_left_road_mark_weights'][idx],
                                           obj['lanes_left_road_mark_colors'][idx],
                                           obj['lanes_left_road_mark_widths'][idx],
                                           road_mark_line_length,
                                           road_mark_line_space)
            self.add_lane_road_mark(lane, road_mark, obj, idx + 1)
            height_left = self.add_lane_height(lane, obj['lanes_left_types'][idx],
                                               height_left, height_curb)
            lanesection.add_left_lane(lane)
        for idx in range(obj['lanes_right_num']):
            a,b,c,d = self.get_lane_width_coefficients(obj['lanes_right_widths_start'][idx],
                obj['lanes_right_widths_end'][idx], obj['geometry_total_length'])
            lane = xodr.Lane(lane_type=mapping_lane_type[obj['lanes_right_types'][idx]],
                a=a, b=b, c=c, d=d)
            road_mark = self.get_road_mark(obj['lanes_right_road_mark_types'][idx],
                                           obj['lanes_right_road_mark_weights'][idx],
                                           obj['lanes_right_road_mark_colors'][idx],
                                           obj['lanes_right_road_mark_widths'][idx],
                                           road_mark_line_length,
                                           road_mark_line_space)
            self.add_lane_road_mark(lane, road_mark, obj, -idx - 1)
            height_right = self.add_lane_height(lane, obj['lanes_right_types'][idx],
                                                height_right, height_curb)
            lanesection.add_right_lane(lane)
        lanes.add_lanesection(lanesection)
        lanes.add_laneoffset(xodr.LaneOffset(0,
            helpers.round_float_property(obj['lane_offset_coefficients']['a']),
            helpers.round_float_property(obj['lane_offset_coefficients']['b'] / obj['geometry_total_length']),
            helpers.round_float_property(obj['lane_offset_coefficients']['c'] / obj['geometry_total_length']**2),
            helpers.round_float_property(obj['lane_offset_coefficients']['d'] / obj['geometry_total_length']**3)))

        return lanes

    def get_lane_width_coefficients(self, width_start, width_end, length_road):
        '''
            Return coefficients a, b, c, d for lane width polynomial
        '''
        if width_start == width_end:
            a = width_start
            b = 0.0
            c = 0.0
            d = 0.0
        else:
            a = width_start
            b = 0.0
            c = 3.0 / length_road**2 * (width_end - width_start)
            d = -2.0 / length_road**3 * (width_end - width_start)
        return helpers.round_float_property(a), b, \
            helpers.round_float_property(c), helpers.round_float_property(d)

    def link_lanes(self, roads):
        '''
            Create lane links for all roads.
        '''
        # TODO: Improve performance by exploiting symmetry, e.g., check for existing links
        for road in roads:
            road_obj = helpers.get_object_xodr_by_id(road.id)
            if road.predecessor:
                road_pre = self.get_road_by_id(roads, road.predecessor.element_id)
                if road_pre:
                    road_obj_pre = helpers.get_object_xodr_by_id(road.predecessor.element_id)
                    # Check if we are connected to beginning or end of the other road
                    if road_obj['link_predecessor_cp_l'] == 'cp_start_l':
                        lane_ids_road, lanes_ids_road_pre = \
                            self.get_lanes_ids_to_link(road_obj, 'cp_start_l', road_obj_pre, 'cp_start_l')
                    elif road_obj['link_predecessor_cp_l'] == 'cp_end_l':
                        lane_ids_road, lanes_ids_road_pre = \
                            self.get_lanes_ids_to_link(road_obj, 'cp_start_l', road_obj_pre, 'cp_end_l')
                    xodr.create_lane_links_from_ids(road, road_pre, lane_ids_road, lanes_ids_road_pre)
            if road.successor:
                road_suc = self.get_road_by_id(roads, road.successor.element_id)
                if road_suc:
                    road_obj_suc = helpers.get_object_xodr_by_id(road.successor.element_id)
                    # Check if we are connected to beginning or end of the other road
                    if road_obj['link_successor_cp_l'] == 'cp_start_l':
                        lane_ids_road, lanes_ids_road_suc = \
                            self.get_lanes_ids_to_link(road_obj, 'cp_end_l', road_obj_suc, 'cp_start_l')
                    elif road_obj['link_successor_cp_l'] == 'cp_end_l':
                        lane_ids_road, lanes_ids_road_suc = \
                            self.get_lanes_ids_to_link(road_obj, 'cp_end_l', road_obj_suc, 'cp_end_l')
                    xodr.create_lane_links_from_ids(road, road_suc, lane_ids_road, lanes_ids_road_suc)

    def get_non_zero_lane_ids(self, road_obj, cp_type):
        '''
            Return the non zero width lane ids for a road's end.
        '''
        non_zero_lane_idxs_left = []
        non_zero_lane_idxs_right = []
        if not road_obj:
            return non_zero_lane_idxs_left, non_zero_lane_idxs_right
        # Go through left lanes
        for lane_idx in range(road_obj['lanes_left_num']):
            if cp_type == 'cp_end_l' or cp_type == 'cp_end_r':
                if road_obj['lanes_left_widths_end'][lane_idx] != 0.0:
                    non_zero_lane_idxs_left.append(road_obj['lanes_left_num']-lane_idx)
            if cp_type == 'cp_start_l' or cp_type == 'cp_start_r':
                if road_obj['lanes_left_widths_start'][lane_idx] != 0.0:
                    non_zero_lane_idxs_left.append(road_obj['lanes_left_num']-lane_idx)
        # Go through right lanes
        for lane_idx in range(road_obj['lanes_right_num']):
            if cp_type == 'cp_end_l' or cp_type == 'cp_end_r':
                if road_obj['lanes_right_widths_end'][lane_idx] != 0.0:
                    non_zero_lane_idxs_right.append(-lane_idx-1)
            if cp_type == 'cp_start_l' or cp_type == 'cp_start_r':
                if road_obj['lanes_right_widths_start'][lane_idx] != 0.0:
                    non_zero_lane_idxs_right.append(-lane_idx-1)
        return non_zero_lane_idxs_left, non_zero_lane_idxs_right

    def match_lane_ids(self, non_zero_lane_ids_in_left, non_zero_lane_ids_in_right,
                       non_zero_lane_ids_out_left, non_zero_lane_ids_out_right,
                       pair_id_in, heads_on):
        '''
            Match lane ids between two roads with potentially unequal number of
            lane IDs, based on a known pair lane ID on in road. The pair_id can
            not be a lane with non-zero width except for the center lane (ID=0).
        '''
        lane_ids_in = []
        lane_ids_out = []
        # Find index of pair elements
        if pair_id_in == 0:
            # Left lanes
            if len(non_zero_lane_ids_in_left) == len(non_zero_lane_ids_out_left):
                lane_ids_in = lane_ids_in + non_zero_lane_ids_in_left
                lane_ids_out = lane_ids_out + non_zero_lane_ids_out_left
            elif len(non_zero_lane_ids_in_left) > len(non_zero_lane_ids_out_left):
                lane_ids_in = lane_ids_in + non_zero_lane_ids_in_left[:len(non_zero_lane_ids_out_left)]
                lane_ids_out = lane_ids_out + non_zero_lane_ids_out_left
            elif len(non_zero_lane_ids_in_left) < len(non_zero_lane_ids_out_left):
                lane_ids_in = lane_ids_in + non_zero_lane_ids_in_left
                lane_ids_out = lane_ids_out + non_zero_lane_ids_out_left[:len(non_zero_lane_ids_in_left)]
            # Right lanes
            if len(non_zero_lane_ids_in_right) == len(non_zero_lane_ids_out_right):
                lane_ids_in = lane_ids_in + non_zero_lane_ids_in_right
                lane_ids_out = lane_ids_out + non_zero_lane_ids_out_right
            elif len(non_zero_lane_ids_in_right) > len(non_zero_lane_ids_out_right):
                lane_ids_in = lane_ids_in + non_zero_lane_ids_in_right[:len(non_zero_lane_ids_out_right)]
                lane_ids_out = lane_ids_out + non_zero_lane_ids_out_right
            elif len(non_zero_lane_ids_in_right) < len(non_zero_lane_ids_out_right):
                lane_ids_in = lane_ids_in + non_zero_lane_ids_in_right
                lane_ids_out = lane_ids_out + non_zero_lane_ids_out_right[:len(non_zero_lane_ids_in_right)]
        else:
            if pair_id_in > 0:
                # Left lanes
                pair_idx_in = non_zero_lane_ids_in_left.index(pair_id_in)
                non_zero_lane_ids_in_left_cropped = non_zero_lane_ids_in_left[pair_idx_in:]
                if len(non_zero_lane_ids_in_left_cropped) == len(non_zero_lane_ids_out_left):
                    lane_ids_in = lane_ids_in + non_zero_lane_ids_in_left
                    lane_ids_out = lane_ids_out + non_zero_lane_ids_out_left
                elif len(non_zero_lane_ids_in_left_cropped) > len(non_zero_lane_ids_out_left):
                    lane_ids_in = lane_ids_in + non_zero_lane_ids_in_left[:len(non_zero_lane_ids_out_left)]
                    lane_ids_out = lane_ids_out + non_zero_lane_ids_out_left
                elif len(non_zero_lane_ids_in_left_cropped) < len(non_zero_lane_ids_out_left):
                    lane_ids_in = lane_ids_in + non_zero_lane_ids_in_left
                    lane_ids_out = lane_ids_out + non_zero_lane_ids_out_left[:len(non_zero_lane_ids_in_left)]
            else:
                # Right lanes
                pair_idx_in = non_zero_lane_ids_in_right.index(pair_id_in)
                non_zero_lane_ids_in_right_cropped = non_zero_lane_ids_in_right[pair_idx_in:]
                if len(non_zero_lane_ids_in_right_cropped) == len(non_zero_lane_ids_out_right):
                    lane_ids_in = lane_ids_in + non_zero_lane_ids_in_right_cropped
                    lane_ids_out = lane_ids_out + non_zero_lane_ids_out_right
                elif len(non_zero_lane_ids_in_right_cropped) > len(non_zero_lane_ids_out_right):
                    lane_ids_in = lane_ids_in + non_zero_lane_ids_in_right_cropped[:len(non_zero_lane_ids_out_right)]
                    lane_ids_out = lane_ids_out + non_zero_lane_ids_out_right
                elif len(non_zero_lane_ids_in_right_cropped) < len(non_zero_lane_ids_out_right):
                    lane_ids_in = lane_ids_in + non_zero_lane_ids_in_right_cropped
                    lane_ids_out = lane_ids_out + non_zero_lane_ids_out_right[:len(non_zero_lane_ids_in_right_cropped)]

        return lane_ids_in, lane_ids_out

    def get_lanes_ids_to_link(self, road_obj_in, cp_type_in, road_obj_out, cp_type_out):
        '''
            Get the lane IDs with non-zero lane width which should be linked.
            Pair non-split roads based on center lane. If a split road is given
            assume it is for the "in" road. Split roads are either paired based
            on center lane or based on split lane index. Split to split
            connections are currently not supported.
        '''
        non_zero_lane_ids_in_left, non_zero_lane_ids_in_right = self.get_non_zero_lane_ids(road_obj_in, cp_type_in)
        non_zero_lane_ids_out_left, non_zero_lane_ids_out_right = self.get_non_zero_lane_ids(road_obj_out, cp_type_out)

        # If roads are connected heads on flip road out lanes
        if (cp_type_in.startswith('cp_start') and cp_type_out.startswith('cp_start')) or \
           (cp_type_in.startswith('cp_end') and cp_type_out.startswith('cp_end')):
            non_zero_lane_ids_out_left, non_zero_lane_ids_out_right = \
                non_zero_lane_ids_out_right[::-1], non_zero_lane_ids_out_left[::-1]
            heads_on = True
        else:
            heads_on = False

        # Set pair ID for non split roads (center lane matching)
        pair_id_in = 0
        # Check if road is split and pairing is not with center lane
        if road_obj_in['road_split_type'] == 'start' and cp_type_in.startswith('cp_start') \
            or road_obj_in['road_split_type'] == 'end' and cp_type_in.startswith('cp_end'):
            # Check if pair lane is the center lane or towards the right
            if cp_type_in == 'cp_end_l' or cp_type_in == 'cp_start_l':
                if road_obj_in['lanes_left_num'] >= road_obj_in['road_split_lane_idx']:
                    pair_id_in = road_obj_in['lanes_left_num'] - (road_obj_in['road_split_lane_idx'] - 1)
            elif cp_type_in == 'cp_end_r' or cp_type_in == 'cp_start_r':
                if road_obj_in['lanes_left_num'] < road_obj_in['road_split_lane_idx']:
                    pair_id_in = -(road_obj_in['road_split_lane_idx'] - (road_obj_in['lanes_left_num'] - 1))
        ids_in, ids_out = self.match_lane_ids(non_zero_lane_ids_in_left, non_zero_lane_ids_in_right,
                                              non_zero_lane_ids_out_left, non_zero_lane_ids_out_right,
                                              pair_id_in, heads_on)
        return [ids_in, ids_out]

    def calculate_trajectory_values(self, obj, speed):
        backwards = []
        if 'trajectory_backwards' in obj:
            backwards = json.loads(obj['trajectory_backwards'])
        times = [0]
        for idx in range(len(obj.data.vertices)-1):
            distance = (obj.data.vertices[idx].co - obj.data.vertices[idx+1].co).length
            times.append(times[idx] + distance/speed)
        positions = []
        for idx, vert in enumerate(obj.data.vertices):
            vert_global = obj.matrix_world @ vert.co
            if idx == 0:
                vert_global_next = obj.matrix_world @ obj.data.vertices[idx+1].co
                vec_hdg_after = Vector(vert_global_next - vert_global)
                heading = vec_hdg_after.to_2d().angle_signed(Vector((1.0, 0.0)))
            elif idx < len(obj.data.vertices)-1:
                vert_global_next = obj.matrix_world @ obj.data.vertices[idx+1].co
                vert_global_last = obj.matrix_world @ obj.data.vertices[idx-1].co
                vec_hdg_before = Vector(vert_global - vert_global_last)
                vec_hdg_after = Vector(vert_global_next - vert_global)
                vec_avg = vec_hdg_before + vec_hdg_after
                if vec_avg.length == 0:
                    heading = vec_hdg_after.to_2d().angle_signed(Vector((1.0, 0.0)))
                else:
                    heading = (vec_hdg_before + vec_hdg_after).to_2d().angle_signed(Vector((1.0, 0.0)))
            else:
                vert_global_last = obj.matrix_world @ obj.data.vertices[idx-1].co
                vec_hdg_before = Vector(vert_global - vert_global_last)
                heading = vec_hdg_before.to_2d().angle_signed(Vector((1.0, 0.0)))
            if idx < len(backwards) and backwards[idx]:
                heading += pi
            positions.append(xosc.WorldPosition(vert_global.x, vert_global.y, vert_global.z, heading))
        return times, positions

    def add_elevation_profiles(self, obj, road):
        '''
            Add elevation profiles to road
        '''
        z_global = obj['geometry'][0]['point_start'][2]
        length_previous = 0
        for geometry_section in obj['geometry']:
            for profile in geometry_section['elevation']:
                # Shift each elevation profile to start at s=0 (use substitution)
                # SageMath code:
                #   sage: s, a, b, c, d, h, shift = var('s, a, b, c, d, h, shift');
                #   sage: eq = (a + b * s + c * s^2 + d * s^3 == h);
                #   sage: eq.substitute(s=s+shift).expand()
                shift = profile['s_section']
                a = profile['a'] + z_global
                b = profile['b']
                c = profile['c']
                d = profile['d']
                a_shifted = a + b * shift + c * shift**2 + d * shift**3
                b_shifted = b + 2 * c * shift + 3 * d * shift**2
                c_shifted = c + 3 * d * shift
                d_shifted = d
                road.add_elevation(shift + length_previous, a_shifted, b_shifted, c_shifted, d_shifted)
            length_previous += geometry_section['length']

    def add_junction_roads_elevation(self, junction_roads, elevation_level):
        for road in junction_roads:
            road.add_elevation(s=0, a=elevation_level, b=0, c=0, d=0)

    def add_junction_roads_connections_4way(self, incoming_roads, junction_roads, junction_id):
        '''
            Connectin all incoming roads with each other
        '''
        i = 0
        for j in range(len(incoming_roads) - 1):
            for k in range(j + 1, len(incoming_roads)):
                # FIXME this will create problems when a single road is
                # connected to a junction twice
                if incoming_roads[j].predecessor:
                    if incoming_roads[j].predecessor.element_id == junction_id:
                        cp_type_j = xodr.ContactPoint.start
                if incoming_roads[j].successor:
                    if incoming_roads[j].successor.element_id == junction_id:
                        cp_type_j = xodr.ContactPoint.end
                if incoming_roads[k].predecessor:
                    if incoming_roads[k].predecessor.element_id == junction_id:
                        cp_type_k = xodr.ContactPoint.start
                if incoming_roads[k].successor:
                    if incoming_roads[k].successor.element_id == junction_id:
                        cp_type_k = xodr.ContactPoint.end
                # Link incoming with connecting road
                junction_roads[i].add_predecessor(
                    xodr.ElementType.road, incoming_roads[j].id, cp_type_j)
                # FIXME is redundant lane linking needed?
                xodr.create_lane_links(junction_roads[i], incoming_roads[j])
                junction_roads[i].add_successor(
                    xodr.ElementType.road, incoming_roads[k].id, cp_type_k)
                # FIXME is redundant lane linking needed?
                xodr.create_lane_links(junction_roads[i], incoming_roads[k])
                i += 1

    def get_lane_offset(self, road_obj, id_split_road):
        '''
            Return lane offset of road connected to the split road via direct
            junction.
        '''
        for obj_split in bpy.data.collections['OpenDRIVE'].objects:
            if obj_split.name.startswith('road'):
                if obj_split['id_odr'] == id_split_road:
                    if obj_split['link_successor_id_l'] == road_obj['id_odr']:
                        if obj_split['road_split_lane_idx'] < obj_split['lanes_left_num'] + 1:
                            lane_offset = obj_split['lanes_left_num'] - obj_split['road_split_lane_idx'] + 1
                        else:
                            lane_offset = obj_split['lanes_left_num'] - obj_split['road_split_lane_idx']
                    elif obj_split['link_successor_id_r'] == road_obj['id_odr']:
                        # Remove center lane if necessary
                        if obj_split['road_split_lane_idx'] > obj_split['lanes_left_num'] + 1:
                            lane_offset = obj_split['lanes_left_num'] - obj_split['road_split_lane_idx']
                        else:
                            lane_offset = obj_split['lanes_left_num'] - obj_split['road_split_lane_idx'] - 1
                    return lane_offset

    def clean_up_broken_road_links(self, obj):
        '''
            Remove broken links from road objects
        '''
        if obj.name.startswith('road'):
            if 'link_predecessor_id_l' in obj and not helpers.get_object_xodr_by_id(obj['link_predecessor_id_l']):
                self.report({'WARNING'}, 'On Road with ID {} predecessor road with ID {} does not exist. Probably deleted. Removing broken link.'.format(obj['id_odr'], obj['link_predecessor_id_l']))
                del obj['link_predecessor_id_l']
                del obj['link_predecessor_cp_l']
            if 'link_predecessor_id_r' in obj and not helpers.get_object_xodr_by_id(obj['link_predecessor_id_r']):
                self.report({'WARNING'}, 'On Road with ID {} predecessor road with ID {} does not exist. Probably deleted. Removing broken link.'.format(obj['id_odr'], obj['link_predecessor_id_r']))
                del obj['link_predecessor_id_r']
                del obj['link_predecessor_cp_r']
            if 'link_successor_id_l' in obj and not helpers.get_object_xodr_by_id(obj['link_successor_id_l']):
                self.report({'WARNING'}, 'On Road with ID {} successor road with ID {} does not exist. Probably deleted. Removing broken link.'.format(obj['id_odr'], obj['link_successor_id_l']))
                del obj['link_successor_id_l']
                del obj['link_successor_cp_l']
            if 'link_successor_id_r' in obj and not helpers.get_object_xodr_by_id(obj['link_successor_id_r']):
                self.report({'WARNING'}, 'On Road with ID {} successor road with ID {} does not exist. Probably deleted. Removing broken link.'.format(obj['id_odr'], obj['link_successor_id_r']))
                del obj['link_successor_id_r']
                del obj['link_successor_cp_r']
        return

