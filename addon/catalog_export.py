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
Merge the catalog entries used by placed catalog entities into the
exported VehicleCatalog and PedestrianCatalog. Pure Python without bpy.

OpenSCENARIO allows one directory per catalog type, so external entries
can't be referenced from their own catalog next to the generated one.
'''

import datetime
import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

try:
    from . import xosc_catalog
except ImportError:  # loaded as a standalone module in tests
    import xosc_catalog

ENTITY_KINDS = ('vehicle', 'pedestrian')
FILE_HEADER_AUTHOR = 'Blender Driving Scenario Creator'


class CatalogExportError(Exception):
    '''Catalog entries can't be merged into the exported catalogs.'''


@dataclass(frozen=True)
class PlacedEntity:
    '''A catalog entity in the scene, as stored on its root object.'''
    object_name: str
    kind: str
    entry_xml: str
    catalog_name: str
    # None if unknown; relative model paths can't be resolved then.
    catalog_path: Path | None


@dataclass
class CollectedEntries:
    # kind -> entry name -> element XML with model3d set for this export
    entries: dict[str, dict[str, str]] = field(
        default_factory=lambda: {kind: {} for kind in ENTITY_KINDS})
    warnings: list[str] = field(default_factory=list)
    # object name -> name of the merged entry its CatalogReference uses
    entry_names: dict[str, str] = field(default_factory=dict)


def collect_entries(placed: list[PlacedEntity], scenario_dir: Path,
                    openmaterial: bool) -> CollectedEntries:
    '''
        One entry per used catalog entry, with model3d pointing at the
        original asset relative to the exported scenario folder. Raises
        CatalogExportError for invalid entries or two different entries
        with the same name.
    '''
    result = CollectedEntries()
    sources: dict[tuple[str, str], str] = {}
    for entity in placed:
        try:
            entry = xosc_catalog.entry_from_xml(
                entity.entry_xml, entity.catalog_name, entity.catalog_path)
        except xosc_catalog.CatalogError as error:
            raise CatalogExportError(f'{entity.object_name}: {error}') from error
        if entity.kind != entry.kind:
            raise CatalogExportError(
                f'{entity.object_name}: entity type {entity.kind} does not match '
                f'its catalog entry {entry.name} ({entry.kind})')
        result.entry_names[entity.object_name] = entry.name
        key = (entry.kind, entry.name)
        if key in sources:
            if sources[key] != entry.xml:
                raise CatalogExportError(
                    f'Different catalog entries are named {entry.name}. '
                    f'Remove one of them, e.g. {entity.object_name}.')
            continue
        sources[key] = entry.xml
        model3d, warning = model_reference(entry, entity.object_name,
                                           Path(scenario_dir), openmaterial)
        if warning:
            result.warnings.append(warning)
        result.entries[entry.kind][entry.name] = with_model3d(entry.xml, model3d)
    return result


def model_reference(entry: xosc_catalog.CatalogEntry, object_name: str,
                    scenario_dir: Path, openmaterial: bool
                    ) -> tuple[str | None, str | None]:
    '''
        (model3d to write or None to drop it, warning or None). Simulators
        resolve model3d relative to the scenario file.
    '''
    if not entry.model3d:
        return None, None
    missing = None
    if entry.model3d_path is None:
        missing = (f'Model {entry.model3d} of {object_name} '
                   f'(catalog entry {entry.name}) not found')
    if openmaterial:
        if entry.model3d_path is None:
            return entry.model3d, missing
        return relative_path(entry.model3d_path, scenario_dir), None
    # esmini can't load .xoma: use the .glb/.osgb next to it, or let it
    # draw the bounding box.
    simulator_model = xosc_catalog.resolve_simulator_model(entry.model3d_path)
    if simulator_model is None:
        return None, missing
    return relative_path(simulator_model, scenario_dir), None


def relative_path(target: Path, base: Path) -> str:
    '''
        target relative to base with forward slashes, or absolute if there
        is no relative path (different drives on Windows).
    '''
    try:
        path = os.path.relpath(target, base)
    except ValueError:
        path = str(target)
    return path.replace(os.sep, '/')


def with_model3d(xml: str, model3d: str | None) -> str:
    '''
        The entry XML with model3d set, or removed if None. Replaces the
        deprecated pedestrian model attribute.
    '''
    element = ET.fromstring(xml)
    for attribute in ('model3d', 'model'):
        element.attrib.pop(attribute, None)
    if model3d is not None:
        element.set('model3d', model3d)
    return ET.tostring(element, encoding='unicode')


def merge_into_catalog(path: Path, catalog_name: str, entries: dict[str, str],
                       replace_existing: bool = False) -> None:
    '''
        Append entries to the catalog file, creating it if needed. With
        replace_existing, an existing file (e.g. from an earlier export) is
        replaced instead. Raises CatalogExportError if an entry name is
        already used in the file.
    '''
    path = Path(path)
    if path.exists() and not replace_existing:
        try:
            tree = ET.parse(path)
        except ET.ParseError as error:
            raise CatalogExportError(f'Could not read {path}: {error}') from error
        catalog = tree.getroot().find('Catalog')
        if catalog is None:
            raise CatalogExportError(f'{path} contains no Catalog element')
    else:
        tree, catalog = _new_catalog(catalog_name)

    clashes = sorted({element.get('name') for element in catalog} & set(entries))
    if clashes:
        raise CatalogExportError(
            f'Catalog entry {", ".join(clashes)} has the same name as an exported '
            f'entity in {catalog_name}. Rename the entity.')
    for xml in entries.values():
        catalog.append(ET.fromstring(xml))
    ET.indent(tree, space='    ')
    path.parent.mkdir(parents=True, exist_ok=True)
    tree.write(path, encoding='utf-8', xml_declaration=True)


def _new_catalog(catalog_name: str) -> tuple[ET.ElementTree, ET.Element]:
    root = ET.Element('OpenSCENARIO')
    ET.SubElement(root, 'FileHeader', {
        'revMajor': '1', 'revMinor': '3',
        'date': datetime.datetime.now().replace(microsecond=0).isoformat(),
        'description': f'DSC {catalog_name}', 'author': FILE_HEADER_AUTHOR})
    catalog = ET.SubElement(root, 'Catalog', {'name': catalog_name})
    return ET.ElementTree(root), catalog
