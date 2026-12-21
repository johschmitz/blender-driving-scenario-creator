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
Read and update the addon's JSON config file key by key, so settings that
are stored there (esmini library path, catalog paths) don't overwrite each
other. Pure Python without bpy.
'''

import contextlib
import json
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def read_config(path: Path) -> dict[str, Any]:
    '''
        Return the config as a dict, or an empty dict if it can't be read.
    '''
    try:
        with Path(path).open('r', encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def update_config(path: Path, **values: Any) -> bool:
    '''
        Set the given keys and keep all others. Returns False on failure.
        An existing file that isn't a valid JSON object is left untouched,
        so a damaged file never loses the settings it still holds.
    '''
    path = Path(path)
    data = _read_existing(path)
    if data is None:
        logger.warning('Not updating config %s: it is not a valid JSON object', path)
        return False
    data.update(values)
    temporary = path.with_name(path.name + '.tmp')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with temporary.open('w', encoding='utf-8') as handle:
            json.dump(data, handle, indent=2)
        # Atomic, so a crash mid-write can't leave a half-written config.
        os.replace(temporary, path)
    except OSError as error:
        logger.warning('Could not write config %s: %s', path, error)
        with contextlib.suppress(OSError):
            temporary.unlink()
        return False
    return True


def _read_existing(path: Path) -> dict[str, Any] | None:
    '''
        The current config, {} if there is none, or None if it's invalid.
    '''
    try:
        text = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        return {}
    except OSError:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def read_string_list(path: Path, key: str) -> list[str]:
    '''
        Return the non-empty strings stored as a list under key.
    '''
    value = read_config(path).get(key)
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str) and item]
