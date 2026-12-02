#!/usr/bin/env python3
"""Produce a table with the Lux SDK (pip install 'catena[lux]')."""
import pyarrow as pa
import lux

rows = 1_000
rates = pa.table({
    "day": pa.array(range(rows)),
    "rate": pa.array([2.0 + (i % 50) / 100 for i in range(rows)]),
})
lux.put_table("rates", rates)
print(f"wrote {rows} rows to {lux.out_path('rates')}")
