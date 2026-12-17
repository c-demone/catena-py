# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
# PyInstaller spec for the frozen catena that catena-app bundles and starts as
# its sidecar (`catena serve --port 0 --ready-json`). Built per OS by the
# release workflow; build it yourself with:
#   pip install ".[all]" pyinstaller && pyinstaller packaging/sidecar/catena.spec
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

hidden = (collect_submodules('catena') + collect_submodules('lux')
          + collect_submodules('uvicorn') + collect_submodules('keyring.backends'))
datas = (collect_data_files('catena') + collect_data_files('textual')
         + copy_metadata('catena'))

# polars is left out: only jobs use it (lux.read on the cluster)
a = Analysis(['entry.py'], pathex=[], datas=datas, hiddenimports=hidden,
             excludes=['tkinter', 'IPython', 'matplotlib', 'pytest', 'polars'])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='catena', console=True,
          strip=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name='catena', strip=False, upx=False)
