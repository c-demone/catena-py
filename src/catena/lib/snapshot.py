# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0
"""
Code snapshots: the project's files as they were when a run started.

Each run records which code it ran. The files are copied once per distinct version
into `<lux_root>/_code/<hash>/`; the hash comes from the files' paths and contents,
so running the same code again stores nothing new.

* Runs that share a filesystem with this machine: catena writes the folder itself,
  and jobs keep running in the project folder as before; the snapshot is the record.
* Remote runs (a `work_dir` profile, or a team server): the snapshot travels inside
  the first jobs' driver scripts as a compressed archive, is unpacked once into
  `_code/<hash>/` on the cluster, and every job runs in its own copy of it
  (`$LUX_ROOT/$LUX_RUN/_catena/code`), so a job's writes never change the snapshot.

What's left out: `.git` and other tool folders, anything the project's `.gitignore`
names, the Lux data folder, and the manifest's `snapshot.exclude` patterns. A
snapshot bigger than its limit is refused with the biggest files named; the limit
is `snapshot.max_mb` in the manifest, else $CATENA_SNAPSHOT_MAX_MB, else 50.
"""
from __future__ import annotations

import base64
import fnmatch
import gzip
import hashlib
import io
import json
import os
import tarfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Optional, Tuple

DEFAULT_MAX_MB = 50.0

#: folders never copied: version control, caches, environments, catena's own
SKIP_DIRS = frozenset({'.git', '.hg', '.svn', '.catena', '__pycache__', '.ipynb_checkpoints',
                       'node_modules', '.venv', 'venv', '.mypy_cache', '.pytest_cache',
                       '.ruff_cache', '.tox', '.idea', '.vscode'})
SKIP_FILES = frozenset({'.DS_Store', 'Thumbs.db'})

#: how many files a run record lists (the archive always has them all)
LISTED = 2000


class SnapshotTooBig(ValueError):
    pass


@dataclass
class Snapshot:
    hash: str
    files: List[Dict[str, Any]]
    bytes: int
    archive: bytes = field(repr=False)

    def record(self) -> Dict[str, Any]:
        """What a run keeps about its code."""
        return {'hash': self.hash, 'files': len(self.files), 'bytes': self.bytes,
                'listed': self.files[:LISTED]}

    def payload(self) -> str:
        return base64.b64encode(self.archive).decode('ascii')


def settings(spec: Optional[Dict[str, Any]]) -> Tuple[bool, float, List[str]]:
    """(enabled, max_mb, exclude) from a manifest's `snapshot:` section and the environment."""
    spec = spec or {}
    enabled = spec.get('enabled', True) is not False
    env = os.environ.get('CATENA_SNAPSHOT_MAX_MB')
    max_mb = spec.get('max_mb')
    if max_mb is None:
        max_mb = float(env) if env else DEFAULT_MAX_MB
    exclude = list(spec.get('exclude') or [])
    return enabled, float(max_mb), exclude


def _gitignore(base: Path) -> List[str]:
    f = base / '.gitignore'
    if not f.is_file():
        return []
    out = []
    for line in f.read_text(errors='replace').splitlines():
        line = line.strip()
        if line and not line.startswith(('#', '!')):
            out.append(line)
    return out


def _ignored(rel: PurePosixPath, is_dir: bool, patterns: Iterable[str]) -> bool:
    """A small .gitignore matcher: names, globs, `dir/` and `/anchored` patterns."""
    path = str(rel)
    for p in patterns:
        dir_only = p.endswith('/')
        p = p.rstrip('/')
        if dir_only and not is_dir:
            continue
        if p.startswith('/'):
            if fnmatch.fnmatch(path, p[1:]):
                return True
        elif '/' in p:
            if fnmatch.fnmatch(path, p) or fnmatch.fnmatch(path, f'*/{p}'):
                return True
        elif fnmatch.fnmatch(rel.name, p):
            return True
    return False


def collect(base: Path, max_mb: float = DEFAULT_MAX_MB, exclude: Iterable[str] = (),
            skip: Iterable[Path] = ()) -> Snapshot:
    """The project under `base` as a deterministic .tar.gz and its hash."""
    base = Path(base).resolve()
    patterns = _gitignore(base) + list(exclude)
    skipped = {Path(s).resolve() for s in skip}
    files: List[Tuple[PurePosixPath, Path]] = []
    for root, dirs, names in os.walk(base):
        here = Path(root)
        rel_root = PurePosixPath(here.relative_to(base).as_posix()) if here != base else PurePosixPath()
        keep = []
        for d in sorted(dirs):
            full = here / d
            rel = rel_root / d
            if d in SKIP_DIRS or full.resolve() in skipped or full.is_symlink() \
                    or _ignored(rel, True, patterns):
                continue
            keep.append(d)
        dirs[:] = keep
        for n in sorted(names):
            full = here / n
            rel = rel_root / n
            if n in SKIP_FILES or full.is_symlink() or not full.is_file() \
                    or _ignored(rel, False, patterns):
                continue
            files.append((rel, full))
    files.sort(key=lambda x: str(x[0]))

    total = sum(f.stat().st_size for _, f in files)
    limit = int(max_mb * 1024 * 1024)
    if total > limit:
        biggest = sorted(files, key=lambda x: -x[1].stat().st_size)[:5]
        # name the files that matter: the big ones, not four small ones after them (E4)
        big = [x for x in biggest if x[1].stat().st_size * 20 >= limit] or biggest
        names = ', '.join(f"{r} ({_mb(f.stat().st_size)})" for r, f in big)
        raise SnapshotTooBig(
            f"the project's code is {_mb(total)}, over the snapshot limit of {_mb(limit)}. "
            f"Biggest files: {names}. Leave data out with .gitignore or snapshot.exclude, "
            f"or raise snapshot.max_mb in the manifest")

    listed, digest = [], hashlib.sha256()
    buf = io.BytesIO()
    # mtime=0 in the gzip header too, so the same files give the same bytes. Level 6, as
    # git archive and gzip use: level 9 took three times as long for a few % less (E4)
    with gzip.GzipFile(fileobj=buf, mode='wb', mtime=0, compresslevel=6) as gz, \
            tarfile.open(fileobj=gz, mode='w', format=tarfile.PAX_FORMAT) as tar:
        for rel, full in files:
            data = full.read_bytes()
            sha = hashlib.sha256(data).hexdigest()
            digest.update(f"{rel}\0{sha}\n".encode())
            listed.append({'path': str(rel), 'size': len(data), 'sha256': sha})
            info = tarfile.TarInfo(str(rel))
            info.size = len(data)
            info.mtime = 0
            info.mode = 0o755 if os.access(full, os.X_OK) else 0o644
            info.uid = info.gid = 0
            info.uname = info.gname = ''
            tar.addfile(info, io.BytesIO(data))
    return Snapshot(hash=digest.hexdigest()[:16], files=listed, bytes=total,
                    archive=buf.getvalue())


def store(snap: Snapshot, lux_root: str) -> Path:
    """Unpack the snapshot into <lux_root>/_code/<hash>/ (once) and return that folder."""
    target = Path(lux_root) / '_code' / snap.hash
    if target.is_dir():
        os.utime(target)                     # in use again: catena gc leaves recent ones
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{snap.hash}.tmp-{os.getpid()}"
    with tarfile.open(fileobj=io.BytesIO(snap.archive), mode='r:gz') as tar:
        tar.extractall(tmp, filter='data')
    (tmp / '.catena-snapshot.json').write_text(json.dumps(snap.record(), indent=1))
    try:
        tmp.rename(target)
    except OSError:                          # another run stored the same code first
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
    return target


def driver_block(hash_: str, payload: Optional[str], marker: str, move: bool = True) -> str:
    """
    Bash for a remote job's driver: unpack the snapshot into $LUX_ROOT/_code/<hash>
    (jobs that carry it), wait for it (jobs that don't), then run in this run's own
    copy at $LUX_ROOT/$LUX_RUN/_catena/code. With `move=False` (a job that names
    its own current_directory) the snapshot is put in place but the job stays put.
    """
    unpack = ""
    if payload:
        unpack = f"""if [ ! -d "$catena_code" ]; then
    catena_tmp="$catena_code.tmp-$$"
    mkdir -p "$catena_tmp" && base64 -d > "$catena_tmp.tgz" <<'{marker}'
{payload}
{marker}
    if tar xzf "$catena_tmp.tgz" -C "$catena_tmp"; then
        mv -T "$catena_tmp" "$catena_code" 2>/dev/null || rm -rf "$catena_tmp"
    else
        rm -rf "$catena_tmp"
    fi
    rm -f "$catena_tmp.tgz"
fi
"""
    if not move:
        return f"""# --- the run's code snapshot ({hash_}) ---
catena_code="$LUX_ROOT/_code/{hash_}"
mkdir -p "$LUX_ROOT/_code" 2>/dev/null
{unpack}"""
    return f"""# --- the run's code snapshot ({hash_}) ---
catena_code="$LUX_ROOT/_code/{hash_}"
mkdir -p "$LUX_ROOT/_code" 2>/dev/null
{unpack}for _ in $(seq 1 300); do [ -d "$catena_code" ] && break; sleep 1; done
[ -d "$catena_code" ] || {{ echo "catena: the run's code ($catena_code) never arrived" >&2; exit 6; }}
catena_run_code="$LUX_ROOT/$LUX_RUN/_catena/code"
if mkdir -p "$(dirname "$catena_run_code")" && mkdir "$catena_run_code.lock" 2>/dev/null; then
    [ -d "$catena_run_code" ] || cp -a --reflink=auto "$catena_code" "$catena_run_code" 2>/dev/null \\
        || cp -a "$catena_code" "$catena_run_code"
else
    for _ in $(seq 1 300); do [ -d "$catena_run_code" ] && break; sleep 1; done
fi
cd "$catena_run_code" || exit 6
"""


def _mb(n: int) -> str:
    """A size for a message: KB under a megabyte, so a small file never reads 0.0 MB."""
    if n < 1024 * 1024:
        return f"{max(n / 1024, 0.1):.1f} KB" if n else "0 KB"
    return f"{n / 1024 / 1024:.1f} MB"
