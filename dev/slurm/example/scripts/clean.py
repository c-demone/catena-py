#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0
"""Write a small table with the Lux SDK."""
import pyarrow as pa
import lux

rows = 1000
table = pa.table({"day": list(range(rows)), "rate": [2.0 + (i % 50) / 100 for i in range(rows)]})
lux.put_table("rates", table)
print(f"wrote {rows} rows")
