# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0
"""
Catena side of the Lux contract. Catena never reads or writes data itself;
it only tells each task where its inputs and outputs live via env vars:

    LUX_ROOT, LUX_RUN, LUX_TASK
    LUX_IN_<NAME>  = <root>/<run>/<producer>/<output>
    LUX_OUT_<NAME> = <root>/<run>/<task>/<name>

An input whose producer was not run this time (its outputs are reused from an
earlier run) points into that run's folder instead.
"""
import os
import time
import uuid
import shlex
from pathlib import Path, PurePosixPath
from typing import Dict, List, Optional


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


def run_folder(root: str, run_id: str) -> PurePosixPath:
    """<root>/<run>, as a POSIX path (cluster paths are POSIX even on Windows)."""
    return PurePosixPath(str(root).replace("\\", "/")) / run_id


def task_env(root: str, run_id: str, task: str,
             inputs: Optional[Dict[str, str]],
             outputs: Optional[Dict[str, dict]],
             sources: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """
    The Lux variables of one task. `sources` maps a producer that is not run this
    time to the run folder (<root>/<run>) whose outputs are reused.
    """
    run_dir = run_folder(root, run_id)
    env = {"LUX_ROOT": str(root), "LUX_RUN": run_id, "LUX_TASK": task}
    for name, ref in (inputs or {}).items():
        producer, output = parse_ref(ref)
        folder = PurePosixPath((sources or {}).get(producer) or run_dir)
        env[f"LUX_IN_{name.upper()}"] = str(folder / producer / output)
    for name in (outputs or {}):
        env[f"LUX_OUT_{name.upper()}"] = str(run_dir / task / name)
    return env


# appends one JSON line per event; never fails the job
EVENT_FUNCTION = r"""catena_event() {
    [ -n "${LUX_ROOT:-}" ] && [ -n "${LUX_RUN:-}" ] || return 0
    local dir="$LUX_ROOT/$LUX_RUN/_catena/events"
    mkdir -p "$dir" 2>/dev/null || return 0
    printf '{"ts":%s,"kind":"%s"%s}\n' "$(date +%s.%N | cut -c1-17)" "$1" "${2:+,$2}" \
        >> "$dir/${LUX_TASK:-job}.jsonl" 2>/dev/null || true
}"""

# catena_event payloads (bash double-quoted JSON fragments)
EV_STARTED = ('"\\"host\\":\\"$(hostname)\\",\\"slurm_job_id\\":\\"${SLURM_JOB_ID:-}\\",'
              '\\"cpus\\":${SLURM_CPUS_ON_NODE:-null},\\"mem_mb\\":${SLURM_MEM_PER_NODE:-null}"')
EV_EXIT = ('"\\"exit_code\\":$rc,\\"seconds\\":$(awk -v a="$catena_t0" -v b="$(date +%s.%N)" '
           '\'BEGIN{printf "%.3f", b-a}\')"')
EV_RC = '"\\"exit_code\\":$rc"'
ATTEMPT_FIELDS = '"\\"attempt\\":$catena_attempt,\\"exit_code\\":$rc"'
EV_MISSING = '"\\"output\\":\\"$1\\""'
EV_SEALED = ('"\\"output\\":\\"$1\\",\\"rows\\":$(sed -n \'s/.*"rows": *\\([0-9]*\\).*/\\1/p\' '
             '"$2/_lux.json" | head -1 | grep . || echo null),\\"bytes\\":$(du -sb "$2" '
             '2>/dev/null | cut -f1 | grep . || echo null)"')


# Resource sampler: every $CATENA_SAMPLE_SECONDS (default 2) one JSON line in
# $LUX_ROOT/$LUX_RUN/_catena/metrics/$LUX_TASK.jsonl with the task's process
# tree: cpu (% of one core, from cumulative CPU time), rss_mb, procs; and GPU
# utilisation/memory when nvidia-smi is there. Never fails the job.
SAMPLER_FUNCTION = r"""catena_sample() {
    [ -n "${LUX_ROOT:-}" ] && [ -n "${LUX_RUN:-}" ] || return 0
    local root="$1" every="${CATENA_SAMPLE_SECONDS:-2}"
    local dir="$LUX_ROOT/$LUX_RUN/_catena/metrics"
    mkdir -p "$dir" 2>/dev/null || return 0
    local out="$dir/${LUX_TASK:-job}.jsonl" prev_cpu="" prev_t="" gpu now tree nap=""
    # stop at once when the driver kills us; the sleep holds none of the job's output
    trap '[ -n "$nap" ] && kill "$nap" 2>/dev/null; exit 0' TERM
    while kill -0 "$root" 2>/dev/null; do
        now="$(date +%s.%N | cut -c1-17)"
        tree="$(ps -eo pid=,ppid=,rss=,times= 2>/dev/null | awk -v root="$root" '
            { pid[NR]=$1; ppid[NR]=$2; rss[NR]=$3; t[NR]=$4; n=NR }
            END { keep[root]=1; changed=1
                  while (changed) { changed=0
                      for (i=1;i<=n;i++) if (!(pid[i] in keep) && (ppid[i] in keep)) { keep[pid[i]]=1; changed=1 } }
                  for (i=1;i<=n;i++) if (pid[i] in keep) { r+=rss[i]; c+=t[i]; p++ }
                  printf "%d %d %d", r/1024, c, p }')"
        set -- $tree
        local rss_mb="${1:-0}" cpu_s="${2:-0}" procs="${3:-0}" cpu="null"
        if [ -n "$prev_t" ]; then
            cpu="$(awk -v a="$prev_cpu" -v b="$cpu_s" -v s="$prev_t" -v e="$now" \
                'BEGIN { d=e-s; if (d<=0) d=1; v=(b-a)/d*100; if (v<0) v=0; printf "%.1f", v }')"
        fi
        prev_cpu="$cpu_s"; prev_t="$now"
        gpu=""
        if command -v nvidia-smi >/dev/null 2>&1; then
            gpu="$(nvidia-smi --query-gpu=utilization.gpu,memory.used,memory.total \
                --format=csv,noheader,nounits 2>/dev/null | awk -F', *' '
                { u+=$1; m+=$2; t+=$3; n++ }
                END { if (n) printf ",\"gpu\":%.1f,\"gpu_mem_mb\":%d,\"gpu_mem_total_mb\":%d,\"gpus\":%d", u/n, m, t, n }')"
        fi
        printf '{"ts":%s,"cpu":%s,"rss_mb":%s,"procs":%s%s}\n' \
            "$now" "$cpu" "$rss_mb" "$procs" "$gpu" >> "$out" 2>/dev/null || return 0
        sleep "$every" </dev/null >/dev/null 2>&1 &
        nap=$!
        wait "$nap" 2>/dev/null
        nap=""
    done
}"""

SAMPLED_RUN = """"${catena_cmd[@]}" &
task_pid=$!
catena_sample "$task_pid" &
sampler_pid=$!
wait "$task_pid"
rc=$?
kill "$sampler_pid" 2>/dev/null
wait "$sampler_pid" 2>/dev/null"""


def _jfield(key: str, value: str) -> str:
    """A bash-quoted '"key":"value"' fragment for catena_event."""
    safe = value.replace('\\', '').replace('"', '').replace("'", '')
    return shlex.quote(f'"{key}":"{safe}"')


MODULE_INIT = (
    "/etc/profile.d/lmod.sh /etc/profile.d/modules.sh "
    "/usr/share/lmod/lmod/init/bash /usr/share/Modules/init/bash "
    "/etc/profile.d/z00_lmod.sh"
)


def wrap_script(script: str, task: str, outputs: Optional[Dict[str, dict]],
                modules: Optional[List[str]] = None, login: bool = False,
                exports: Optional[Dict[str, str]] = None, events: bool = False,
                retries: int = 0, retry_delay: Optional[int] = None,
                timeout: Optional[int] = None) -> str:
    """
    Wrap a rendered job script (any language, with its own shebang) in a bash
    driver that runs on the compute node:

      * `login`: run as a login shell (`bash -l`) so the job gets the user's
        normal cluster environment; used when catena submits from elsewhere
      * `modules`: `module load` them first (Lmod or Environment Modules);
        a failed load fails the job (exit 4)
      * `exports`: environment set after the login profile; a value starting
        or ending with ':' is appended or prepended to the cluster's value
      * `outputs`: after the script, seal every declared Lux output it left
        unsealed; a declared output that is missing fails the job (exit 3),
        so afterok children never start on incomplete data
      * `events`: append what happens (started, modules_loaded, script_exited,
        attempt_failed, output_sealed, finished) as JSON lines to
        $LUX_ROOT/$LUX_RUN/_catena/events/$LUX_TASK.jsonl for the job monitor
      * `timeout`: stop one attempt after this many seconds (exit 124)
      * `retries`: run the script again, up to this many more times, when it
        fails; the declared outputs of the failed attempt are removed first, and
        the driver waits `retry_delay` seconds (default 30) between attempts

    With none of these the script is returned unchanged. Sealing uses the
    `lux` binary if it is on PATH, else `python3 -m lux`.
    """
    if not (outputs or modules or login or exports or events or retries or timeout):
        return script

    marker = f"CATENA_SCRIPT_{uuid.uuid4().hex}"
    parts = [f"#!/bin/bash{' -l' if login else ''}",
             f"# --- catena driver for task '{task}' ---"]
    ev = (lambda kind, fields='': f'catena_event {kind} {fields}'.rstrip()) if events \
        else (lambda kind, fields='': ':')
    ev_exit, ev_finished = ev('script_exited', EV_EXIT), ev('finished', EV_RC)
    # with events on, the script runs in the background while a sampler records
    # its CPU, memory and GPU use for the monitor
    run_task = SAMPLED_RUN if events else '"$task_script"\nrc=$?'
    ev_missing, ev_sealed = ev('output_missing', EV_MISSING), ev('output_sealed', EV_SEALED)
    if events:
        parts.append(EVENT_FUNCTION)
        parts.append(SAMPLER_FUNCTION)
        parts.append(ev('started', EV_STARTED))

    for key, value in (exports or {}).items():
        value = str(value)
        if value.startswith(":"):
            parts.append(f'export {key}="${{{key}:+${key}:}}"{shlex.quote(value[1:])}')
        elif value.endswith(":"):
            parts.append(f'export {key}={shlex.quote(value[:-1])}"${{{key}:+:${key}}}"')
        else:
            parts.append(f"export {key}={shlex.quote(value)}")

    if modules:
        names = " ".join(shlex.quote(m) for m in modules)
        parts.append(f"""if ! type module >/dev/null 2>&1; then
    for f in {MODULE_INIT}; do [ -f "$f" ] && . "$f" && break; done
fi
module load {names} || {{ echo "catena: module load failed: {' '.join(modules)}" >&2; {ev('modules_failed', _jfield('modules', ' '.join(modules)))}; exit 4; }}
{ev('modules_loaded', _jfield('modules', ' '.join(modules)))}""")

    command = (f'catena_cmd=(timeout --kill-after=30 {int(timeout)} "$task_script")'
               if timeout else 'catena_cmd=("$task_script")')
    run_task = run_task.replace('"$task_script"\nrc=$?', '"${catena_cmd[@]}"\nrc=$?')
    attempt = f"""catena_t0="$(date +%s.%N)"
{run_task}
{ev_exit}"""
    if retries:
        clear = "\n    ".join(f'rm -rf "$LUX_OUT_{name.upper()}"' for name in (outputs or {})) or ':'
        attempt = f"""catena_attempt=1
while :; do
catena_t0="$(date +%s.%N)"
{run_task}
{ev_exit}
[ $rc -eq 0 ] && break
[ $catena_attempt -gt {int(retries)} ] && break
echo "catena: attempt $catena_attempt of {int(retries) + 1} failed (exit $rc)$([ $rc -eq 124 ] && echo ', timed out'); retrying in {30 if retry_delay is None else int(retry_delay)}s" >&2
{ev('attempt_failed', ATTEMPT_FIELDS)}
{clear}
sleep {30 if retry_delay is None else int(retry_delay)}
catena_attempt=$((catena_attempt + 1))
done"""
    elif timeout:
        attempt += f"""
[ $rc -eq 124 ] && echo "catena: '{task}' timed out after {int(timeout)}s" >&2"""

    parts.append(f"""task_script="$(mktemp "${{TMPDIR:-/tmp}}/catena-{task}-XXXXXX")"
trap 'rm -f "$task_script"' EXIT
cat > "$task_script" <<'{marker}'
{script.rstrip()}
{marker}
chmod +x "$task_script"
{command}

{attempt}""")

    if not outputs:
        parts.append(ev('finished', '"\\"exit_code\\":$rc"'))
        parts.append("exit $rc")
        return "\n".join(parts) + "\n"

    checks = "\n".join(
        f'lux_finish "{name}" "$LUX_OUT_{name.upper()}" || rc=3'
        for name in outputs
    )
    parts.append(f"""[ $rc -ne 0 ] && {{ {ev_finished}; exit $rc; }}

lux_seal() {{
    if command -v lux >/dev/null 2>&1; then lux seal "$1"; else python3 -m lux seal "$1"; fi
}}

lux_finish() {{
    if [ ! -f "$2/_lux.json" ]; then
        if [ ! -d "$2" ]; then
            echo "catena: output '$1' was declared but never written ($2)" >&2
            {ev_missing}
            return 1
        fi
        lux_seal "$2" >/dev/null || {{ echo "catena: failed to seal output '$1'" >&2; return 1; }}
    fi
    {ev_sealed}
}}

{checks}
{ev_finished}
exit $rc""")
    return "\n".join(parts) + "\n"
