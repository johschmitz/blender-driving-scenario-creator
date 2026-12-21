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

import importlib.util
import json
import pathlib
import sys

MODULE_PATH = pathlib.Path(__file__).parents[1] / 'addon' / 'addon_config.py'
SPEC = importlib.util.spec_from_file_location('addon_config', MODULE_PATH)
addon_config = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = addon_config
SPEC.loader.exec_module(addon_config)


def test_read_missing_file_returns_empty(tmp_path):
    assert addon_config.read_config(tmp_path / 'config.json') == {}


def test_read_invalid_json_or_non_object_returns_empty(tmp_path):
    path = tmp_path / 'config.json'
    path.write_text('{not json', encoding='utf-8')
    assert addon_config.read_config(path) == {}
    path.write_text('[1, 2]', encoding='utf-8')
    assert addon_config.read_config(path) == {}


def test_update_keeps_other_keys(tmp_path):
    path = tmp_path / 'config.json'
    addon_config.update_config(path, esmini_library_path='/lib/esmini.so')

    addon_config.update_config(path, catalog_paths=['/a/V.xosc', '/b'])
    addon_config.update_config(path, esmini_library_path='/other.so')

    assert json.loads(path.read_text(encoding='utf-8')) == {
        'esmini_library_path': '/other.so',
        'catalog_paths': ['/a/V.xosc', '/b'],
    }


def test_update_creates_missing_folder(tmp_path):
    path = tmp_path / 'sub' / 'config.json'

    assert addon_config.update_config(path, catalog_paths=[]) is True
    assert addon_config.read_config(path) == {'catalog_paths': []}


def test_update_failure_returns_false(tmp_path):
    blocker = tmp_path / 'file'
    blocker.write_text('x', encoding='utf-8')

    assert addon_config.update_config(blocker / 'config.json', a=1) is False


def test_read_string_list_filters_invalid_values(tmp_path):
    path = tmp_path / 'config.json'
    path.write_text(json.dumps({'catalog_paths': ['/a', 3, '', '/b'],
                                'other': 'x'}), encoding='utf-8')

    assert addon_config.read_string_list(path, 'catalog_paths') == ['/a', '/b']
    assert addon_config.read_string_list(path, 'other') == []
    assert addon_config.read_string_list(path, 'missing') == []


def test_update_refuses_to_overwrite_invalid_json(tmp_path):
    path = tmp_path / 'config.json'
    path.write_text('{"catalog_paths": ["/a"], broken', encoding='utf-8')

    assert addon_config.update_config(path, esmini_library_path='/x.so') is False
    assert path.read_text(encoding='utf-8') == '{"catalog_paths": ["/a"], broken'


def test_update_leaves_no_temporary_files(tmp_path):
    path = tmp_path / 'config.json'

    addon_config.update_config(path, a=1)
    addon_config.update_config(path, b=2)

    assert sorted(p.name for p in tmp_path.iterdir()) == ['config.json']
