# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""catena-bench: the harness for the catena test plan (papers/testplan).

Start with `cli.py` (the commands), then `runner.py` (how a step runs). `spec.py` reads
the experiment files in bench/experiments, `gen.py` writes the seeded pipelines,
`slurm.py` asks Slurm what happened, `check.py` judges the pass rules with `stats.py`.
"""
__version__ = '0.1.0'
