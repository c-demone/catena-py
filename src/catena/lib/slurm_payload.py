# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Request bodies for slurmrestd's job/submit.

catena's manifest uses sbatch-style values ("2G", "01:30:00", "NONE"). Since
API v0.0.39 slurmrestd expects typed values instead:

* numbers that may be unset or infinite as {"set": true, "number": N}
* flag fields as lists of upper-case flags
* the environment as a list of "KEY=VALUE" strings
* the script inside the job description

`to_v39(job, script)` converts one job description; older API versions are
sent as they are.
"""
import re
from typing import Any, Dict, List, Optional, Union

# fields slurmrestd >= 0.0.39 reads as {"set", "infinite", "number"}
NO_VAL_FIELDS = {
    'memory_per_node', 'memory_per_cpu', 'memory_per_gpu', 'time_limit', 'time_minimum',
    'cpus_per_tres', 'priority', 'nice', 'cpu_frequency_minimum', 'cpu_frequency_maximum',
    'distribution_plane_size', 'kill_warning_delay', 'required_switches', 'segment_size',
}
MEMORY_FIELDS = {'memory_per_node', 'memory_per_cpu', 'memory_per_gpu'}
TIME_FIELDS = {'time_limit', 'time_minimum'}
# fields slurmrestd >= 0.0.39 reads as a list of flags
FLAG_FIELDS = {'mail_type', 'exclusive', 'open_mode', 'flags', 'mcs_label_flags', 'profile', 'shared'}

# catena / older API spellings -> v0.0.39+ field names
RENAMED = {
    'current_directory': 'current_working_directory',
    'standard_out': 'standard_output',
    'standard_in': 'standard_input',
}

_UNITS = {'K': 1 / 1024, 'M': 1, 'G': 1024, 'T': 1024 * 1024}


def memory_mb(value: Union[int, float, str]) -> int:
    """'256', 256, '2G', '2GB', '512M', '1.5G' -> megabytes (Slurm's default unit)."""
    if isinstance(value, (int, float)):
        return int(value)
    m = re.fullmatch(r'\s*([0-9]*\.?[0-9]+)\s*([KMGT])?B?\s*', str(value), re.IGNORECASE)
    if not m:
        raise ValueError(f"can't read memory value {value!r}; use e.g. 512, '512M' or '2G'")
    number, unit = float(m.group(1)), (m.group(2) or 'M').upper()
    return max(1, int(round(number * _UNITS[unit])))


def time_minutes(value: Union[int, str]) -> int:
    """
    Slurm time formats -> minutes: 30, '30', 'MM:SS', 'HH:MM:SS',
    'D-HH', 'D-HH:MM', 'D-HH:MM:SS'. Seconds round up to a whole minute.
    """
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if text.isdigit():
        return int(text)
    days = 0
    if '-' in text:
        d, text = text.split('-', 1)
        days = int(d)
        parts = [int(p) for p in text.split(':')]
        parts += [0] * (3 - len(parts))          # D-HH, D-HH:MM
        hours, minutes, seconds = parts
    else:
        parts = [int(p) for p in text.split(':')]
        if len(parts) == 2:                       # MM:SS
            hours, (minutes, seconds) = 0, parts
        elif len(parts) == 3:                     # HH:MM:SS
            hours, minutes, seconds = parts
        else:
            raise ValueError(f"can't read time value {value!r}")
    total = days * 1440 + hours * 60 + minutes + (1 if seconds else 0)
    return total


def no_val(number: int) -> Dict[str, Any]:
    return {'set': True, 'infinite': False, 'number': int(number)}


def flags(value: Union[str, List[str]]) -> List[str]:
    items = value if isinstance(value, list) else re.split(r'[,\s]+', str(value))
    return [str(v).strip().upper() for v in items if str(v).strip()]


def to_v39(job: Dict[str, Any], script: str,
           environment: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Convert a job description to the v0.0.39+ shape (returns a new dict)."""
    out: Dict[str, Any] = {}
    for key, value in job.items():
        if value is None:
            continue
        if key == 'environment':
            continue
        key = RENAMED.get(key, key)
        if key == 'mail_type' and flags(value) == ['NONE']:
            continue                            # "no mail" is simply no flag
        if key in MEMORY_FIELDS:
            out[key] = no_val(memory_mb(value))
        elif key in TIME_FIELDS:
            out[key] = no_val(time_minutes(value))
        elif key in NO_VAL_FIELDS:
            out[key] = no_val(int(value))
        elif key in FLAG_FIELDS:
            out[key] = flags(value)
        else:
            out[key] = value
    env = environment if environment is not None else job.get('environment') or {}
    out['environment'] = ([f"{k}={v}" for k, v in env.items()] if isinstance(env, dict)
                          else list(env))
    out['script'] = script
    return out


def submit_body(job: Dict[str, Any], script: str) -> Dict[str, Any]:
    """
    The whole job/submit body for v0.0.39+. v0.0.39/0.0.40 read the script
    at the top level; later versions read it inside `job`. Sending both works
    on all of them.
    """
    return {'script': script, 'job': to_v39(job, script)}
