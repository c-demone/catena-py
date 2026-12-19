# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""Each user's own ssh key for reading files on a cluster (team servers)."""
import os
import subprocess

import pytest

from catena.identity import acting_as
from catena.lib import files

from test_cluster_store import stored, team  # noqa: F401 (fixtures)
from test_multiuser import ALICE, as_, vault  # noqa: F401 (fixture)

pytest.importorskip('cryptography')


def test_api_makes_shows_and_removes_a_key(team, stored):
    assert team.get('/api/v1/me/ssh-keys/hpc', **as_('alice')).json()['public_key'] is None
    r = team.post('/api/v1/me/ssh-keys/hpc', **as_('alice'))
    assert r.status_code == 201, r.text
    made = r.json()
    assert made['public_key'].startswith('ssh-ed25519 ')
    assert made['authorized_keys'] == f"restrict {made['public_key']}"
    # the private half is never served
    shown = team.get('/api/v1/me/ssh-keys/hpc', **as_('alice')).json()
    assert shown['public_key'] == made['public_key'].rsplit(' ', 1)[0]
    assert 'PRIVATE' not in str(shown)
    assert team.get('/api/v1/me/ssh-keys/hpc', **as_('bob')).json()['public_key'] is None
    assert team.post('/api/v1/me/ssh-keys/nope', **as_('alice')).status_code == 404
    assert team.delete('/api/v1/me/ssh-keys/hpc', **as_('alice')).status_code == 204
    assert team.delete('/api/v1/me/ssh-keys/hpc', **as_('alice')).status_code == 404
    actions = [e['action'] for e in team.get('/api/v1/audit', **as_('admin')).json()]
    assert actions[:2] == ['ssh_keys.delete', 'ssh_keys.create']


class Profile:
    ssh_files = 'svc@login'


def test_runs_files_are_read_with_the_owners_key(team, stored, monkeypatch):
    with acting_as(ALICE):
        files.make_user_key('alice', 'hpc')
        from catena.clusters import set_my_settings
        set_my_settings('hpc', {'ssh_files': '{user}@login.hpc'})
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        keyfile = cmd[cmd.index('-i') + 1]
        assert oct(os.stat(keyfile).st_mode & 0o777) == '0o600'
        assert 'OPENSSH PRIVATE KEY' in open(keyfile).read()
        return subprocess.CompletedProcess(cmd, 0, 'log text\n', '')

    monkeypatch.setattr(files.subprocess, 'run', fake_run)
    with acting_as(ALICE):
        f = files.files_for('hpc', Profile(), remote=True, owner='alice')
        assert f.read('/home/alice_u/x.out') == 'log text\n'
    keyfile = calls[0][calls[0].index('-i') + 1]
    assert calls[0][calls[0].index('-i') + 2:][:3] == ['-o', 'IdentitiesOnly=yes', 'alice_u@login.hpc']
    del f
    assert not os.path.exists(keyfile)                       # removed with the reader

    # bob has no key: the server's own ssh setup, as before
    b = files.files_for('hpc', Profile(), remote=True, owner='bob')
    assert b.target == 'svc@login' and b._key is None
