# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0
"""A stand-in workload for the monitor demo: busy CPU and some memory for a while."""
import os
import sys
import time

seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 20
megabytes = int(sys.argv[2]) if len(sys.argv) > 2 else 64
hold = bytearray(megabytes * 1024 * 1024)
for i in range(0, len(hold), 4096):
    hold[i] = 1
end = time.time() + seconds
n = 0
while time.time() < end:
    n += sum(i * i for i in range(20000))
print(f"{os.environ.get('LUX_TASK', 'job')}: done after {seconds:.0f}s with {megabytes} MB")
