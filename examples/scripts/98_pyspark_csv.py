#!/usr/bin/env python
# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0


import pyspark
import os

spark = pyspark.sql.SparkSession.builder.appName('pyspark_test').getOrCreate()

data = spark.read.csv(os.environ['data_dir'])

data.show()
