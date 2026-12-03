# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0
"""
Minimal CLI until the Rust `lux` binary exists.
    python -m lux seal $LUX_OUT_RESULTS
    python -m lux inspect $LUX_IN_RATES
"""
import json
import sys

from . import read_manifest, seal


def main(argv=None):
    argv = argv or sys.argv[1:]
    if len(argv) != 2 or argv[0] not in ("seal", "inspect"):
        print("usage: python -m lux {seal|inspect} <path>", file=sys.stderr)
        return 2
    cmd, path = argv
    meta = seal(path) if cmd == "seal" else read_manifest(path)
    print(json.dumps(meta, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
