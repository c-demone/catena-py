#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0
"""One task of a job array: scale the rates by this task's parameter."""
import os

import polars as pl
import lux

scale = float(os.environ["CATENA_PARAM_SCALE"])
task = int(os.environ["CATENA_ARRAY_INDEX"])
rates = lux.get_table("rates", to="polars")
scaled = rates.select(
    pl.lit(task).alias("task"),
    pl.lit(scale).alias("scale"),
    (pl.col("rate").mean() * scale).alias("mean_scaled"),
).collect()
lux.put_table("scaled", scaled)
print(f"task {task} of {os.environ['CATENA_ARRAY_COUNT']}: scale {scale}")
