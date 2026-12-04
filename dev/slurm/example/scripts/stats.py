#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0
"""Read the table lazily with polars and write a one-row summary as Arrow."""
import polars as pl
import lux

rates = lux.get_table("rates", to="polars")
summary = rates.select(
    pl.len().alias("rows"),
    pl.col("rate").mean().alias("mean_rate"),
    pl.col("rate").max().alias("max_rate"),
).collect()
lux.put_table("summary", summary, format="arrow")
print(summary)
