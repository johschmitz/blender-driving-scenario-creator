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
Read Vehicle and Pedestrian entries from ASAM OpenSCENARIO XML catalogs.

Pure Python without bpy so it can be tested outside Blender.
'''

import copy
import logging
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

SUPPORTED_ENTRY_KINDS = {'Vehicle': 'vehicle', 'Pedestrian': 'pedestrian'}
# entity_subtype of entities placed from a catalog entry.
CATALOG_ENTITY_SUBTYPE = 'catalog'
CATALOG_FILE_SUFFIX = '.xosc'
# Display geometry Blender can import, in order of preference.
GEOMETRY_SUFFIXES = ('.glb', '.gltf')
# Model files esmini can load, in order of preference.
SIMULATOR_SUFFIXES = ('.glb', '.osgb')
OPENMATERIAL_SUFFIX = '.xoma'
# xsd:double without NaN/INF, which Python's float() would also accept.
_NUMBER = re.compile(r'[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?')


class CatalogError(Exception):
    '''A catalog file can't be read at all.'''


class _EntryError(Exception):
    '''A single catalog entry is invalid and gets skipped.'''


@dataclass(frozen=True)
class BoundingBox:
    center: tuple[float, float, float]
    length: float
    width: float
    height: float


@dataclass(frozen=True)
class Axle:
    max_steering: float
    wheel_diameter: float
    track_width: float
    position_x: float
    position_z: float


@dataclass(frozen=True)
class CatalogEntry:
    catalog_name: str
    # None if unknown; relative model paths can't be resolved then.
    catalog_path: Path | None
    kind: str
    name: str
    category: str
    bounding_box: BoundingBox
    front_axle: Axle | None
    rear_axle: Axle | None
    additional_axles: tuple[Axle, ...]
    scale_mode: str | None
    # model3d as written in the catalog, and the file it points at if found.
    model3d: str | None
    model3d_path: Path | None
    # The entry element serialized verbatim, parameters unresolved.
    xml: str


@dataclass(frozen=True)
class Catalog:
    name: str
    path: Path
    entries: tuple[CatalogEntry, ...]
    # (entry name, reason) for every entry that was not loaded.
    skipped: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class CatalogLoadResult:
    path: Path
    catalog: Catalog | None
    error: str | None


def load_catalog(path: Path) -> Catalog:
    '''
        Read one catalog file. Raises CatalogError if the file can't be read.
    '''
    path = Path(path)
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError, RecursionError) as error:
        raise CatalogError(f'Could not read catalog {path}: {error}') from error
    catalog_element = root if root.tag == 'Catalog' else root.find('Catalog')
    if catalog_element is None:
        raise CatalogError(f'{path} contains no Catalog element')
    catalog_name = catalog_element.get('name')
    if not catalog_name:
        raise CatalogError(f'Catalog in {path} has no name')

    entries = []
    skipped = []
    for element in catalog_element:
        name = element.get('name', '<unnamed>')
        try:
            if any(entry.name == name for entry in entries):
                raise _EntryError('duplicate entry name, the first one is used')
            entries.append(_read_entry(element, catalog_name, path))
        except (_EntryError, RecursionError) as error:
            logger.info('Skipping catalog entry %s in %s: %s', name, path, error)
            skipped.append((name, str(error) or 'entry is nested too deeply'))
    return Catalog(catalog_name, path, tuple(entries), tuple(skipped))


def entry_from_xml(xml: str, catalog_name: str,
                   catalog_path: Path | None) -> CatalogEntry:
    '''
        Rebuild an entry from its serialized element, e.g. the copy stored
        on a placed entity. model3d is resolved from catalog_path again.
        Raises CatalogError if the element is invalid.
    '''
    try:
        element = ET.fromstring(xml)
        return _read_entry(element, catalog_name,
                           None if catalog_path is None else Path(catalog_path))
    except (ET.ParseError, _EntryError, RecursionError) as error:
        raise CatalogError(f'Invalid catalog entry: {error}') from error


def load_catalogs(paths: Iterable[Path],
                  load_file: Callable[[Path], CatalogLoadResult] | None = None
                  ) -> tuple[CatalogLoadResult, ...]:
    '''
        Read catalog files and folders. A folder means every .xosc file
        directly inside it. Errors are reported per path, never raised.
        load_file reads a single file, e.g. through a CatalogCache.
    '''
    load_file = load_file or _load_result
    results = []
    for path in map(Path, paths):
        if path.is_dir():
            try:
                files = sorted(child for child in path.iterdir()
                               if child.is_file()
                               and child.suffix.lower() == CATALOG_FILE_SUFFIX)
            except OSError as error:
                results.append(CatalogLoadResult(
                    path, None, f'Could not read folder {path}: {error}'))
                continue
            if not files:
                results.append(CatalogLoadResult(
                    path, None, f'Folder {path} contains no .xosc catalog files'))
            results.extend(load_file(file) for file in files)
        else:
            results.append(load_file(path))
    return tuple(results)


class CatalogCache:
    '''
        Keep parsed catalogs and re-read a file only when its modification
        time changes. Folders are listed again on every load.
    '''

    def __init__(self) -> None:
        self._results: dict[Path, tuple[int, CatalogLoadResult]] = {}
        self._requested: set[Path] = set()

    def load(self, paths: Iterable[Path]) -> tuple[CatalogLoadResult, ...]:
        self._requested = set()
        results = load_catalogs(paths, self._load_file)
        # Forget catalogs that are no longer registered.
        for path in set(self._results) - self._requested:
            del self._results[path]
        return results

    def cached_paths(self) -> set[Path]:
        return set(self._results)

    def _load_file(self, path: Path) -> CatalogLoadResult:
        self._requested.add(path)
        try:
            modified = path.stat().st_mtime_ns
        except OSError:
            self._results.pop(path, None)
            return _load_result(path)
        cached = self._results.get(path)
        if cached is not None and cached[0] == modified:
            return cached[1]
        result = _load_result(path)
        self._results[path] = (modified, result)
        return result


def filter_entries(entries: Iterable[CatalogEntry],
                   text: str) -> tuple[CatalogEntry, ...]:
    '''
        Entries whose name, category or catalog name contains text,
        ignoring case. Blank text keeps all entries.
    '''
    needle = text.strip().casefold()
    if not needle:
        return tuple(entries)
    return tuple(entry for entry in entries
                 if needle in entry.name.casefold()
                 or needle in entry.category.casefold()
                 or needle in entry.catalog_name.casefold())


def resolve_model_geometry(model_path: Path | None) -> Path | None:
    '''
        Return the glTF file Blender can display for a catalog model, or None.
    '''
    return _resolve_with_suffixes(model_path, GEOMETRY_SUFFIXES)


def resolve_simulator_model(model_path: Path | None) -> Path | None:
    '''
        Return the model file esmini can load for a catalog model, or None.
    '''
    return _resolve_with_suffixes(model_path, SIMULATOR_SUFFIXES)


def _load_result(path: Path) -> CatalogLoadResult:
    try:
        return CatalogLoadResult(path, load_catalog(path), None)
    except CatalogError as error:
        logger.warning('%s', error)
        return CatalogLoadResult(path, None, str(error))


def _resolve_with_suffixes(model_path: Path | None,
                           suffixes: tuple[str, ...]) -> Path | None:
    if model_path is None:
        return None
    model_path = Path(model_path)
    suffix = model_path.suffix.lower()
    if suffix == OPENMATERIAL_SUFFIX:
        # OpenMATERIAL keeps the geometry next to the .xoma with the same stem.
        for candidate_suffix in suffixes:
            candidate = model_path.with_suffix(candidate_suffix)
            if candidate.is_file():
                return candidate
        return None
    if suffix in suffixes and model_path.is_file():
        return model_path
    return None


def _read_entry(element: ET.Element, catalog_name: str,
                catalog_path: Path | None) -> CatalogEntry:
    kind = SUPPORTED_ENTRY_KINDS.get(element.tag)
    if kind is None:
        raise _EntryError(f'unsupported entry type {element.tag}')
    name = element.get('name')
    if not name:
        raise _EntryError('entry has no name')
    values = _ParameterValues(element)
    category = values.text(element, f'{kind}Category')
    if kind == 'vehicle' and category == 'trailer':
        raise _EntryError('trailer vehicles are not supported')

    front_axle = rear_axle = None
    additional_axles: tuple[Axle, ...] = ()
    if kind == 'vehicle':
        front_axle, rear_axle, additional_axles = _read_axles(element, values)

    model3d = _read_model_reference(element, values)
    return CatalogEntry(
        catalog_name=catalog_name,
        catalog_path=catalog_path,
        kind=kind,
        name=name,
        category=category,
        bounding_box=_read_bounding_box(element, values),
        front_axle=front_axle,
        rear_axle=rear_axle,
        additional_axles=additional_axles,
        scale_mode=_read_property(element, 'scaleMode'),
        model3d=model3d,
        model3d_path=_find_model(model3d, catalog_path),
        xml=_serialize(element),
    )


def _read_model_reference(element: ET.Element,
                          values: '_ParameterValues') -> str | None:
    '''
        model3d (or the deprecated pedestrian model attribute). A parameter
        without default keeps the raw value instead of skipping the entry.
    '''
    attribute = 'model3d' if element.get('model3d') else 'model'
    raw = element.get(attribute)
    if not raw:
        return None
    try:
        return values.text(element, attribute)
    except _EntryError:
        return raw


def _read_bounding_box(element: ET.Element,
                       values: '_ParameterValues') -> BoundingBox:
    center = element.find('BoundingBox/Center')
    dimensions = element.find('BoundingBox/Dimensions')
    if center is None or dimensions is None:
        raise _EntryError('missing BoundingBox with Center and Dimensions')
    return BoundingBox(
        center=(values.number(center, 'x'), values.number(center, 'y'),
                values.number(center, 'z')),
        length=values.positive(dimensions, 'length'),
        width=values.positive(dimensions, 'width'),
        height=values.positive(dimensions, 'height'),
    )


def _read_axles(element: ET.Element, values: '_ParameterValues'
                ) -> tuple[Axle, Axle, tuple[Axle, ...]]:
    axles = element.find('Axles')
    front = None if axles is None else axles.find('FrontAxle')
    rear = None if axles is None else axles.find('RearAxle')
    if front is None or rear is None:
        raise _EntryError('missing Axles with FrontAxle and RearAxle')
    additional = tuple(_read_axle(axle, values)
                       for axle in axles.findall('AdditionalAxle'))
    return _read_axle(front, values), _read_axle(rear, values), additional


def _read_axle(axle: ET.Element, values: '_ParameterValues') -> Axle:
    return Axle(
        max_steering=values.number(axle, 'maxSteering'),
        wheel_diameter=values.number(axle, 'wheelDiameter'),
        track_width=values.number(axle, 'trackWidth'),
        position_x=values.number(axle, 'positionX'),
        position_z=values.number(axle, 'positionZ'),
    )


def _read_property(element: ET.Element, name: str) -> str | None:
    for prop in element.findall('Properties/Property'):
        if prop.get('name') == name:
            return prop.get('value')
    return None


def _find_model(model3d: str | None, catalog_path: Path | None) -> Path | None:
    '''
        Find the file model3d points at. Simulators resolve it relative to
        the scenario file, which isn't known here, so try the catalog folder
        and then each parent folder.
    '''
    if not model3d:
        return None
    # Catalogs written on Windows may use backslashes.
    model = Path(model3d.replace('\\', '/'))
    try:
        if model.is_absolute():
            return model.resolve() if model.is_file() else None
        if catalog_path is None:
            return None
        catalog_dir = catalog_path.resolve().parent
        for base in (catalog_dir, *catalog_dir.parents):
            candidate = (base / model).resolve()
            if candidate.is_file():
                return candidate
    except (OSError, ValueError) as error:
        # E.g. a file name that is too long: treat the model as not found.
        logger.info('Could not look up model %s: %s', model3d, error)
    return None


def _serialize(element: ET.Element) -> str:
    standalone = copy.copy(element)
    # Drop the whitespace that follows the element in the catalog file.
    standalone.tail = None
    return ET.tostring(standalone, encoding='unicode')


class _ParameterValues:
    '''
        Attribute values with $Parameter references resolved from the
        entry's ParameterDeclarations defaults.
    '''

    def __init__(self, element: ET.Element):
        self.defaults = {
            declaration.get('name'): declaration.get('value')
            for declaration in element.findall(
                'ParameterDeclarations/ParameterDeclaration')
        }

    def text(self, element: ET.Element, attribute: str) -> str:
        value = element.get(attribute)
        if value is None:
            raise _EntryError(f'missing attribute {attribute} on {element.tag}')
        if not value.startswith('$'):
            return value
        if value.startswith('${'):
            raise _EntryError(f'expression {value} is not supported')
        resolved = self.defaults.get(value[1:])
        if resolved is None or resolved.startswith('$'):
            raise _EntryError(f'parameter {value} has no default value')
        return resolved

    def number(self, element: ET.Element, attribute: str) -> float:
        value = self.text(element, attribute).strip()
        if not _NUMBER.fullmatch(value):
            raise _EntryError(
                f'{element.tag} {attribute}="{value}" is not a finite number')
        return float(value)

    def positive(self, element: ET.Element, attribute: str) -> float:
        value = self.number(element, attribute)
        if value <= 0.0:
            raise _EntryError(
                f'{element.tag} {attribute}="{value}" must be greater than 0')
        return value
