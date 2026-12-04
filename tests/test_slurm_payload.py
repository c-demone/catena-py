# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
import pytest

from catena.lib.slurm_payload import flags, memory_mb, no_val, submit_body, time_minutes, to_v39


@pytest.mark.parametrize('value,mb', [
    (256, 256), ('256', 256), ('512M', 512), ('2G', 2048), ('2GB', 2048), ('1.5G', 1536), ('1T', 1048576),
])
def test_memory_mb(value, mb):
    assert memory_mb(value) == mb


@pytest.mark.parametrize('value,minutes', [
    (30, 30), ('30', 30), ('05:00', 5), ('05:01', 6), ('01:30:00', 90),
    ('1-00', 1440), ('1-02:30', 1590), ('2-00:00:30', 2881),
])
def test_time_minutes(value, minutes):
    assert time_minutes(value) == minutes


def test_bad_values_raise():
    with pytest.raises(ValueError):
        memory_mb('lots')
    with pytest.raises(ValueError):
        time_minutes('soon')


def test_flags_are_upper_case_lists():
    assert flags('end') == ['END']
    assert flags(['begin', 'END']) == ['BEGIN', 'END']


def test_to_v39_converts_and_renames():
    job = {'name': 'a', 'current_directory': '/w', 'standard_out': 'o', 'standard_in': 'i',
           'memory_per_node': '1G', 'time_limit': '00:10:00', 'mail_type': ['NONE'],
           'exclusive': 'user', 'partition': None,
           'environment': {'A': '1', 'B': 'x=y'}}
    out = to_v39(job, '#!/bin/bash\n')
    assert out['current_working_directory'] == '/w'
    assert out['standard_output'] == 'o' and out['standard_input'] == 'i'
    assert out['memory_per_node'] == no_val(1024)
    assert out['time_limit'] == {'set': True, 'infinite': False, 'number': 10}
    assert 'mail_type' not in out and 'partition' not in out
    assert out['exclusive'] == ['USER']
    assert out['environment'] == ['A=1', 'B=x=y']
    assert out['script'] == '#!/bin/bash\n'


def test_submit_body_puts_script_at_top_level_and_in_job():
    body = submit_body({'name': 'a'}, 'S')
    assert body['script'] == 'S' and body['job']['script'] == 'S'
