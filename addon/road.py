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
from mathutils import Vector

from . import helpers


def filter_asphalt_faces(faces, materials):
    '''
        Remove asphalt faces and remap material face indices to the filtered mesh.
    '''
    asphalt_face_indices = set(materials.get('asphalt', []))
    material_face_indices = {
        material: set(face_indices)
        for material, face_indices in materials.items()
    }
    filtered_faces = []
    filtered_materials = {material: [] for material in materials}
    for face_index, face in enumerate(faces):
        if face_index in asphalt_face_indices:
            continue
        filtered_index = len(filtered_faces)
        filtered_faces.append(face)
        for material, face_indices in material_face_indices.items():
            if face_index in face_indices:
                filtered_materials[material].append(filtered_index)
                break
    return filtered_faces, filtered_materials


class road:

    def __init__(self, context, road_type, geometry, geometry_solver, *, road_properties=None):
        self.road_mark_ranges = {}
        self.road_mark_solid_ranges = {}
        self.context = context
        self.road_type = road_type
        self.geometry = geometry
        self.geometry_solver = geometry_solver
        self.road_properties = road_properties
        self.params = {}

    def create_object_3d(self, context, params_input):
        '''
            Create the 3d Blender road object
        '''
        valid, mesh_road, matrix_world, materials = self.update_params_get_mesh(context,
            params_input, wireframe=False)
        if not valid:
            return None
        else:
            # Create road object
            id_obj = helpers.get_new_id_opendrive(context)
            mesh_road.name = self.road_type + '_' + str(id_obj)
            obj = bpy.data.objects.new(mesh_road.name, mesh_road)
            obj.matrix_world = matrix_world
            helpers.link_object_opendrive(context, obj)

            # Assign materials
            helpers.assign_materials(obj)
            for idx in range(len(obj.data.polygons)):
                if idx in materials['road_mark_white']:
                    obj.data.polygons[idx].material_index = \
                        helpers.get_material_index(obj, 'road_mark_white')
                elif idx in materials['grass']:
                    obj.data.polygons[idx].material_index = \
                        helpers.get_material_index(obj, 'grass')
                elif idx in materials['curb']:
                    obj.data.polygons[idx].material_index = \
                        helpers.get_material_index(obj, 'road_curb')
                elif idx in materials['border']:
                    obj.data.polygons[idx].material_index = \
                        helpers.get_material_index(obj, 'road_border')
                elif idx in materials['walking']:
                    obj.data.polygons[idx].material_index = \
                        helpers.get_material_index(obj, 'road_walking')
                elif idx in materials['road_mark_yellow']:
                    obj.data.polygons[idx].material_index = \
                        helpers.get_material_index(obj, 'road_mark_yellow')
                elif idx in materials['guard_rail_metal']:
                    obj.data.polygons[idx].material_index = \
                        helpers.get_material_index(obj, 'guard_rail_metal')
                else:
                    obj.data.polygons[idx].material_index = \
                        helpers.get_material_index(obj, 'road_asphalt')
            # Remove double vertices from road lanes and lane lines to simplify mesh
            helpers.remove_duplicate_vertices(context, obj)
            # Make it active for the user to see what he created last
            helpers.select_activate_object(context, obj)

            # Convert the ngons to tris and quads to get a defined surface for elevated roads
            helpers.triangulate_quad_mesh(obj)

            # Metadata
            obj['dsc_category'] = 'OpenDRIVE'
            obj['dsc_type'] = self.road_type

            # Number lanes which split to the left side at road end
            obj['road_split_lane_idx'] = self.params['road_split_lane_idx']

            # Remember connecting points for road snapping
            if self.params['road_split_type'] == 'start':
                obj['cp_start_l'], obj['cp_start_r'] = self.get_split_cps()
                obj['cp_end_l'] = self.geometry.sections[-1]['point_end']
                obj['cp_end_r'] = self.geometry.sections[-1]['point_end']
            elif self.params['road_split_type'] == 'end':
                obj['cp_start_l'] = self.geometry.sections[0]['point_start']
                obj['cp_start_r'] = self.geometry.sections[0]['point_start']
                obj['cp_end_l'], obj['cp_end_r']= self.get_split_cps()
            else:
                obj['cp_start_l'] = self.geometry.sections[0]['point_start']
                obj['cp_start_r'] = self.geometry.sections[0]['point_start']
                obj['cp_end_l'] = self.geometry.sections[-1]['point_end']
                obj['cp_end_r'] = self.geometry.sections[-1]['point_end']

            # A road split needs to create an OpenDRIVE direct junction
            obj['road_split_type'] = self.params['road_split_type']
            if self.params['road_split_type'] != 'none':
                direct_junction_id = helpers.get_new_id_opendrive(context)
                direct_junction_name = 'direct_junction' + '_' + str(direct_junction_id)
                obj_direct_junction = bpy.data.objects.new(direct_junction_name, None)
                obj_direct_junction.empty_display_type = 'PLAIN_AXES'
                if self.params['road_split_lane_idx'] > self.params['lanes_left_num']:
                    if self.params['road_split_type'] == 'start':
                        obj_direct_junction.location = obj['cp_start_r']
                    else:
                        obj_direct_junction.location = obj['cp_end_r']
                else:
                    if self.params['road_split_type'] == 'start':
                        obj_direct_junction.location = obj['cp_start_l']
                    else:
                        obj_direct_junction.location = obj['cp_end_l']
                # FIXME also add rotation based on road heading and slope
                helpers.link_object_opendrive(context, obj_direct_junction)
                obj_direct_junction['id_odr'] = direct_junction_id
                obj_direct_junction['dsc_category'] = 'OpenDRIVE'
                obj_direct_junction['dsc_type'] = 'junction_direct'
                if self.params['road_split_type'] == 'start':
                    obj['id_direct_junction_start'] = direct_junction_id
                else:
                    obj['id_direct_junction_end'] = direct_junction_id

            # Set OpenDRIVE custom properties
            obj['id_odr'] = id_obj

            obj['geometry'] = self.geometry.sections
            obj['geometry_total_length'] = self.geometry.total_length
            if self.geometry.sections[0]['curve_type'] == 'spiral_triple':
                # Store parameters for sub sections
                obj['geometry_subsections'] = [ section_curve.get_segment_params() for section_curve in self.geometry.section_curves ]
            obj['lane_offset_coefficients'] = self.geometry.lane_offset_coefficients

            obj['lanes_left_num'] = self.params['lanes_left_num']
            obj['lanes_right_num'] = self.params['lanes_right_num']
            obj['lanes_left_types'] = self.params['lanes_left_types']
            obj['lanes_right_types'] = self.params['lanes_right_types']
            obj['lanes_left_widths_start'] = self.params['lanes_left_widths_start']
            obj['lanes_left_widths_end'] = self.params['lanes_left_widths_end']
            obj['lanes_right_widths_start'] = self.params['lanes_right_widths_start']
            obj['lanes_right_widths_end'] = self.params['lanes_right_widths_end']
            obj['lanes_left_road_mark_types'] = self.params['lanes_left_road_mark_types']
            obj['lanes_left_road_mark_weights'] = self.params['lanes_left_road_mark_weights']
            obj['lanes_left_road_mark_widths'] = self.params['lanes_left_road_mark_widths']
            obj['lanes_left_road_mark_colors'] = self.params['lanes_left_road_mark_colors']
            obj['lanes_right_road_mark_types'] = self.params['lanes_right_road_mark_types']
            obj['lanes_right_road_mark_weights'] = self.params['lanes_right_road_mark_weights']
            obj['lanes_right_road_mark_widths'] = self.params['lanes_right_road_mark_widths']
            obj['lanes_right_road_mark_colors'] = self.params['lanes_right_road_mark_colors']
            obj['lane_center_road_mark_type'] = self.params['lane_center_road_mark_type']
            obj['lane_center_road_mark_weight'] = self.params['lane_center_road_mark_weight']
            obj['lane_center_road_mark_width'] = self.params['lane_center_road_mark_width']
            obj['lane_center_road_mark_color'] = self.params['lane_center_road_mark_color']
            obj['lanes_left_guard_rails'] = self.params['lanes_left_guard_rails']
            obj['lanes_right_guard_rails'] = self.params['lanes_right_guard_rails']
            obj['lanes_left_guard_rail_lateral_offsets'] = self.params['lanes_left_guard_rail_lateral_offsets']
            obj['lanes_right_guard_rail_lateral_offsets'] = self.params['lanes_right_guard_rail_lateral_offsets']
            obj['road_mark_line_length'] = self.params['road_mark_line_length']
            obj['road_mark_line_space'] = self.params['road_mark_line_space']
            if self.road_mark_ranges:
                obj['road_mark_ranges'] = self.road_mark_ranges
            if self.road_mark_solid_ranges:
                obj['road_mark_solid_ranges'] = self.road_mark_solid_ranges
            obj['height_curb'] = self.params['height_curb']

            return obj

    def update_params_get_mesh(self, context, params_input, wireframe):
        '''
            Calculate and return the vertices, edges, faces and parameters to create a road mesh.
            Optional road_mark_ranges maps signed OpenDRIVE lane IDs to (start_s, end_s)
            in meters. None means the road end; a negative end_s is measured from that end.
        '''
        if self.road_properties is not None:
            road_props = self.road_properties
        elif self.road_type == 'junction_connecting_road':
            road_props = context.scene.dsc_properties.connecting_road_properties
        else:
            road_props = context.scene.dsc_properties.road_properties
        self.set_lane_params(road_props)
        lanes = road_props.lanes
        road_mark_line_length = road_props.road_mark_line_length
        road_mark_line_space = road_props.road_mark_line_space
        # Update parameters based on selected points
        self.geometry.update(params_input, self.params['lane_offset_start'], self.params['lane_offset_end'],self.geometry_solver)
        if self.geometry.sections[-1]['valid'] == False:
            valid = False
            return valid, None, None, []
        length = self.geometry.total_length
        self.road_mark_ranges = {}
        for lane_id, (start, end) in params_input.get('road_mark_ranges', {}).items():
            if end is None:
                end = length
            elif end < 0.0:
                end += length
            self.road_mark_ranges[str(lane_id)] = (
                min(max(start, 0.0), length), min(max(end, 0.0), length))
        self.road_mark_solid_ranges = {}
        for lane_id, (solid_start, solid_end) in params_input.get('road_mark_solid_ranges', {}).items():
            lane_id = str(lane_id)
            start, end = self.road_mark_ranges.get(lane_id, (0.0, length))
            solid_start, solid_end = max(start, solid_start), min(end, solid_end)
            if solid_start < solid_end:
                self.road_mark_solid_ranges[lane_id] = (solid_start, solid_end)
        # Get values in t and s direction where the faces of the road start and end
        strips_s_boundaries = self.get_strips_s_boundaries(lanes, road_mark_line_length, road_mark_line_space)
        # Calculate meshes for Blender
        road_sample_points = self.get_road_sample_points(lanes, strips_s_boundaries)
        vertices, edges, faces = self.get_road_vertices_edges_faces(road_sample_points)
        materials = self.get_face_materials(lanes, strips_s_boundaries)
        if self.road_type == 'junction_connecting_road' and not wireframe:
            # The junction area already supplies asphalt beneath driving
            # connectors. Keep only non-asphalt surfaces (e.g. curb/walking)
            # to prevent z-fighting inside the junction.
            faces, materials = filter_asphalt_faces(faces, materials)
            if params_input.get('connector_paint_only'):
                used_vertices = sorted({idx for face in faces for idx in face})
                remap = {idx: new_idx for new_idx, idx in enumerate(used_vertices)}
                vertices = [vertices[idx] for idx in used_vertices]
                faces = [[remap[idx] for idx in face] for face in faces]
                edges = []
        # Add guard rail geometry
        road_face_count = len(faces)
        gr_verts, gr_edges, gr_faces, gr_num_faces = \
            self.get_guard_rail_geometry(len(vertices))
        vertices += gr_verts
        edges += gr_edges
        faces += gr_faces
        materials['guard_rail_metal'] = list(range(road_face_count, road_face_count + gr_num_faces))

        if wireframe:
            # Transform start and end point to local coordinate system then add
            # a vertical edge down to the xy-plane to make elevation profile
            # more easily visible
            point_start = (self.geometry.sections[0]['point_start'])
            point_start_local = (0.0, 0.0, 0.0)
            point_start_bottom = (0.0, 0.0, -point_start.z)
            point_end = self.geometry.sections[-1]['point_end']
            point_end_local = self.geometry.matrix_world.inverted() @ point_end
            point_end_local.z = point_end.z - point_start.z
            point_end_bottom = (point_end_local.x, point_end_local.y, -point_start.z)
            vertices += [point_start_local[:], point_start_bottom, point_end_local[:], point_end_bottom]
            edges += [[len(vertices)-1, len(vertices)-2], [len(vertices)-3, len(vertices)-4]]

        # Create blender mesh
        mesh = bpy.data.meshes.new('temp_road')
        if not wireframe:
            mesh.from_pydata(vertices, edges, faces)
        else:
            mesh.from_pydata(vertices, edges, [])
        valid = True
        return valid, mesh, self.geometry.matrix_world, materials

    def calculate_lane_offset_start_end_in_m(self, lane_offset, lanes_left_width, lanes_right_width):
        '''
            Calculate lane offset in [m] based on lane widths.
        '''
        lane_offset_m = 0.0
        if lane_offset == 0:
            return lane_offset_m
        if lane_offset < 0:
            for i in range(len(lanes_left_width)):
                if i < abs(lane_offset):
                    lane_offset_m -= lanes_left_width[i]
        else:
            for i in range(len(lanes_right_width)):
                if i < lane_offset:
                    lane_offset_m += lanes_right_width[i]
        return lane_offset_m

    def set_lane_params(self, road_properties):
        '''
            Set the lane parameters dictionary for later export.
        '''
        # Float properties are stored with single precision, round them to
        # avoid values like 0.15000000596046448 in the mesh and the export
        self.params = {'lanes_left_num': road_properties.num_lanes_left,
                       'lanes_right_num': road_properties.num_lanes_right,
                       'lanes_left_widths_start': [],
                       'lanes_left_widths_end': [],
                       'lanes_right_widths_start': [],
                       'lanes_right_widths_end': [],
                       'lanes_left_types': [],
                       'lanes_right_types': [],
                       'lanes_left_road_mark_types': [],
                       'lanes_left_road_mark_weights': [],
                       'lanes_left_road_mark_widths': [],
                       'lanes_left_road_mark_colors': [],
                       'lanes_right_road_mark_types': [],
                       'lanes_right_road_mark_weights': [],
                       'lanes_right_road_mark_widths': [],
                       'lanes_right_road_mark_colors': [],
                       'lanes_left_guard_rails': [],
                       'lanes_right_guard_rails': [],
                       'lanes_left_guard_rail_lateral_offsets': [],
                       'lanes_right_guard_rail_lateral_offsets': [],
                       'lane_center_road_mark_type': [],
                       'lane_center_road_mark_weight': [],
                       'lane_center_road_mark_width': [],
                       'lane_center_road_mark_color': [],
                       'height_curb': helpers.round_float_property(road_properties.height_curb),
                       'lane_offset_start': road_properties.lane_offset_start,
                       'lane_offset_end': road_properties.lane_offset_end,
                       'road_split_type': road_properties.road_split_type,
                       'road_split_lane_idx': road_properties.road_split_lane_idx,
                       'road_mark_line_length': road_properties.road_mark_line_length,
                       'road_mark_line_space': road_properties.road_mark_line_space}
        for idx, lane in enumerate(road_properties.lanes):
            if lane.side == 'left':
                self.params['lanes_left_widths_start'].insert(0, helpers.round_float_property(lane.width_start))
                self.params['lanes_left_widths_end'].insert(0, helpers.round_float_property(lane.width_end))
                self.params['lanes_left_types'].insert(0, lane.type)
                self.params['lanes_left_road_mark_types'].insert(0, lane.road_mark_type)
                self.params['lanes_left_road_mark_weights'].insert(0, lane.road_mark_weight)
                self.params['lanes_left_road_mark_widths'].insert(0, helpers.round_float_property(lane.road_mark_width))
                self.params['lanes_left_road_mark_colors'].insert(0, lane.road_mark_color)
                self.params['lanes_left_guard_rails'].insert(0, lane.guard_rail)
                self.params['lanes_left_guard_rail_lateral_offsets'].insert(0,
                    helpers.round_float_property(lane.guard_rail_lateral_offset))
            elif lane.side == 'right':
                self.params['lanes_right_widths_start'].append(helpers.round_float_property(lane.width_start))
                self.params['lanes_right_widths_end'].append(helpers.round_float_property(lane.width_end))
                self.params['lanes_right_types'].append(lane.type)
                self.params['lanes_right_road_mark_types'].append(lane.road_mark_type)
                self.params['lanes_right_road_mark_weights'].append(lane.road_mark_weight)
                self.params['lanes_right_road_mark_widths'].append(helpers.round_float_property(lane.road_mark_width))
                self.params['lanes_right_road_mark_colors'].append(lane.road_mark_color)
                self.params['lanes_right_guard_rails'].append(lane.guard_rail)
                self.params['lanes_right_guard_rail_lateral_offsets'].append(
                    helpers.round_float_property(lane.guard_rail_lateral_offset))
            else:
                # lane.side == 'center'
                self.params['lane_center_road_mark_type'] = lane.road_mark_type
                self.params['lane_center_road_mark_weight'] = lane.road_mark_weight
                self.params['lane_center_road_mark_width'] = helpers.round_float_property(lane.road_mark_width)
                self.params['lane_center_road_mark_color'] = lane.road_mark_color
        self.params['lane_offset_start'] = self.calculate_lane_offset_start_end_in_m(road_properties.lane_offset_start,
            self.params['lanes_left_widths_start'], self.params['lanes_right_widths_start'])
        self.params['lane_offset_end'] = self.calculate_lane_offset_start_end_in_m(road_properties.lane_offset_end,
            self.params['lanes_left_widths_end'], self.params['lanes_right_widths_end'])

    def get_split_cps(self):
        '''
            Return the two connection points for a split road.
        '''
        t_cp_split = self.road_split_lane_idx_to_t()
        if self.params['road_split_type'] == 'start':
            s = 0.0
            cp_base = self.geometry.sections[0]['point_start']
        else:
            s = self.geometry.total_length
            cp_base = self.geometry.sections[-1]['point_end']
        # Split
        cp_split = self.geometry.matrix_world @ Vector(self.geometry.sample_cross_section(
            s, [t_cp_split], True)[0][0])
        # Check which part of the split contains the center lane, that part
        # gets the contact point on the center lane
        if t_cp_split < 0:
            return cp_base, cp_split
        else:
            return cp_split, cp_base

    def road_split_lane_idx_to_t(self):
        '''
            Convert index of first splitting lane to t coordinate of left/right
            side of the split lane border. Return 0 if there is no split.
        '''
        t_cp_split = 0
        road_split_lane_idx = self.params['road_split_lane_idx']
        # Check if there really is a split
        if self.params['road_split_type'] != 'none':
            # Calculate lane ID from split index
            if self.params['lanes_left_num'] > 0:
                lane_id_split = -1 * (road_split_lane_idx - self.params['lanes_left_num'])
            else:
                lane_id_split = -1 * road_split_lane_idx
            # Calculate t coordinate of split connecting point
            for idx in range(abs(lane_id_split)):
                if lane_id_split > 0:
                    # Do not add lanes with 0 width
                    if self.params['road_split_type'] == 'start' and \
                            self.params['lanes_left_widths_start'][idx] > 0.0:
                        t_cp_split += self.params['lanes_left_widths_start'][idx]
                    elif self.params['road_split_type'] == 'end' and \
                            self.params['lanes_left_widths_end'][idx] > 0.0:
                        t_cp_split += self.params['lanes_left_widths_end'][idx]
                else:
                    # Do not add lanes with 0 width
                    if self.params['road_split_type'] == 'start' and \
                            self.params['lanes_right_widths_start'][idx] > 0.0:
                        t_cp_split -= self.params['lanes_right_widths_start'][idx]
                    elif self.params['road_split_type'] == 'end' and \
                            self.params['lanes_right_widths_end'][idx] > 0.0:
                        t_cp_split -= self.params['lanes_right_widths_end'][idx]
        return t_cp_split

    def get_lane_height_delta(self, lane):
        '''
            Return the height a lane adds between its inner and its outer edge.
            Only curb lanes lift the road surface (up to the sidewalk level).
        '''
        if lane.type == 'curb':
            return self.params['height_curb']
        return 0.0

    def has_vertical_curb_face(self, lane):
        '''
            Return True if the lane needs an additional vertical face at its
            inner edge. Curbs are modelled as a square/vertical curb (form B),
            i.e. the road surface is lifted by a 90 degree face at the inner
            edge of the curb lane and the curb itself has a flat top.
        '''
        return lane.type == 'curb' and self.get_lane_height_delta(lane) > 0.0

    def get_lane_height_offset(self, side, lane_idx):
        '''
            Return the height above the road surface at the inner edge of the
            lane with the given index, counting from the road center outwards.
        '''
        if side == 'left':
            types = self.params['lanes_left_types']
        else:
            types = self.params['lanes_right_types']
        height = 0.0
        for idx in range(min(lane_idx, len(types))):
            if types[idx] == 'curb':
                height += self.params['height_curb']
        return height

    def get_lane_heights(self, lanes):
        '''
            Return list of tuples with the height of the inner and the outer
            edge of each lane above the road surface. Heights accumulate from
            the road center outwards, hence a curb lane also lifts all lanes
            further outside, e.g. a walking lane behind it.
        '''
        heights = [(0.0, 0.0)] * len(lanes)
        # Right lanes are ordered from the center outwards
        height = 0.0
        for idx_lane, lane in enumerate(lanes):
            if lane.side == 'right':
                height_inner = height
                height = height_inner + self.get_lane_height_delta(lane)
                heights[idx_lane] = (height_inner, height)
        # Left lanes are ordered from the outside towards the center
        height = 0.0
        for idx_lane in range(len(lanes) - 1, -1, -1):
            if lanes[idx_lane].side == 'left':
                height_inner = height
                height = height_inner + self.get_lane_height_delta(lanes[idx_lane])
                heights[idx_lane] = (height_inner, height)
        return heights

    def get_strips_t_values(self, lanes, s):
        '''
            Return list of t values of strip borders together with the matching
            list of z offsets above the road surface.
        '''
        t = 0
        t_left_width_total = 0
        t_values = []
        z_values = []
        # Make sure the road has a non-zero length
        if self.geometry.total_length == 0:
            return t_values, z_values
        lane_heights = self.get_lane_heights(lanes)
        # Build up t values lane by lane
        for idx_lane, lane in enumerate(lanes):
            # All strip borders created while stepping through a lane sit on the
            # outer edge of that lane (in -t direction for right, +t for left)
            z_outer = lane_heights[idx_lane][1]
            s_norm = s / self.geometry.total_length
            if lane.width_start == lane.width_end:
                lane_width_s = lane.width_start
            else:
                lane_width_s = lane.width_start + (3.0 * s_norm**2 - 2.0 * s_norm**3) * (lane.width_end - lane.width_start)
            # A curb rises with a vertical (90 degree) face at its inner edge,
            # hence an additional strip border of zero width is inserted there
            if lane.side == 'right' and self.has_vertical_curb_face(lane):
                t_values.append(t)
                z_values.append(z_outer)
            # Add lane width for right side of road BEFORE (in t-direction) road mark lines
            if lane.side == 'right':
                width_left_lines_on_lane = 0.0
                if lanes[idx_lane - 1].road_mark_type != 'none':
                    width_line = lanes[idx_lane - 1].road_mark_width
                    if lanes[idx_lane - 1].road_mark_type == 'solid_solid' or \
                            lanes[idx_lane - 1].road_mark_type == 'solid_broken' or \
                            lanes[idx_lane - 1].road_mark_type == 'broken_solid':
                        width_left_lines_on_lane = width_line * 3.0 / 2.0
                    else:
                        width_left_lines_on_lane = width_line / 2.0
                width_right_lines_on_lane = 0.0
                if lane.road_mark_type != 'none':
                    width_line = lane.road_mark_width
                    if lane.road_mark_type == 'solid_solid' or \
                            lane.road_mark_type == 'solid_broken' or \
                            lane.road_mark_type == 'broken_solid':
                        width_right_lines_on_lane = width_line * 3.0 / 2.0
                    else:
                        width_right_lines_on_lane = width_line / 2.0
                t -= lane_width_s - width_left_lines_on_lane - width_right_lines_on_lane
            # Add road mark lines
            if lane.road_mark_type != 'none':
                width_line = lane.road_mark_width
                if lane.road_mark_type == 'solid_solid' or \
                        lane.road_mark_type == 'solid_broken' or \
                        lane.road_mark_type == 'broken_solid':
                    t_values.append(t)
                    t_values.append(t -       width_line)
                    t_values.append(t - 2.0 * width_line)
                    t_values.append(t - 3.0 * width_line)
                    z_values += [z_outer] * 4
                    width_double_line = 3.0 * width_line
                    t -= width_double_line
                    if lane.side == 'left':
                        t_left_width_total += width_double_line
                    if lane.side == 'center':
                        t_left_width_total += width_double_line/2
                else:
                    t_values.append(t)
                    t_values.append(t - width_line)
                    z_values += [z_outer] * 2
                    t -= width_line
                    if lane.side == 'left':
                        t_left_width_total += width_line
                    if lane.side == 'center':
                        t_left_width_total += width_line/2
            else:
                t_values.append(t)
                z_values.append(z_outer)
            # Add lane width for left side of road AFTER (in t-direction) road mark lines
            if lane.side == 'left':
                width_left_lines_on_lane = 0
                if lane.road_mark_type != 'none':
                    width_line = lane.road_mark_width
                    if lane.road_mark_type == 'solid_solid' or \
                            lane.road_mark_type == 'solid_broken' or \
                            lane.road_mark_type == 'broken_solid':
                        width_left_lines_on_lane = width_line * 3.0 / 2.0
                    else:
                        width_left_lines_on_lane = width_line / 2.0
                width_right_lines_on_lane = 0
                if lanes[idx_lane + 1].road_mark_type != 'none':
                    width_line = lanes[idx_lane + 1].road_mark_width
                    if lanes[idx_lane + 1].road_mark_type == 'solid_solid' or \
                            lanes[idx_lane + 1].road_mark_type == 'solid_broken' or \
                            lanes[idx_lane + 1].road_mark_type == 'broken_solid':
                        width_right_lines_on_lane = width_line * 3.0 / 2.0
                    else:
                        width_right_lines_on_lane = width_line / 2.0
                t_lane = lane_width_s - width_left_lines_on_lane - width_right_lines_on_lane
                t -= t_lane
                t_left_width_total += t_lane
                # Vertical (90 degree) face at the inner edge of a curb lane
                if self.has_vertical_curb_face(lane):
                    t_values.append(t)
                    z_values.append(z_outer)
        for idx in range(len(t_values)):
            t_values[idx] += t_left_width_total
        return t_values, z_values

    def get_strips_s_boundaries(self, lanes, road_mark_line_length, road_mark_line_space):
        '''
            Return list of tuples with a line marking toggle flag and a list
            with the start and stop values of the faces in each strip.
        '''
        length = self.geometry.total_length
        center_idx = next(idx for idx, lane in enumerate(lanes) if lane.side == 'center')
        strip_to_lane, strip_is_road_mark = self.get_strip_to_lane_mapping(lanes)
        s_values = []
        for idx_lane, is_mark in zip(strip_to_lane, strip_is_road_mark):
            lane_id = str(center_idx - idx_lane)
            start, end = self.road_mark_ranges.get(lane_id, (0.0, length))
            if not is_mark or end <= start:
                s_values.append(([False], [0.0, length]))
                continue
            boundaries = [0.0]
            painted = []
            if start > 0.0:
                boundaries.append(start)
                painted.append(False)
            if (lanes[idx_lane].road_mark_type == 'broken'
                    and road_mark_line_length > 0.0 and road_mark_line_space > 0.0):
                solid_start, solid_end = self.road_mark_solid_ranges.get(lane_id, (end, end))
                for dash_end in (solid_start, end):
                    is_dash = True
                    while boundaries[-1] < dash_end:
                        step = road_mark_line_length if is_dash else road_mark_line_space
                        boundaries.append(min(boundaries[-1] + step, dash_end))
                        painted.append(is_dash)
                        is_dash = not is_dash
                    if boundaries[-1] < solid_end:
                        boundaries.append(solid_end)
                        painted.append(True)
            else:
                boundaries.append(end)
                painted.append(True)
            if end < length:
                boundaries.append(length)
                painted.append(False)
            s_values.append((painted, boundaries))
        return s_values

    def get_road_sample_points(self, lanes, strips_s_boundaries):
        '''
            Adaptively sample road in s direction based on local curvature.
        '''
        length = self.geometry.total_length
        s = 0.0
        strips_t_values, strips_z_values = self.get_strips_t_values(lanes, s)
        # Obtain first curvature value
        xyz_samples, hdg, curvature_abs = self.geometry.sample_cross_section(
            0.0, strips_t_values, True, strips_z_values)
        # We need 2 vectors for each strip to later construct the faces with one
        # list per face on each side of each strip
        sample_points = [[[]] for _ in range(2 * (len(strips_t_values) - 1))]
        for idx_t in range(len(strips_t_values) - 1):
            sample_points[2 * idx_t][0].append(xyz_samples[idx_t])
            sample_points[2 * idx_t + 1][0].append(xyz_samples[idx_t + 1])
        # Concatenate vertices until end of road
        idx_boundaries_strips = [0] * len(strips_s_boundaries)
        geometry_breakpoints = iter(self.geometry.get_sampling_breakpoints())
        next_geometry_breakpoint = next(geometry_breakpoints, None)
        while s < length:
            # TODO: Make hardcoded sampling parameters configurable
            if curvature_abs == 0.0:
                # TODO: Make it work with mixed curve types
                if self.geometry.sections[0] == 'line':
                    step = 5.0
                else:
                    step = 1.0
            else:
                step = max(1, min(5, 0.1 / abs(curvature_abs)))
            s_next = s + step
            while next_geometry_breakpoint is not None and next_geometry_breakpoint <= s:
                next_geometry_breakpoint = next(geometry_breakpoints, None)
            if next_geometry_breakpoint is not None and next_geometry_breakpoint < s_next:
                s_next = next_geometry_breakpoint
            s = s_next
            if s >= length:
                s = length

            # Sample next points along road geometry (all t values for current s value)
            strips_t_values, strips_z_values = self.get_strips_t_values(lanes, s)
            xyz_samples, hdg, curvature_abs = self.geometry.sample_cross_section(
                s, strips_t_values, True, strips_z_values)
            previous_boundaries = idx_boundaries_strips[:]
            point_index = -2
            while point_index < len(sample_points) - 2:
                point_index = point_index + 2
                idx_strip = point_index//2
                # Get the boundaries of road marking faces for current strip plus left and right
                idx_boundaries = [0, 0, 0]
                s_boundaries_next = [length, length, length]
                # Check if there is a strip left and/or right to take into account
                if idx_strip > 0:
                    idx_boundaries[0] = previous_boundaries[idx_strip - 1]
                    s_boundaries_next[0] = strips_s_boundaries[idx_strip - 1][1][idx_boundaries[0] + 1]
                idx_boundaries[1] = previous_boundaries[idx_strip]
                s_boundaries_next[1] = strips_s_boundaries[idx_strip][1][idx_boundaries[1] + 1]
                if idx_strip < len(strips_s_boundaries) - 1:
                    idx_boundaries[2] = previous_boundaries[idx_strip + 1]
                    s_boundaries_next[2] = strips_s_boundaries[idx_strip + 1][1][idx_boundaries[2] + 1]

                # Check if any face boundary is smaller than sample point
                smaller, idx_smaller = self.compare_boundaries_with_s(s, s_boundaries_next)
                if smaller:
                    # Find all boundaries in between
                    while smaller:
                        # Sample the geometry
                        t_values, z_values = self.get_strips_t_values(lanes, s_boundaries_next[idx_smaller])
                        xyz_boundary, hdg, curvature_abs = self.geometry.sample_cross_section(
                            s_boundaries_next[idx_smaller], t_values[idx_strip:idx_strip + 2], True,
                            z_values[idx_strip:idx_strip + 2])
                        if idx_smaller == 0:
                            # Append left extra point
                            sample_points[2 * idx_strip][idx_boundaries[1]].append(xyz_boundary[0])
                        if idx_smaller == 1:
                            # Append left and right points
                            sample_points[2 * idx_strip][idx_boundaries[1]].append(xyz_boundary[0])
                            sample_points[2 * idx_strip + 1][idx_boundaries[1]].append(xyz_boundary[1])
                            # Start a new list for next face
                            sample_points[2 * idx_strip].append([xyz_boundary[0]])
                            sample_points[2 * idx_strip + 1].append([xyz_boundary[1]])
                        if idx_smaller == 2:
                            # Append right extra point
                            sample_points[2 * idx_strip + 1][idx_boundaries[1]].append(xyz_boundary[1])
                        # Get the next boundary (relative to this strip)
                        idx_boundaries[idx_smaller] += 1
                        idx_strip_relative = idx_strip + idx_smaller - 1
                        s_boundaries_next[idx_smaller] = \
                            strips_s_boundaries[idx_strip_relative][1][idx_boundaries[idx_smaller] + 1]
                        # Check again
                        smaller, idx_smaller = self.compare_boundaries_with_s(s, s_boundaries_next)
                    idx_boundaries_strips[idx_strip] = idx_boundaries[1]

                # Now there is no boundary in between anymore so append the samples
                sample_points[2 * idx_strip][idx_boundaries[1]].append(xyz_samples[idx_strip])
                sample_points[2 * idx_strip + 1][idx_boundaries[1]].append(xyz_samples[idx_strip + 1])
        return sample_points

    def compare_boundaries_with_s(self, s, s_boundaries_next):
        '''
            Return True if any boundary is smaller than s, also return the index
            to the boundary.
        '''
        smaller = False
        idx_sorted = sorted(range(len(s_boundaries_next)), key=s_boundaries_next.__getitem__)
        if s_boundaries_next[idx_sorted[0]] < s:
            smaller = True

        return smaller, idx_sorted[0]

    def get_road_vertices_edges_faces(self, road_sample_points):
        '''
           generate mesh from samplepoints
        '''
        vertices = []
        edges = []
        faces = []
        idx_vertex = 0
        point_index = 0
        while point_index < len(road_sample_points):
            for idx_face_strip in range(len(road_sample_points[point_index])):
                samples_right = road_sample_points[point_index + 1][idx_face_strip]
                samples_left = road_sample_points[point_index][idx_face_strip]
                num_vertices = len(samples_left) + len(samples_right)
                vertices += samples_right + samples_left[::-1]
                edges += [[idx_vertex + n, idx_vertex + n + 1] for n in range(num_vertices - 1)] \
                         + [[idx_vertex + num_vertices - 1, idx_vertex]]
                faces += [[idx_vertex + n for n in range(num_vertices)]]
                idx_vertex += num_vertices
            point_index = point_index + 2
        return vertices, edges, faces

    def get_strip_to_lane_mapping(self, lanes):
        '''
            Return list of lane indices for strip indices.
        '''
        strip_to_lane = []
        strip_is_road_mark = []
        for idx_lane, lane in enumerate(lanes):
            if lane.side == 'left':
                if lane.road_mark_type != 'none':
                    if lane.road_mark_type == 'solid' or \
                        lane.road_mark_type == 'broken':
                        strip_to_lane.append(idx_lane)
                        strip_is_road_mark.append(True)
                    else:
                        # Double line
                        strip_to_lane.append(idx_lane)
                        strip_to_lane.append(idx_lane)
                        strip_to_lane.append(idx_lane)
                        strip_is_road_mark.append(True)
                        strip_is_road_mark.append(False)
                        strip_is_road_mark.append(True)
                strip_to_lane.append(idx_lane)
                strip_is_road_mark.append(False)
                # Vertical face at the inner edge of a curb lane
                if self.has_vertical_curb_face(lane):
                    strip_to_lane.append(idx_lane)
                    strip_is_road_mark.append(False)
            elif lane.side == 'center':
                if lane.road_mark_type != 'none':
                    if lane.road_mark_type == 'solid' or \
                        lane.road_mark_type == 'broken':
                        strip_to_lane.append(idx_lane)
                        strip_is_road_mark.append(True)
                    else:
                        # Double line
                        strip_to_lane.append(idx_lane)
                        strip_to_lane.append(idx_lane)
                        strip_to_lane.append(idx_lane)
                        strip_is_road_mark.append(True)
                        strip_is_road_mark.append(False)
                        strip_is_road_mark.append(True)
            else:
                # lane.side == 'right'
                # Vertical face at the inner edge of a curb lane
                if self.has_vertical_curb_face(lane):
                    strip_to_lane.append(idx_lane)
                    strip_is_road_mark.append(False)
                strip_to_lane.append(idx_lane)
                strip_is_road_mark.append(False)
                if lane.road_mark_type != 'none':
                    if lane.road_mark_type == 'solid' or \
                        lane.road_mark_type == 'broken':
                        strip_to_lane.append(idx_lane)
                        strip_is_road_mark.append(True)
                    else:
                        # Double line
                        strip_to_lane.append(idx_lane)
                        strip_to_lane.append(idx_lane)
                        strip_to_lane.append(idx_lane)
                        strip_is_road_mark.append(True)
                        strip_is_road_mark.append(False)
                        strip_is_road_mark.append(True)
        return strip_to_lane, strip_is_road_mark

    def get_road_mark_material(self, color):
        '''
            Return material name for road mark color.
        '''
        mapping_color_material = {
            'white': 'road_mark_white',
            'yellow': 'road_mark_yellow',
        }
        return mapping_color_material[color]

    def get_guard_rail_geometry(self, vertex_offset):
        '''
            Generate guard rail mesh geometry for lanes with guard_rail enabled.
            Generates a closed box-profile railing and vertical poles every 2m.
        '''
        guard_rail_height_bottom = 0.44
        guard_rail_height_top = 0.75
        guard_rail_width = 0.08
        pole_spacing = 2.0
        pole_width = 0.06
        pole_length = 0.06
        vertices = []
        edges = []
        faces = []
        num_faces = 0

        length = self.geometry.total_length
        if length == 0:
            return vertices, edges, faces, num_faces

        # Collect (side, lane_idx) for each guarded lane
        guard_rail_lanes = []
        for idx in range(len(self.params['lanes_left_guard_rails'])):
            if self.params['lanes_left_guard_rails'][idx]:
                guard_rail_lanes.append(('left', idx, self.params['lanes_left_guard_rail_lateral_offsets'][idx]))
        for idx in range(len(self.params['lanes_right_guard_rails'])):
            if self.params['lanes_right_guard_rails'][idx]:
                guard_rail_lanes.append(('right', idx, self.params['lanes_right_guard_rail_lateral_offsets'][idx]))

        if not guard_rail_lanes:
            return vertices, edges, faces, num_faces

        # Sample s values along road for the railing
        step = 1.0
        sample_s_values = []
        s = 0.0
        while s < length:
            sample_s_values.append(s)
            s += step
        if sample_s_values[-1] < length:
            sample_s_values.append(length)

        half_w = guard_rail_width / 2.0
        half_pw = pole_width / 2.0
        half_pl = pole_length / 2.0

        for side, lane_idx, lateral_offset in guard_rail_lanes:
            # Helper to compute t_center for this guard rail at a given s
            def calc_t_center(s_val):
                s_norm = s_val / length if length > 0 else 0
                interp = 3.0 * s_norm**2 - 2.0 * s_norm**3
                t_c = 0.0
                if side == 'left':
                    for i in range(lane_idx):
                        w_s = self.params['lanes_left_widths_start'][i]
                        w_e = self.params['lanes_left_widths_end'][i]
                        t_c += w_s + interp * (w_e - w_s)
                    t_c += lateral_offset
                else:
                    for i in range(lane_idx):
                        w_s = self.params['lanes_right_widths_start'][i]
                        w_e = self.params['lanes_right_widths_end'][i]
                        t_c -= w_s + interp * (w_e - w_s)
                    t_c -= lateral_offset
                return t_c

            # Lanes behind a curb are lifted above the road surface
            z_offset = self.get_lane_height_offset(side, lane_idx)

            # --- Railing box (closed: inner, outer, top, bottom walls) ---
            rail_base = vertex_offset + len(vertices)
            for s_val in sample_s_values:
                t_center = calc_t_center(s_val)
                if side == 'left':
                    t_inner = t_center - half_w
                    t_outer = t_center + half_w
                else:
                    t_inner = t_center + half_w
                    t_outer = t_center - half_w
                xyz, _, _ = self.geometry.sample_cross_section(
                    s_val, [t_inner, t_outer], True, [z_offset, z_offset])
                pt_in = xyz[0]
                pt_out = xyz[1]
                vertices.append((pt_in[0], pt_in[1], pt_in[2] + guard_rail_height_bottom))
                vertices.append((pt_out[0], pt_out[1], pt_out[2] + guard_rail_height_bottom))
                vertices.append((pt_out[0], pt_out[1], pt_out[2] + guard_rail_height_top))
                vertices.append((pt_in[0], pt_in[1], pt_in[2] + guard_rail_height_top))

            num_samples = len(sample_s_values)
            for i in range(num_samples - 1):
                a = rail_base + i * 4
                b = rail_base + (i + 1) * 4
                faces.append([a+0, b+0, b+3, a+3])  # Inner wall
                faces.append([a+1, a+2, b+2, b+1])  # Outer wall
                faces.append([a+3, b+3, b+2, a+2])  # Top
                faces.append([a+0, a+1, b+1, b+0])  # Bottom
                num_faces += 4

            # --- Poles every couple of meters (from ground to top of railing) ---
            pole_s = 0.0
            while pole_s <= length:
                t_center = calc_t_center(pole_s)
                if side == 'left':
                    t_p_in = t_center - half_pw
                    t_p_out = t_center + half_pw
                else:
                    t_p_in = t_center + half_pw
                    t_p_out = t_center - half_pw
                s_back = max(pole_s - half_pl, 0.0)
                s_front = min(pole_s + half_pl, length)
                xyz_b, _, _ = self.geometry.sample_cross_section(
                    s_back, [t_p_in, t_p_out], True, [z_offset, z_offset])
                xyz_f, _, _ = self.geometry.sample_cross_section(
                    s_front, [t_p_in, t_p_out], True, [z_offset, z_offset])
                pb_in, pb_out = xyz_b[0], xyz_b[1]
                pf_in, pf_out = xyz_f[0], xyz_f[1]
                # 8 vertices: back(0-3), front(4-7)
                pole_base = vertex_offset + len(vertices)
                vertices += [
                    pb_in,                                                       # 0 back-bot-in
                    pb_out,                                                      # 1 back-bot-out
                    (pb_out[0], pb_out[1], pb_out[2] + guard_rail_height_top),   # 2 back-top-out
                    (pb_in[0], pb_in[1], pb_in[2] + guard_rail_height_top),      # 3 back-top-in
                    pf_in,                                                       # 4 front-bot-in
                    pf_out,                                                      # 5 front-bot-out
                    (pf_out[0], pf_out[1], pf_out[2] + guard_rail_height_top),   # 6 front-top-out
                    (pf_in[0], pf_in[1], pf_in[2] + guard_rail_height_top),      # 7 front-top-in
                ]
                p = pole_base
                faces.append([p+0, p+1, p+2, p+3])  # Back
                faces.append([p+4, p+7, p+6, p+5])  # Front
                faces.append([p+0, p+3, p+7, p+4])  # Inner
                faces.append([p+1, p+5, p+6, p+2])  # Outer
                num_faces += 4
                pole_s += pole_spacing

        return vertices, edges, faces, num_faces

    def get_face_materials(self, lanes, strips_s_boundaries):
        '''
            Return dictionary with index of faces for each material.
        '''
        materials = {'asphalt': [], 'road_mark_white': [], 'road_mark_yellow': [], 'grass': [],
                 'border': [], 'curb': [], 'walking': []}
        idx_face = 0
        strip_to_lane, strip_is_road_mark = self.get_strip_to_lane_mapping(lanes)
        for idx_strip in range(len(strips_s_boundaries)):
            idx_lane = strip_to_lane[idx_strip]
            if strip_is_road_mark[idx_strip]:
                material = self.get_road_mark_material(lanes[idx_lane].road_mark_color)
                for painted in strips_s_boundaries[idx_strip][0]:
                    materials[material if painted else 'asphalt'].append(idx_face)
                    idx_face += 1
            else:
                if lanes[idx_lane].type == 'shoulder':
                    materials['grass'].append(idx_face)
                elif lanes[idx_lane].type == 'border':
                    materials['border'].append(idx_face)
                elif lanes[idx_lane].type == 'curb':
                    materials['curb'].append(idx_face)
                elif lanes[idx_lane].type in ('walking', 'sidewalk'):
                    materials['walking'].append(idx_face)
                else:
                    materials['asphalt'].append(idx_face)
                idx_face += 1

        return materials
