# <a name="slurmrestjob"></a>`SlurmJob`
---

::: catena.jobs.slurm.SlurmJob

#### Attributes After Submitting a SlurmJob

`self.response (dict)`
: raw response from the Slurm REST API after <code>POST job/submit</code>

`self.jobid (int)`
: Slurm job id

#### Following a Job

`state()`
: one <code>GET job/{job_id}</code>; returns the state, e.g. `PENDING`, `RUNNING`, `COMPLETED`. Both the old (`"RUNNING"`) and v0.0.39+ (`["RUNNING"]`) response shapes are handled. The JWT is renewed automatically when it expires.

`monitor(poll_time=10, timeout=None)`
: polls `state()` until the job reaches one of `SlurmJob.FINAL_STATES` and returns that state

`cancel()`
: <code>DELETE job/{job_id}</code>

#### Request Body

`payload()`
: the JSON sent to `job/submit`. For `api_version` 0.0.39 and newer the script is placed inside `job` and the environment is sent as a list of `KEY=VALUE` strings.

#### Environment

Only an allowlist of variables from the submitting shell is forwarded (`SlurmJob.PASS_ENV`: `PATH`, `LD_LIBRARY_PATH`, module-system variables, `PYTHONPATH`, `R_LIBS_USER`, …), plus anything in `env_extra` and the Lux variables. Environment modules loaded for one job no longer leak into the next job built in the same process.
