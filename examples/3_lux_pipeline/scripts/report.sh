#!/bin/bash
# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0
# No SDK: any files written to $LUX_OUT_SUMMARY become a sealed blob.
mkdir -p "$LUX_OUT_SUMMARY"
{
  echo "run:   $LUX_RUN"
  echo "rates: $LUX_IN_RATES"
  echo "fit:   $LUX_IN_FIT"
  ls -l "$LUX_IN_FIT"
} > "$LUX_OUT_SUMMARY/report.txt"
