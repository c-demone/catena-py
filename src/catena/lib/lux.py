# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0
"""
Catena side of the Lux contract. Catena never reads or writes data itself;
it only tells each task where its inputs and outputs live via env vars:

    LUX_ROOT, LUX_RUN, LUX_TASK
    LUX_IN_<NAME>  = <root>/<run>/<producer>/<output>
    LUX_OUT_<NAME> = <root>/<run>/<task>/<name>
"""
import os
import time
import uuid
from pathlib import Path
from typing import Dict, Optional


def new_run_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]


def default_root() -> str:
    return os.environ.get("LUX_ROOT", str(Path.home() / "lux"))


def parse_ref(ref: str):
    """'clean.rates' -> ('clean', 'rates')"""
    task, sep, output = ref.partition(".")
    if not sep or not task or not output:
        raise ValueError(f"input reference '{ref}' must look like '<job>.<output>'")
    return task, output


def task_env(root: str, run_id: str, task: str,
             inputs: Optional[Dict[str, str]],
             outputs: Optional[Dict[str, dict]]) -> Dict[str, str]:
    run_dir = Path(root) / run_id
    env = {"LUX_ROOT": str(root), "LUX_RUN": run_id, "LUX_TASK": task}
    for name, ref in (inputs or {}).items():
        producer, output = parse_ref(ref)
        env[f"LUX_IN_{name.upper()}"] = str(run_dir / producer / output)
    for name in (outputs or {}):
        env[f"LUX_OUT_{name.upper()}"] = str(run_dir / task / name)
    return env


def wrap_script(script: str, task: str, outputs: Optional[Dict[str, dict]]) -> str:
    """
    Wrap a rendered job script (any language, with its own shebang) in a bash
    driver that runs it and then seals every declared Lux output it left
    unsealed. A declared output that is missing fails the job, so afterok
    children never start on incomplete data.

    Sealing uses the `lux` binary if it is on PATH, else `python3 -m lux`.
    """
    if not outputs:
        return script

    marker = f"CATENA_SCRIPT_{uuid.uuid4().hex}"
    checks = "\n".join(
        f'lux_finish "{name}" "$LUX_OUT_{name.upper()}" || rc=3'
        for name in outputs
    )
    return f"""#!/bin/bash
# --- catena driver for task '{task}' ---
task_script="$(mktemp "${{TMPDIR:-/tmp}}/catena-{task}-XXXXXX")"
trap 'rm -f "$task_script"' EXIT
cat > "$task_script" <<'{marker}'
{script.rstrip()}
{marker}
chmod +x "$task_script"

"$task_script"
rc=$?
[ $rc -ne 0 ] && exit $rc

lux_seal() {{
    if command -v lux >/dev/null 2>&1; then lux seal "$1"; else python3 -m lux seal "$1"; fi
}}

lux_finish() {{
    if [ -f "$2/_lux.json" ]; then return 0; fi
    if [ ! -d "$2" ]; then echo "catena: output '$1' was declared but never written ($2)" >&2; return 1; fi
    lux_seal "$2" >/dev/null || {{ echo "catena: failed to seal output '$1'" >&2; return 1; }}
}}

{checks}
exit $rc
"""
