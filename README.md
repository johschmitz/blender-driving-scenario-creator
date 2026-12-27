# Blender Driving Scenario Creator add-on

This [Blender](https://www.blender.org/) add-on lets you create OpenDRIVE and
OpenSCENARIO based scenarios for development and testing of advanced driver
assistance systems and autonomous driving functions.

<img src="screenshot_3d_editor.png" alt="Screenshot" width="800">

## How to install

Prior to installing the add-on inside of Blender some requirements must be
installed. The process slightly differs for Linux, Windows, and macOS.

###  Requirements Linux

For the sake of simplifying the following instructions let's assume that we
work with a Debian based Linux distribution (such as Ubuntu or Mint) and Blender
has been [downloaded](https://www.blender.org/download/) and installed to

    /opt/blender/

Then we first need to install the
[scenarigeneration](https://github.com/pyoscx/scenariogeneration) library into
the Blender Python environment since the add-on uses the library as a backend to
write OpenDRIVE and OpenSCENARIO files. Additionally,
[pyclothoids](https://github.com/phillipd94/pyclothoids) is needed which is used
by the add-on and the scenarigeneration lib as well. Navigate to your Blender
included Python installation

    cd /opt/blender/<blender_version>/python/bin

now install the lib(s)

    ./python<python_version> -m pip install scenariogeneration

Use `sudo -E` if the Blender install directory is owned by root. Note that
`sudo` is not required in case Blender is installed to the user home directory
or the user has write access to the directory. Also make sure not to not forget
the `./` at the beginning such that the Python executable from within the
directory is used and not another instance on your system.

For exporting `.osgb` files we also need to install
[OpenSceneGraph](http://www.openscenegraph.org/) to have the `osgconv` tool
available. This is necessary because Blender is unable to directly export to the
.osgb scenegraph format, while esmini can only process this particular format.
On a Debian/Ubuntu/Mint system this can be achieved with

    sudo apt install openscenegraph

If you manually install OpenSceneGraph make sure that `osgconv` can be found
through your `PATH` environment variable, otherwise the export with .osgb 3D
model files will fail.

### Requirements Windows

Assuming Blender has been [downloaded](https://www.blender.org/download/) and
installed using the .msi installer, open PowerShell in admin mode by pressing
<kbd>Windows</kbd>+<kbd>X</kbd> and then then <kbd>A</kbd>.

In PowerShell navigate to the Blender install folder with (don't forget to
insert the version number)

    cd "C:\Program Files\Blender Foundation\Blender <blender_version>\<blender_version>\python\bin"

Run the following command to install the scenariogeneration library

    .\python -m pip install scenariogeneration --target ..\lib\site-packages

Note that you might be able to do this without admin rights in case you are
using the "Portable" version of Blender. Also if you are having trouble with
this part of the installation, consider starting over with a clean installation
of Blender and/or removing any leftovers of Python in your `%appdata%` folder.

Download and extract (for example to `C:\Tools\OpenSceneGraph`)
[openscenegraph](https://objexx.com/OpenSceneGraph.html).

Add the OpenSceneGraph `bin` folder to the `PATH` environment variable using
the "Edit environment variables for your account" tool (look for it in the
Windows start menu). Note that otherwise the export with .osgb 3D model files
will fail because `osgconv` can not be found by the add-on.

### Requirements macOS

Assuming Blender has been [downloaded](https://www.blender.org/download/) and
installed in `/Applications`, open Terminal and navigate to Blender's bundled
Python installation. Replace `<blender_version>` and `<python_version>` with
the values used by your Blender installation.

    cd "/Applications/Blender.app/Contents/Resources/<blender_version>/python/bin"

Then install the scenariogeneration library into Blender's Python environment:

    ./python<python_version> -m pip install scenariogeneration

Install [Homebrew](https://brew.sh/) if it is not already installed, then use
it to install [OpenSceneGraph](http://www.openscenegraph.org/), which provides
the `osgconv` tool required for exporting `.osgb` files:

    brew install open-scene-graph

Make sure that the directory containing `osgconv` is available through your
`PATH` environment variable.

### Add-on (Linux, Windows, and macOS)

Finally download the driving scenario generator [release .zip
archive](https://github.com/johschmitz/blender-driving-scenario-creator/releases/).
Open Blender and go to Edit -> Preferences -> Add-ons. Click "Install...".
Select the .zip archive and confirm. Activate the add-on by ticking the little
box next to it, in the add-on list.

### Scenario preview (Linux, Windows, and macOS)

Install [esmini](https://github.com/esmini/esmini/releases) to any location and
set the esmini library file path in Blender at
`Edit -> Preferences -> Add-ons -> Driving Scenario Creator -> esmini_library_path`.

For macOS, the first time the esmini preview or export uses the library, macOS
may block the dylib. Run it once to show the Gatekeeper warning, allow it in
macOS security settings, and then run it again in Blender, allowing it in the
popup when prompted.

## How to use

Before using the add-on some preliminary settings are recommended.

### OpenStreetMap reference

Install the optional `pyproj` and `truststore` dependencies into Blender's Python
environment using the same installation steps as for `scenariogeneration`. In Object Mode, open
the **Driving Scenario Creator** sidebar and choose **Download OpenStreetMap
data**. Use **Get bounding box values** to open the OpenStreetMap export page,
then enter the south, west, north, and east bounds as WGS84 decimal degrees.
Each side may span at most one degree, and the box cannot cross the antimeridian.
Start with a small area; the download waits for the public Overpass service.

The first successful import establishes a local WGS84 Transverse Mercator
projection centered at the bounding-box midpoint. That point maps to Blender
`(0, 0)`, with X east and Y north, at one Blender unit per meter. The projection
is saved with the scene and reused by later imports. Start a new scene to use
a different origin.

The **OSM Reference** collection contains separate meshes for the selected data
layers: **OSM Satellite** (on by default), **OSM Buildings** (on by default),
and **OSM Roads** (off by default). **Add sun light** is also on by default and adds
a sun light source to the scene if one is not already present. Satellite imagery
is downloaded from Esri World Imagery tiles, stitched and cropped to the bounding
box, packed into the `.blend` file, and placed just below ground level
(`z = -0.05 m`) to avoid Z-fighting. Buildings are closed footprints extruded
from ground level with flat roofs; height comes from `height` when available,
then `building:levels` at 3 m per level, or defaults to 9 m (multipolygon
relations and detailed roofs are not imported). Roads are flat highway
centerlines, not editable Driving Scenario Creator roads, and ways can extend
beyond the box.

Select an imported object in the Outliner and use **View > Frame Selected** in
the 3D Viewport to find it. Reference objects are excluded from scenario mesh
export. Map data is © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright);
satellite imagery is © Esri, Maxar, Earthstar Geographics, and the GIS User Community.

### Recommended Blender settings

When you are in the Blender <kbd>Layout</kbd> workspace (see the tabs at the top), press
<kbd>N</kbd> or click the little left arrow next to the navigation gizmo to
toggle the sidebar. Click <kbd>View</kbd>, set `Clip Start` to 1 m and `Clip
End` to 10000 m to avoid some 3D viewport clipping issues since the Blender
default setting is targeted more towards smaller models. Click the
<kbd>Shading</kbd> dropdown button (the little down arrow in the top right
corner of the 3D viewport) and select `Texture` to be able to directly see the
road sign textures.

It is also very useful to make yourself familiar with the most important
shortcuts to navigate with the camera in the 3D viewport. The most important
ones are <kbd>Shift</kbd> + <kbd>Middlemouse</kbd> to pan and <kbd>Alt</kbd> +
<kbd>Middlemouse</kbd> to move the pivot point. The pivot point will
automatically be placed on the surface of an object when it is under the mouse
pointer which is extremely useful. The view can be rotated by holding
<kbd>Middlemouse</kbd>. Additionally, the `View` Pie Menu is very useful to see
the scene from different fixed angles. It can be opened with the <kbd>\`</kbd>
(backtick) button on the US keyboard layout, alternatively use the Numpad
shortcuts or go to `Edit -> Preferences -> Input -> Emulate Numpad` and use the
<kbd>1</kbd>-<kbd>9</kbd> keys. Hint for German keyboard layouts: go to `Edit ->
Preferences -> Keymap -> 3D View -> 3D View (Global) -> View` and add the
<kbd>Ctrl</kbd> modifier key to the shortcut. Then it will work with the
<kbd>^</kbd> key which is in the same location as the <kbd>\`</kbd> key in the
US keyboard layout (above the <kbd>Tab</kbd> key).

### Using the actual add-on

Click <kbd>Driving Scenario Creator</kbd> in the sidebar. From here you can
create roads and vehicles using the mouse by clicking the buttons in the
"Driving Scenario Creator" menu. Roads, signs, vehicles and trajectories can be
placed with the mouse. Junction connecting roads can be build using the mouse
similar to normal roads after first building a junction area. The cursor will
snap to the lanes of the incoming roads in this case. Besides driving lanes this
also works for walking and biking lanes so that pedestrians and cyclists can
cross a junction. A connecting road can only link lanes of the same kind, hence
after starting on a walking lane the cursor only snaps to the walking lanes of
the other incoming roads. Note, that in Blender it
is possible to quickly left click multiple times in order to select objects
which are located on top of each other. This helps with selecting and deleting
junction connecting roads.

Use **Generic roundabout** to connect one or more free road ends. With just
one arm, the roundabout is placed in the direction of that road end.
Left-click the ends to select and mark them, then press
<kbd>Enter</kbd> or <kbd>Space</kbd> to create the roundabout. Right-click removes the last
selection. Leave enough room between the road ends for the island and
approaches. **N-arm roundabout** opens a popup for the number of evenly
spaced arms and counterclockwise ring lanes. Close the popup, then click to
place the center and click again to set the island radius. The arm ends are
left open so you can snap your own roads to them. Use a matching road cross
section for the approaches. Entry and exit use the outer ring lane; all
ring lanes continue through each junction. Both tools export each approach
as a separate OpenDRIVE junction with its own lane connections.

Grid snapping can be activated by holding
<kbd>Ctrl</kbd>. Additional geometry sections can be added by holding
<kbd>Shift</kbd> and clicking. Start heading of a road can be adjusted by
holding <kbd>Alt</kbd> and moving the mouse pointer. For the clothoid geometry
using the Hermite solver the end heading can be adjusted by holding
<kbd>Shift</kbd> and moving the mouse wheel. Road elevation can be changed by
holding <kbd>E</kbd>(3D view) or <kbd>S</kbd>(sideview) keys and moving the
mouse. After placing roads, road signs can be attached to them and placed at the
side. Finally, vehicles can be placed and a trajectory can be assigned to them.

| Tool / operation | Shortcut or control | Function |
| --- | --- | --- |
| Add-on menu | <kbd>N</kbd> (vanilla Blender) | Toggle the sidebar with the add-on menu |
| Road drawing | <kbd>Mouseleft</kbd> | Place the start/end point; after placing the end point, start another road |
| Road drawing | Hold <kbd>Shift</kbd> + <kbd>Mouseleft</kbd> | Add another geometry section instead of finishing |
| Road drawing | Hold <kbd>Ctrl</kbd> | Snap to the 3D grid instead of an existing road |
| Road drawing | Hold <kbd>Alt</kbd> | Adjust the start heading while placing the end point |
| Road drawing | Hold <kbd>E</kbd> | Adjust elevation from the current view |
| Road drawing | Hold <kbd>S</kbd> | Switch to side view while adjusting elevation |
| Road drawing | Hold <kbd>Shift</kbd> + <kbd>Mousewheel Up/Down</kbd> | Adjust the end heading |
| 4-way junction | <kbd>Mouseleft</kbd> | Place the two points |
| 4-way junction | Hold <kbd>Ctrl</kbd> | Snap to the 3D grid |
| 4-way junction | Hold <kbd>E</kbd> | Adjust elevation from the current view |
| 4-way junction | Hold <kbd>S</kbd> | Switch to side view while adjusting elevation |
| Junction connecting road | <kbd>Mouseleft</kbd> | Place the start/end point on incoming road joints |
| Junction connecting road | Hold <kbd>Shift</kbd> + <kbd>Mouseleft</kbd> | Add another geometry section instead of finishing |
| Junction connecting road | Hold <kbd>Ctrl</kbd> | Snap to the 3D grid |
| Junction connecting road | Hold <kbd>Alt</kbd> | Adjust the start heading while placing the end point |
| Junction connecting road | Hold <kbd>E</kbd> | Adjust elevation from the current view |
| Junction connecting road | Hold <kbd>S</kbd> | Switch to side view while adjusting elevation |
| Junction connecting road | Hold <kbd>Shift</kbd> + <kbd>Mousewheel Up/Down</kbd> | Adjust the end heading |
| Road objects: signs, traffic lights, stop lines, and stencils | <kbd>Mouseleft</kbd> | Select the reference road/object and place the object |
| Road objects: signs and traffic lights | Hold <kbd>Ctrl</kbd> | Snap to the 3D grid while placing the object |
| Road objects: signs and traffic lights | Hold <kbd>Alt</kbd> | Adjust the object heading |
| Road objects: stop lines and stencils | Hold <kbd>Shift</kbd> | Disable lane-surface snapping |
| Parking spots | <kbd>Mouseleft</kbd> | Place parking spots on the selected road |
| Parking spots | Hold <kbd>Shift</kbd> + <kbd>Mousewheel Up/Down</kbd> | Increase/decrease the number of parking spots |
| Entity placement: vehicles, pedestrians and catalog entities | <kbd>Mouseleft</kbd> | Place an entity; placement remains active for more entities |
| Entity placement: vehicles, pedestrians and catalog entities | Hold <kbd>Shift</kbd> | Disable lane-center and orientation snapping |
| Entity placement: vehicles, pedestrians and catalog entities | Hold <kbd>Alt</kbd> | Keep the entity position fixed and adjust its heading |
| Move entity | <kbd>Mouseleft</kbd> | Select an OpenSCENARIO entity or trajectory, then confirm its new position |
| Move entity | Hold <kbd>Shift</kbd> | Disable lane-center and orientation snapping |
| Move entity | Hold <kbd>Alt</kbd> | Keep the entity position fixed and adjust its heading |
| Edit entity | <kbd>Mouseleft</kbd> | Select an OpenSCENARIO entity, then edit its properties in the popup |
| Trajectories: polyline, NURBS, and clothoid spline | <kbd>Mouseleft</kbd> | Select an entity, then place trajectory points |
| Trajectories | Hold <kbd>Alt</kbd> while placing a point | Reverse the trajectory segment from that point |
| Trajectories | Hold <kbd>Ctrl</kbd> | Snap to the 3D grid when placing a point on a surface |
| Trajectories | Hold <kbd>E</kbd> | Adjust elevation from the current view |
| Trajectories | Hold <kbd>S</kbd> | Switch to side view while adjusting elevation |
| Clothoid spline trajectory | Hold <kbd>Shift</kbd> + <kbd>Mousewheel Up/Down</kbd> | Adjust the end heading |
| Generic junction (area) | <kbd>Mouseleft</kbd> | Select incoming road ends |
| All modal tools | <kbd>Mouseleft</kbd> | Confirm the current point or selection |
| All modal tools | <kbd>Mouse right</kbd> | Cancel the current step or go back one step; exit when at the first step |
| All modal tools | <kbd>Esc</kbd> | Cancel and exit the active tool |
| All modal tools | <kbd>Return</kbd> or <kbd>Space</kbd> | Finish the current operation, where supported |
| All modal tools | <kbd>Mousewheel Up/Down</kbd> | Zoom out/in |
| All modal tools | Hold <kbd>Alt</kbd> + <kbd>Middlemouse</kbd> | Center the view on the cursor |

New parking markings, stop lines, and road stencils use Blender's **In Front**
viewport setting. This does not change rendering or exported geometry.

Before or after adding roads add additional Blender objects as desired. When
done modelling, export everything together by clicking <kbd>Export driving
scenario</kbd>. Choose a **directory** and a 3D file format (.fbx, .gltf, .osgb)
for the export and confirm.

### Using existing OpenSCENARIO entity catalogs

Vehicles and pedestrians can also come from OpenSCENARIO XML catalogs, e.g. the
[ASAM OpenX assets](https://github.com/Persival-GmbH/asam-openx-assets).
Register catalog files or folders in the add-on preferences, then click
**From catalog** and **Place** an entry.

The entity shows its glTF model (next to the entry's `.xoma` file) inside the
catalog bounding box. On export, used entries are added to the exported
catalogs. **Copy Entity Models to Output** is on by default and writes catalog
models under `models/entities`. Model bundles use subfolders, and standalone
models get numbered suffixes when filenames collide. Turn copying off to
reference the original models relative to the exported scenario, or enable
**Absolute Entity Model Paths** instead. Built-in entity models are always
generated in the output directory. Trailers and other entry types are not
supported.

### OpenMATERIAL 3D export

In **Export driving scenario**, select **.gltf** or **.glb** and enable
**OpenMATERIAL 3D 1.1.0**. The **Scene author**, **Scene copyright** and
**Scene license** fields record metadata for the static scene only and do not
grant rights to third-party content. Built-in vehicles and pedestrians use
separate author and copyright attribution, and their `.xoma` license field
links to the [GPLv3 output exception](#license).

The export creates OpenMATERIAL 3D hierarchies and a `.xoma` metadata file beside
each model. OpenSCENARIO references these asset files. Paths are relative to the
scenario file, following the [scenario example accompanying OpenMATERIAL 3D
1.1.0](https://github.com/asam-ev/OpenMATERIAL-3D/tree/v1.1.0/examples/scenario_example).

Add-on objects are classified automatically. Place user-added geometry in
collections with these exact names; ordinary subcollections inherit the category.

| Collection | Geometry |
| --- | --- |
| `Grp_Terrain` | Ground and landscape |
| `Grp_Buildings` | Buildings |
| `Grp_Vegetation` | Plants and trees |
| `Grp_Environment_Objects` | Other stationary environment objects |
| `Grp_Drivable_Area` | Driving and parking surfaces |
| `Grp_Sidewalks` | Pedestrian surfaces and curbs |
| `Grp_Road_Marks` | Road markings |
| `Grp_Road_Objects` | Roadside objects and signal supports |
| `Grp_Signals` | Custom signal geometry |

Export lists missing or conflicting classifications before writing files.
Membership in `Grp_Environment_Objects` and `Grp_Buildings` is compatible;
membership in `Grp_Terrain` and `Grp_Buildings` is a conflict. Make collection
instances real before exporting. The editable scene is preserved.

OpenMATERIAL export supports glTF/GLB and the included vehicle and pedestrian
models. Catalog models are copied or referenced rather than regenerated.
Sensor-material property files and calibrated light intensities are not
supported. Pedestrians include a skeleton but no animation
clips. The esmini preview uses ordinary GLB export.

### OpenSCENARIO XML action node editor

The add-on includes a custom Blender node editor for building the dynamic
OpenSCENARIO XML action graph. To use it click <kbd>Toggle node editor</kbd> in
the `Actions` section of the <kbd>OpenSCENARIO</kbd> panel. Click
</kbd>Add</kbd> to add nodes and then drag them around, configure and connect
them together with the mouse. The graph is exported together with the rest of
the scenario every time you export the scenario or start the esmini preview.

<img src="screenshot_node_editor.png" alt="OpenSCENARIO XML action node editor" width="800">

Available action nodes include:

- `Speed`, with absolute and relative speed targets.
- `Lane Change`, with absolute and relative lane targets.
- `Lane Offset`, with a calculated transition duration.
- `Longitudinal Distance`, with distance or time-gap targets, coordinate-system
    and displacement options, and dynamic acceleration/deceleration constraints.
- `User Defined Action`, for custom commands.

Action nodes have an `Entity` selector populated from the entities in the scene.
Longitudinal-distance actions also have a separate `Target entity` selector.
Action nodes expose a `Trigger` input and a `Complete` output. Unconnected
action triggers start at simulation time 0.0 and run in parallel. Connecting
`Complete` to another action's `Trigger` makes the second action wait for the
first action's completion.

Use `Simulation Time Trigger` for time-based starts. `Trigger OR` and `Trigger
AND` combine multiple inputs and provide a `True` output that can trigger a
subsequent action. Set their input count to the number of conditions you need
and connect every configured input before exporting. `Trigger OR` starts its
output when any input condition is true. `Trigger AND` waits until all input
conditions are true. For action outputs, these conditions refer to the source
action's completion state.

Use `Scenario Stop Trigger` to stop the overall storyboard. It can use a time
limit, a connected action or logic trigger, or both. When both are enabled, the
first condition to become true stops the scenario. Disable <kbd>Use time
limit</kbd> when the stop should be controlled only by its connected trigger.

### esmini preview mode (inside Blender)

The addon includes a preview-only esmini integration in the sidebar panel. Use
this when you want to preview entity motion in the Blender viewport. Note that
this does not bake any keyframes in Blender. To use the preview

1. Point `esmini library path` in the addon preferences to your local esmini
   shared library file (`esminiLib` / `libesminiLib`).
2. In the <kbd>Driving Scenario Creator</kbd> panel find the `esmini Preview`
   section control with the player buttons.
3. When clicking <kbd>Play</kbd>, the add-on exports a temporary scenario and
   starts esmini in headless mode.
4. Play the timeline forward to update OpenSCENARIO entity transforms from
   esmini state.
5. Click <kbd>Stop</kbd> to stop the preview and restore original authored
   transforms.

## How to run exported scenarios

With esmini available the exported scenario can be run with

    cd <export_directory>
    esmini --osc xosc/bdsc_export.xosc --window 50 50 800 400

# How to develop

For development of the add-on the [Blender VS Code
extension](https://github.com/JacquesLucke/blender_vscode) is very
recommendable. It allows hot reloading and rapid iterations.

To regenerate sign, stencil, or entity preview images, install librsvg and
ImageMagick. Use `brew install librsvg imagemagick` on macOS or `sudo apt
install librsvg2-bin imagemagick` on Ubuntu/Debian. All conversion scripts use
`rsvg-convert` to render SVGs before ImageMagick performs any PNG resizing or
cropping.

# How to run the tests

There is a handful of tests for the geometries in the `tests/` directory. They
can be run by executing pytest from the Blender python distribution in the
project root directory

    /opt/blender/<blender_version>/python/bin/pytest

If pytest is not installed use pip to install it into the Blender directory as
described with the scenariogeneration library above.

The tests can also be run and debugged from within VS Code by adding the
following line to the `.vscode/settings.json` which is generated by VS Code when
configuring/scanning for the tests

    {
        ...
        "python.defaultInterpreterPath": "/opt/blender/<blender_version>/python/bin/python3.<python_version>",
        ...
    }

## License

The add-on source code is licensed under the [GNU General Public License
version 3](LICENSE.md) or, at your option, any later version (GPL-3.0-or-later).
The GPL permits commercial use of the add-on.

The [GPLv3 Section 7 output exception](LICENSE.md#additional-permission-for-procedurally-generated-output-gplv3-section-7)
allows commercial and proprietary use, modification, and distribution of
procedurally generated output, including road geometry, built-in entity
geometry, and generated scenario files and metadata. It does not cover
pre-existing assets or artwork, even when included in an export, or change the
add-on's source code license.

Furthermore, if your enterprise has already reached a state where open source
software contribution is possible or your business has embraced open source
software long ago, your contributions and pull requests are welcome if they are
maintainable.

## Credits

Credits for the current version go to
- [pyoscx/scenarigeneration](https://github.com/pyoscx/scenariogeneration)
  developers for the .xodr/.xosc generating/writing lib used as backend
- [Archipack](https://github.com/s-leger/archipack) add-on developer(s) for
  general Blender add-on tool inspiration
- [Blender VS Code extension](https://github.com/JacquesLucke/blender_vscode)
  for quick iterative development and hot reloading
- [pyclothoids](https://github.com/phillipd94/pyclothoids) which is a Python
  wrapper for Enrico Bertolazzi's
  [Clothoids](https://github.com/ebertolazzi/Clothoids) library
- Wikipedia and its contributors for the public domain ("gemeinfrei") German
  road sign textures and road stencil designs

## Main author/maintainer contact

Please open issues and pull requests on GitHub to discuss openly. For private
support inquiries contact the repository owner via email, Twitter or create an
issue to initiate the communication. If you consider contributing large new
features please consider to have a discussion before beginning with the clean
implementation.
