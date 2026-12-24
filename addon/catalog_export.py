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
import json
import os
import shutil
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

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
                    openmaterial: bool, *, model_dir: Path | None = None,
                    absolute_paths: bool = False,
                    generated_model_stems: tuple[str, ...] = ()) -> CollectedEntries:
    '''
        One entry per used catalog entry, with model3d pointing at the
        copied asset or the original asset when model_dir is unset. Raises
        CatalogExportError for invalid entries or two different entries
        with the same name.
    '''
    result = CollectedEntries()
    sources: dict[tuple[str, str], str] = {}
    used_stems = {stem.casefold() for stem in generated_model_stems}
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
                                           Path(scenario_dir), openmaterial,
                                           model_dir=model_dir, absolute_paths=absolute_paths,
                                           used_stems=used_stems)
        if warning:
            result.warnings.append(warning)
        result.entries[entry.kind][entry.name] = with_model3d(entry.xml, model3d)
    return result


def model_reference(entry: xosc_catalog.CatalogEntry, object_name: str,
                    scenario_dir: Path, openmaterial: bool, *, model_dir: Path | None = None,
                    absolute_paths: bool = False, used_stems: set[str] | None = None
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
        model = entry.model3d_path
    else:
        model = xosc_catalog.resolve_simulator_model(entry.model3d_path)
        if model is None:
            return None, missing
    if model_dir is not None:
        if model.suffix.lower() in xosc_catalog.SIMULATOR_SUFFIXES:
            stem = model.stem
            if used_stems is not None:
                counter = 1
                while stem.casefold() in used_stems:
                    stem = f'{model.stem}_{counter}'
                    counter += 1
                used_stems.add(stem.casefold())
            target = model_dir / (stem + model.suffix)
            copy_model_file(model, target)
            model = target
        else:
            destination = model_dir / 'catalog' / entry.kind / ('entry-' + quote(entry.name, safe=''))
            model = copy_model(model, destination)
    elif absolute_paths:
        return model.resolve().as_posix(), None
    return relative_path(model, scenario_dir), None


def copy_model(model: Path, destination: Path) -> Path:
    model = model.absolute()
    files = set()
    pending = [model]
    if model.suffix.lower() == xosc_catalog.OPENMATERIAL_SUFFIX:
        geometry = xosc_catalog.resolve_model_geometry(model)
        if geometry is not None:
            pending.append(geometry)
    while pending:
        source = pending.pop()
        if source in files:
            continue
        files.add(source)
        if source.suffix.lower() not in {'.xoma', '.xomm', '.xomp', '.gltf'}:
            continue
        try:
            document = json.loads(source.read_text(encoding='utf-8-sig'))
        except (ValueError, UnicodeError):
            continue
        for uri in model_uris(document):
            parsed = urlsplit(uri)
            if parsed.scheme or parsed.netloc or not parsed.path:
                continue
            path = Path(unquote(parsed.path))
            if not path.is_absolute():
                dependency = Path(os.path.normpath(source.parent / path))
                if dependency.is_file():
                    pending.append(dependency)
    base = Path(os.path.commonpath([source.parent for source in files]))
    for source in files:
        copy_model_file(source, destination / source.relative_to(base))
    return destination / model.relative_to(base)


def copy_model_file(source: Path, target: Path):
    if source.resolve() != target.resolve():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


def model_uris(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key.lower().endswith(('uri', 'uris')):
                if isinstance(item, str):
                    yield item
                elif isinstance(item, list):
                    yield from (uri for uri in item if isinstance(uri, str))
            elif key == 'materialMapping' and isinstance(item, list):
                for row in item:
                    if isinstance(row, list):
                        yield from (uri for uri in row[1:] if isinstance(uri, str))
            yield from model_uris(item)
    elif isinstance(value, list):
        for item in value:
            yield from model_uris(item)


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
