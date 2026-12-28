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
import os
import json

from . params_cross_section import params_cross_section
from . helpers import get_user_cross_sections_path


# We need global wrapper callbacks due to Blender update callback implementation
def callback_cross_section(self, context):
    self.update_cross_section()
def callback_num_lanes(self, context):
    if self.lock_lanes:
        return
    scene = self.id_data
    if self.lanes and self == scene.dsc_properties.road_properties:
        # Lane update callbacks use the scene from the context.
        with context.temp_override(scene=scene):
            self.resize_lanes()
    else:
        self.update_num_lanes()
def callback_lane_width(self, context):
    self.update_lane_width(context)
def callback_road_mark_weight(self, context):
    self.update_road_mark_weight(context)
def callback_road_split(self, context):
    self.update_road_split(context)
def callback_clamp_guard_rail_offset(self, context):
    self.clamp_guard_rail_offset()


class DSC_enum_lane(bpy.types.PropertyGroup):
    idx: bpy.props.IntProperty(min=0)
    side: bpy.props.EnumProperty(
        items=(('left', 'left', '', 0),
               ('right', 'right', '', 1),
               ('center', 'center', '', 2),
              ),
        default='right',
    )
    width_start: bpy.props.FloatProperty(
        name='Width start',
        default=3.5, min=0.0, max=20.0, step=1,
        update=callback_clamp_guard_rail_offset,
    )
    width_end: bpy.props.FloatProperty(
        name='Width end',
        default=3.5, min=0.0, max=20.0, step=1,
        update=callback_clamp_guard_rail_offset,
    )
    type: bpy.props.EnumProperty(
        name = 'Type',
        items=(('driving', 'Driving', '', 0),
               #('bidirectional', 'Bidirectional', '', 1),
               #('bus', 'Bus', '', 2),
               ('stop', 'Stop', '', 3),
               ('parking', 'Parking', '', 4),
               ('biking', 'Biking', '', 5),
               #('restricted', 'Restricted', '', 6),
               #('roadWorks', 'Road works', '', 7),
               ('border', 'Border', '', 8),
               ('curb', 'Curb', '', 9),
               # 'sidewalk' is deprecated in OpenDRIVE in favor of 'walking'
               #('sidewalk', 'Sidewalk', '', 10),
               ('shoulder', 'Shoulder', '', 11),
               ('median', 'Median', '', 12),
               ('entry', 'Entry', '', 13),
               ('exit', 'Exit', '', 14),
               ('onRamp', 'On-ramp', '', 15),
               ('offRamp', 'Off-ramp', '', 16),
               #('connectingRamp', 'Connecting ramp', '', 17),
               ('none', 'None', '', 18),
               ('center', 'Center', '', 19),
               ('walking', 'Walking', '', 20),
              ),
        default='driving',
        update=callback_lane_width,
    )
    road_mark_type: bpy.props.EnumProperty(
        name = 'Type',
        items=(('none', 'None', '', 0),
               ('solid', 'Solid', '', 1),
               ('broken', 'Broken', '', 2),
               ('solid_solid', 'Double solid solid', '', 3),
               #('solid_broken', 'Double solid broken', '', 4),
               #('broken_solid', 'Double broken solid', '', 5),
              ),
        default='none',
    )
    road_mark_color: bpy.props.EnumProperty(
        name = 'Color',
        items=(('none', 'None', '', 0),
               ('white', 'White', '', 1),
               ('yellow', 'Yellow', '', 2),
              ),
        default='none',
    )
    road_mark_weight: bpy.props.EnumProperty(
        name = 'Weight',
        items=(('none', 'None', '', 0),
               ('standard', 'Standard', '', 1),
               ('bold', 'Bold', '', 2),
              ),
        default='none',
        update=callback_road_mark_weight,
    )
    road_mark_width: bpy.props.FloatProperty(
        name='Width of road mark line',
        default=0.12, min=0.0, max=10.0, step=1
    )

    guard_rail: bpy.props.BoolProperty(
        name='Guard rail',
        description='Add a guard rail on this lane',
        default=False,
    )
    guard_rail_lateral_offset: bpy.props.FloatProperty(
        name='Guard rail offset',
        description='Lateral offset of guard rail from inner edge of lane in meters',
        default=1.75, min=0.0, soft_max=10.0, step=10, unit='LENGTH',
        update=callback_clamp_guard_rail_offset,
    )

    # False for the lanes/lanes going left, True for those going right
    split_right: bpy.props.BoolProperty(description='Split above here', update=callback_road_split)

    def update_lane_width(self, context):
        # Avoid updating recursively
        if context.scene.dsc_properties.road_properties.lock_lanes:
            return
        context.scene.dsc_properties.road_properties.lock_lanes = True
        mapping_width_type_lane = {
            'driving' : context.scene.dsc_properties.road_properties.width_driving,
            'entry' : context.scene.dsc_properties.road_properties.width_driving,
            'exit' : context.scene.dsc_properties.road_properties.width_driving,
            'onRamp' : context.scene.dsc_properties.road_properties.width_driving,
            'offRamp' : context.scene.dsc_properties.road_properties.width_driving,
            'stop' : context.scene.dsc_properties.road_properties.width_stop,
            'parking' : context.scene.dsc_properties.road_properties.width_parking,
            'biking' : context.scene.dsc_properties.road_properties.width_biking,
            'walking' : context.scene.dsc_properties.road_properties.width_walking,
            'border' : context.scene.dsc_properties.road_properties.width_border,
            'curb' : context.scene.dsc_properties.road_properties.width_curb,
            'shoulder' : context.scene.dsc_properties.road_properties.width_shoulder,
            'median' : context.scene.dsc_properties.road_properties.width_median,
            'none' : context.scene.dsc_properties.road_properties.width_none,
            'center': 0,
        }
        self.width_start = mapping_width_type_lane[self.type]
        self.width_end = mapping_width_type_lane[self.type]
        self.clamp_guard_rail_offset()
        # Unlock updating
        context.scene.dsc_properties.road_properties.lock_lanes = False

    def clamp_guard_rail_offset(self):
        '''Clamp guard rail offset to not exceed the minimum lane width.'''
        max_offset = min(self.width_start, self.width_end)
        if self.guard_rail_lateral_offset > max_offset:
            self.guard_rail_lateral_offset = max_offset

    def update_road_mark_weight(self, context):
        # Avoid updating recursively
        if context.scene.dsc_properties.road_properties.lock_lanes:
            return
        context.scene.dsc_properties.road_properties.lock_lanes = True
        mapping_width_type_road_mark = {
            'none' : 0,
            'standard' : context.scene.dsc_properties.road_properties.width_line_standard,
            'bold' : context.scene.dsc_properties.road_properties.width_line_bold,
        }
        self.road_mark_width = mapping_width_type_road_mark[self.road_mark_weight]
        # Unlock updating
        context.scene.dsc_properties.road_properties.lock_lanes = False

    def update_road_split(self, context):
        # Avoid updating recursively
        if context.scene.dsc_properties.road_properties.lock_lanes:
            return
        context.scene.dsc_properties.road_properties.lock_lanes = True
        # Toggle
        if self.split_right == True:
            self.split_right = True
            road_split_lane_idx = self.idx
        else:
            self.split_right = False
            road_split_lane_idx = self.idx + 1
        # Handle edge case for lane 0 and split at lane -1
        num_lanes_left = context.scene.dsc_properties.road_properties.num_lanes_left
        num_lanes_right = context.scene.dsc_properties.road_properties.num_lanes_right
        center_lane_idx = num_lanes_left
        if road_split_lane_idx == center_lane_idx:
            if num_lanes_right > 0:
                road_split_lane_idx += 1
        # Handle first and last lane edge cases (minimum 1 split lane)
        if road_split_lane_idx == 0:
            road_split_lane_idx += 1
        if road_split_lane_idx > num_lanes_left + num_lanes_right:
            road_split_lane_idx = num_lanes_left + num_lanes_right
        # Store new split index
        context.scene.dsc_properties.road_properties.road_split_lane_idx = road_split_lane_idx
        # Split at the desired lane
        for idx, lane in enumerate(context.scene.dsc_properties.road_properties.lanes):
            if idx < road_split_lane_idx:
                lane.split_right = False
            else:
                lane.split_right = True
        # Unlock updating
        context.scene.dsc_properties.road_properties.lock_lanes = False


class DSC_road_properties(bpy.types.PropertyGroup):
    width_line_standard: bpy.props.FloatProperty(default=0.12, min=0.01, max=10.0, step=1)
    width_line_bold: bpy.props.FloatProperty(default=0.25, min=0.01, max=10.0, step=1)
    road_mark_line_length: bpy.props.FloatProperty(
        name='Road mark line length',
        description='Length of the visible part of a broken line marking in meters',
        default=3.0, min=0.5, max=20.0, step=10,
    )
    road_mark_line_space: bpy.props.FloatProperty(
        name='Road mark line space',
        description='Length of the gap between broken line markings in meters',
        default=6.0, min=0.5, max=30.0, step=10,
    )
    width_driving: bpy.props.FloatProperty(default=3.5, min=0.01, max=20.0, step=1)
    width_border: bpy.props.FloatProperty(default=0.16, min=0.01, max=1.0, step=1)
    width_curb: bpy.props.FloatProperty(default=0.15, min=0.01, max=1.0, step=1)
    width_median: bpy.props.FloatProperty(default=2.0, min=0.01, max=10.0, step=1)
    width_stop: bpy.props.FloatProperty(default=2.5, min=0.01, max=10.0, step=1)
    width_parking: bpy.props.FloatProperty(default=2.5, min=0.01, max=10.0, step=1)
    width_biking: bpy.props.FloatProperty(default=1.5, min=0.01, max=10.0, step=1)
    width_walking: bpy.props.FloatProperty(default=2.0, min=0.01, max=10.0, step=1)
    height_curb: bpy.props.FloatProperty(
        name='Height curb & walking lane',
        description='Height a curb lane lifts the curb and walking lane above the road surface in meters',
        default=0.12, min=0.0, max=1.0, step=1, unit='LENGTH',
    )
    width_shoulder: bpy.props.FloatProperty(default=1.5, min=0.01, max=10.0, step=1)
    width_none: bpy.props.FloatProperty(default=2.5, min=0.01, max=10.0, step=1)

    design_speed: bpy.props.FloatProperty(default=130.0, min=1.00, max=400.0, step=1)

    num_lanes_left: bpy.props.IntProperty(default=2, min=0, max=20, update=callback_num_lanes)
    num_lanes_right: bpy.props.IntProperty(default=2, min=0, max=20, update=callback_num_lanes)

    lane_offset_start: bpy.props.IntProperty(default=0, min=-20, max=20)
    lane_offset_end: bpy.props.IntProperty(default=0, min=-20, max=20)

    road_split_type: bpy.props.EnumProperty(
        name = 'Split type',
        items=(('none', 'None', '', 0),
               ('start', 'Start', '', 1),
               ('end', 'End', '', 2),
              ),
        default='none',
    )
    # Lane idx of first right lane in case of a split road (counting in -t direction)
    road_split_lane_idx: bpy.props.IntProperty(default=0, min=0)

    lane_idx_current: bpy.props.IntProperty(default=0, min=0)
    lanes: bpy.props.CollectionProperty(type=DSC_enum_lane)

    def get_cross_section_presets(self, context):
        # Built-in presets
        items = [
                ('two_lanes_default','Two lanes (default)','Two lanes (default)'),
                ('two_lanes_turning_lane_offset_left_open','Two lanes with offset left turning lane opening','Two lanes with opening offset left turning lane'),
                ('urban_two_lanes_walkway','Urban two lanes with curb and walkway','Two driving lanes separated by a broken line with border, curb and walking lanes on each side'),
                ('urban_two_lanes_parking_parallel', 'Urban two lanes with parallel parking', 'Two driving lanes with parallel parking lanes, border, curbs and walkways on each side'),
                ('urban_two_lanes_parking_45deg', 'Urban two lanes with 45-degree parking', 'Two driving lanes with 5.6 m 45-degree parking lanes, curbs and walkways on each side'),
                ('urban_two_lanes_parking_90deg', 'Urban two lanes with 90-degree parking', 'Two driving lanes with 5.2 m 90-degree parking lanes, curbs and walkways on each side'),
                # Typical German road cross sections
                ('ekl4_rq9', 'EKL 4, RQ 9', 'EKL 4, RQ 9'),
                ('ekl3_rq11', 'EKL 3, RQ 11', 'EKL 3, RQ 11'),
                # ('ekl2_rq11.5', 'EKL 2, RQ 11.5', 'EKL 2, RQ 11.5'),
                # ('ekl1_rq15_5', 'EKL 1, RQ 15.5', 'EKL 1, RQ 15.5'),
                # ('eka3_rq25', 'EKA 3, RQ 25', 'EKA 3, RQ 25'),
                # ('eka3_rq31_5', 'EKA 3, RQ 31_5', 'EKA 3, RQ 31_5'),
                # ('eka3_rq38_5', 'EKA 3, RQ 38_5', 'EKA 3, RQ 38_5'),
                # ('eka2_rq28', 'EKA 1, RQ 28', 'EKA 1, RQ 28'),
                ('eka1_rq31', 'EKA 1, RQ 31', 'EKA 1, RQ 31'),
                ('eka1_rq31_exit_lane_right_open', 'EKA 1, RQ 31 - exit lane right opening', 'EKA 1, RQ 31 - exit lane right opening'),
                ('eka1_rq31_exit_lane_right_to_off_ramp', 'EKA 1, RQ 31 - exit lane right to off-ramp', 'EKA 1, RQ 31 - exit lane right to off-ramp'),
                ('eka1_rq31_exit_right_continuation_begin_end', 'EKA 1, RQ 31 - exit right continuation begin/end', 'EKA 1, RQ 31 - exit right continuation begin/end'),
                ('eka1_rq31_exit_right_continuation_shoulder_begin', 'EKA 1, RQ 31 - exit right continuation shoulder begin', 'EKA 1, RQ 31 - exit right continuation shoulder begin'),
                ('eka1_rq31_exit_right_continuation_shoulder_end', 'EKA 1, RQ 31 - exit right continuation shoulder end', 'EKA 1, RQ 31 - exit right continuation shoulder end'),
                ('eka1_rq31_entry_right_from_on_ramp', 'EKA 1, RQ 31 - entry right from on-ramp', 'EKA 1, RQ 31 - entry right from on-ramp'),
                ('eka1_rq31_entry_right_close', 'EKA 1, RQ 31 - entry right closing', 'EKA 1, RQ 31 - entry right closing'),
                ('eka1_rq36', 'EKA 1, RQ 36', 'EKA 1, RQ 36'),
                ('eka1_rq43_5', 'EKA 1, RQ 43.5', 'EKA 1, RQ 43.5'),
                ('off_ramp_begin', 'Off-ramp begin', 'Off-ramp begin'),
                ('off_ramp_shoulder_begin', 'Off-ramp shoulder begin', 'Off-ramp shoulder begin'),
                ('off_ramp_middle', 'Off-ramp middle', 'Off-ramp middle'),
                ('off_ramp_end', 'Off-ramp end', 'Off-ramp end'),
                ('on_ramp_end', 'On-ramp end', 'On-ramp end'),
                ('on_ramp_shoulder_end', 'On-ramp shoulder end', 'On-ramp shoulder end'),
                ('on_ramp_middle', 'On-ramp middle', 'On-ramp middle'),
                ('on_ramp_begin', 'On-ramp begin', 'On-ramp begin'),
                ('shoulder_left', 'Shoulder left', 'Shoulder left'),
                ('shoulder_right', 'Shoulder right', 'Shoulder right'),
                ('junction_connecting_road', 'Connecting road (for junctions)', 'Connecting road (for junctions)'),
        ]

        # Load and append user presets
        user_json_path = get_user_cross_sections_path()
        if os.path.exists(user_json_path):
            try:
                with open(user_json_path, 'r') as f:
                    user_presets = json.load(f)
                items.extend([
                    (name, f"User: {name}", f"User-defined preset: {name}")
                    for name in user_presets.keys()
                ])
            except Exception as e:
                print(f"Error loading user presets: {e}")

        return items

    cross_section_preset: bpy.props.EnumProperty(
        items=get_cross_section_presets,
        name='cross_section',
        description='Road cross section presets',
        default=0,
        update=callback_cross_section,
    )

    new_cross_section_preset_name: bpy.props.StringProperty(
        name='New Preset Name',
        description='Name for saving the current cross section as a new preset',
        default='',
        maxlen=64
    )

    # A lock for deactivating callbacks
    lock_lanes: bpy.props.BoolProperty(default=False)

    def init(self):
        self.update_cross_section()

    def clear_lanes(self):
        self.lanes.clear()
        self.lane_idx_current = 0
        self.road_split_type = 'none'
        self.road_split_lane_idx = 1

    def update_num_lanes(self):
        # Do not update recursively when switching presets
        if self.lock_lanes:
            return
        # Avoid callbacks
        if self.lock_lanes:
            return
        self.lock_lanes = True
        self.clear_lanes()
        # Left lanes
        for idx in range(self.num_lanes_left - 1,-1,-1):
            if self.num_lanes_left == 1:
                self.add_lane('left', 'driving', self.width_driving, self.width_driving, 'solid', 'standard', 0.12, 'white')
            else:
                if idx == self.num_lanes_left - 1:
                    self.add_lane('left', 'border', self.width_border, self.width_border, 'none', 'none', 0.0, 'none')
                elif idx == self.num_lanes_left - 2:
                    self.add_lane('left', 'driving', self.width_driving, self.width_driving, 'solid', 'standard', 0.12, 'white')
                else:
                    self.add_lane('left', 'driving', self.width_driving, self.width_driving, 'broken', 'standard', 0.12, 'white')
        # Center line
        if self.num_lanes_left == 0:
            self.add_lane('center', 'driving', 0.0, 0.0, 'solid', 'standard', 0.12, 'white')
        elif self.num_lanes_right == 0:
            self.add_lane('center', 'driving', 0.0, 0.0, 'solid', 'standard', 0.12, 'white')
        else:
            self.add_lane('center', 'driving', 0.0, 0.0, 'broken', 'standard', 0.12, 'white')
        # Right lanes
        for idx in range(self.num_lanes_right):
            if self.num_lanes_right == 1:
                self.add_lane('right', 'driving', self.width_driving, self.width_driving, 'solid', 'standard', 0.12, 'white')
            else:
                if idx == self.num_lanes_right - 1:
                    self.add_lane('right', 'border', self.width_border, self.width_border, 'none', 'none', 0.0, 'none')
                elif idx == self.num_lanes_right - 2:
                    self.add_lane('right', 'driving', self.width_driving, self.width_driving, 'solid', 'standard', 0.12, 'white')
                else:
                    self.add_lane('right', 'driving', self.width_driving, self.width_driving, 'broken', 'standard', 0.12, 'white')
        self.road_split_type = 'none'
        # Set split index one above maximum to make all lanes go left
        self.road_split_lane_idx = self.num_lanes_left + self.num_lanes_right
        self.lanes[-1].split_right = True
        # Allow callbacks again
        self.lock_lanes = False

    def add_lane(self, side, type, width_start, width_end,
                 road_mark_type, road_mark_weight, road_mark_width, road_mark_color,
                 split_right=False, guard_rail=False, guard_rail_lateral_offset=0.5):
        lane = self.lanes.add()
        lane.idx = self.lane_idx_current
        self.lane_idx_current += 1
        lane.side = side
        lane.type = type
        lane.width_start = width_start
        lane.width_end = width_end
        lane.road_mark_type = road_mark_type
        lane.road_mark_weight = road_mark_weight
        lane.road_mark_width = road_mark_width
        lane.road_mark_color = road_mark_color
        lane.split_right = split_right
        lane.guard_rail = guard_rail
        lane.guard_rail_lateral_offset = guard_rail_lateral_offset

    def get_lane_insertion_side(self, index):
        '''Return the side of the lane to insert at a position in the lane list.'''
        center_idx = next(
            (i for i, lane in enumerate(self.lanes) if lane.side == 'center'), None)
        if center_idx is not None:
            return 'left' if index <= center_idx else 'right'
        first_right_idx = next(
            (i for i, lane in enumerate(self.lanes) if lane.side == 'right'), None)
        if first_right_idx is None:
            # Only left lanes (or no lanes): the end is on the road's right side
            return 'left' if index < len(self.lanes) else 'right'
        return 'left' if index <= first_right_idx else 'right'

    def remove_lane(self, index):
        '''Remove the lane at index, keeping the center lane and all other lanes.'''
        if index < 0 or index >= len(self.lanes):
            return
        if self.lanes[index].side == 'center':
            return
        self.lock_lanes = True
        try:
            old_split_idx = self.road_split_lane_idx
            self.lanes.remove(index)
            if index < old_split_idx:
                new_split_idx = old_split_idx - 1
            else:
                new_split_idx = old_split_idx
            self.road_split_lane_idx = max(0, min(new_split_idx, len(self.lanes)))
            for lane_idx, lane in enumerate(self.lanes):
                lane.idx = lane_idx
            self.lane_idx_current = len(self.lanes)
            self.num_lanes_left = sum(
                1 for lane in self.lanes if lane.side == 'left')
            self.num_lanes_right = sum(
                1 for lane in self.lanes if lane.side == 'right')
        finally:
            self.lock_lanes = False

    def insert_lane(self, index):
        '''Insert a new driving lane at index in the lane list, keeping all other lanes.'''
        index = max(0, min(index, len(self.lanes)))
        side = self.get_lane_insertion_side(index)
        self.lock_lanes = True
        try:
            # New outermost lanes are bounded by a solid edge line, lanes
            # inserted between existing lanes are separated by a broken line.
            is_outermost = index == 0 or index == len(self.lanes)
            road_mark_type = 'solid' if is_outermost else 'broken'
            old_split_idx = self.road_split_lane_idx
            self.add_lane(
                side, 'driving', self.width_driving, self.width_driving,
                road_mark_type, 'standard', self.width_line_standard, 'white',
                split_right=index >= old_split_idx)
            self.lanes.move(len(self.lanes) - 1, index)
            if index < old_split_idx:
                self.road_split_lane_idx = old_split_idx + 1
            else:
                self.road_split_lane_idx = old_split_idx
            for lane_idx, lane in enumerate(self.lanes):
                lane.idx = lane_idx
            self.lane_idx_current = len(self.lanes)
            self.num_lanes_left = sum(
                1 for lane in self.lanes if lane.side == 'left')
            self.num_lanes_right = sum(
                1 for lane in self.lanes if lane.side == 'right')
        finally:
            self.lock_lanes = False

    def get_lane_indices(self, side):
        '''Return the driving lanes and the other lanes of a side, from the outside to the inside.'''
        indices = [idx for idx, lane in enumerate(self.lanes) if lane.side == side]
        if side == 'right':
            indices.reverse()
        driving = [idx for idx in indices if self.lanes[idx].type == 'driving']
        return driving, [idx for idx in indices if idx not in driving]

    def resize_lanes(self):
        '''Insert or remove driving lanes on the inside, keeping all other lanes.'''
        # insert_lane() and remove_lane() update both counts, so read them before the loop
        counts = (('left', self.num_lanes_left), ('right', self.num_lanes_right))
        for side, count in counts:
            change = count - sum(lane.side == side for lane in self.lanes)
            for _ in range(abs(change)):
                driving, others = self.get_lane_indices(side)
                if change < 0:
                    # The last driving lane of a side is removed after the other lanes
                    self.remove_lane(driving[-1] if len(driving) > 1 or not others else others[0])
                elif driving:
                    self.insert_lane(driving[-1] + 1 if side == 'left' else driving[-1])
                else:
                    center_idx = sum(lane.side == 'left' for lane in self.lanes)
                    self.insert_lane(center_idx if side == 'left' else center_idx + 1)
        self.lock_lanes = True
        try:
            # Same limits as for a split chosen in the popup
            last_idx = len(self.lanes) - 1
            split_idx = min(max(1, self.road_split_lane_idx), last_idx)
            if last_idx < 2:
                self.road_split_type = 'none'
            if self.road_split_type == 'none':
                split_idx = last_idx
            elif split_idx == self.num_lanes_left and self.num_lanes_right:
                split_idx += 1
            self.road_split_lane_idx = split_idx
            for lane in self.lanes:
                lane.split_right = lane.idx >= split_idx
        finally:
            self.lock_lanes = False

    def update_cross_section(self):
        # Do not update recursively when switching presets
        if self.lock_lanes:
            return
        # Avoid callbacks
        self.lock_lanes = True
        # Reset
        self.clear_lanes()
        num_lanes_left = 0
        num_lanes_right = 0

        # Try to find preset in user presets first
        found_in_user_presets = False
        user_json_path = get_user_cross_sections_path()
        if os.path.exists(user_json_path):
            try:
                with open(user_json_path, 'r') as f:
                    user_presets = json.load(f)
                    if self.cross_section_preset in user_presets:
                        params = user_presets[self.cross_section_preset]
                        found_in_user_presets = True
            except (json.JSONDecodeError, IOError) as e:
                print(f"Error loading user presets: {e}")

        # If not found in user presets, try built-in presets
        if not found_in_user_presets:
            params = params_cross_section[self.cross_section_preset]
        # Build up cross section
        guard_rails = params.get('guard_rails', [False] * len(params['sides']))
        guard_rail_lateral_offsets = params.get('guard_rail_lateral_offsets', [1.75] * len(params['sides']))
        for idx in range(len(params['sides'])):
            self.add_lane(params['sides'][idx], params['types'][idx],
                params['widths_start'][idx], params['widths_end'][idx], params['road_mark_types'][idx],
                params['road_mark_weights'][idx], params['road_mark_widths'][idx],
                params['road_mark_colors'][idx], guard_rail=guard_rails[idx],
                guard_rail_lateral_offset=guard_rail_lateral_offsets[idx])
            if params['sides'][idx] == 'left':
                num_lanes_left += 1
            if params['sides'][idx] == 'right':
                num_lanes_right += 1

        # Set road properties
        self.lane_offset_start = params['lane_offset_start']
        self.lane_offset_end = params['lane_offset_end']
        self.road_split_type = params['road_split_type']
        self.road_split_lane_idx = params['road_split_lane_idx']
        self.road_mark_line_length = params.get('road_mark_line_length', 3.0)
        self.road_mark_line_space = params.get('road_mark_line_space', 6.0)
        self.height_curb = params.get('height_curb', 0.12)
        for idx, lane in enumerate(self.lanes):
            if idx <= self.road_split_lane_idx:
                lane.split_right = False
            else:
                lane.split_right = True
        self.print_cross_section()
        # Block recursive callbacks
        self.num_lanes_left = num_lanes_left
        self.num_lanes_right = num_lanes_right
        # Allow callbacks again
        self.lock_lanes = False

    def print_cross_section(self):
        print('New cross section set:', self.cross_section_preset)
        sides = []
        widths_start = []
        widths_end = []
        types = []
        road_mark_types = []
        for lane in self.lanes:
            sides.append(lane.side)
            widths_start.append(lane.width_start)
            widths_end.append(lane.width_end)
            types.append(lane.type)
            road_mark_types.append(lane.road_mark_type)
