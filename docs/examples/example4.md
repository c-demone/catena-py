# Example 4 - A Three-Language Pipeline with Lux
---

`examples/3_lux_pipeline` runs a small pipeline in three languages:

1. **clean** (Python) writes a table with the Lux SDK
2. **model** (R) reads that table with plain `arrow`, fits a model and writes Parquet into `$LUX_OUT_FIT` without any SDK
3. **report** (bash) reads both and writes a text file as a blob

*pipeline.yml*
```yaml
--8<-- "examples/3_lux_pipeline/pipeline.yml"
```

*scripts/clean.py*
```python
--8<-- "examples/3_lux_pipeline/scripts/clean.py"
```

*scripts/model.R*
```r
--8<-- "examples/3_lux_pipeline/scripts/model.R"
```

*scripts/report.sh*
```bash
--8<-- "examples/3_lux_pipeline/scripts/report.sh"
```

## Running it

Set `cluster_profile`, `lux_root` (shared storage) and the `env_modules` to match your cluster, then:

<div class="termy">

```console
$ catena plan examples/3_lux_pipeline/pipeline.yml
$ catena run examples/3_lux_pipeline/pipeline.yml --wait
```
</div>

`model` and `report` wait for their inputs automatically: their `inputs:` become `afterok` dependencies. The R and bash outputs are sealed by catena's job driver after each script exits, and the data for the run ends up under `<lux_root>/<run id>/`:

```
<lux_root>/<run id>/
├── clean/rates/      _lux.json  part-0.parquet
├── model/fit/        _lux.json  coefficients.parquet
└── report/summary/   _lux.json  report.txt
```
