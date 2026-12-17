# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""Smoke test of a frozen catena: start it as catena-app does, wait for the ready
line, call the API, stop it.   python smoke.py path/to/catena[.exe]"""
import json
import subprocess
import sys
import urllib.request

exe = sys.argv[1]
print(subprocess.run([exe, 'version'], capture_output=True, text=True, check=True).stdout.strip())
proc = subprocess.Popen([exe, 'serve', '--port', '0', '--ready-json', '--no-plugins'],
                        stdout=subprocess.PIPE, text=True)
try:
    ready = json.loads(proc.stdout.readline())
    assert ready['event'] == 'ready', ready
    health = json.load(urllib.request.urlopen(ready['api'] + '/health', timeout=10))
    req = urllib.request.Request(ready['api'] + '/clusters',
                                 headers={'Authorization': f"Bearer {ready['token']}"})
    clusters = json.load(urllib.request.urlopen(req, timeout=10))
    assert health['ok'] and isinstance(clusters, list), (health, clusters)
    print(f"ready on {ready['url']}, catena {health['version']}: ok")
finally:
    proc.terminate()
    proc.wait(timeout=20)
