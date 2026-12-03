#!/bin/bash
# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0
# No SDK: write plain files into $LUX_OUT_REPORT; catena's job driver seals them.
mkdir -p "$LUX_OUT_REPORT"
{
  echo "run:     $LUX_RUN"
  echo "host:    $(hostname)"
  echo "rates:   $LUX_IN_RATES"
  echo "summary: $LUX_IN_SUMMARY"
  ls -l "$LUX_IN_RATES" "$LUX_IN_SUMMARY"
} > "$LUX_OUT_REPORT/report.txt"
cat "$LUX_OUT_REPORT/report.txt"
