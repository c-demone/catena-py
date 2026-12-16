# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: AGPL-3.0-only
"""
Job collections, job manifests and the task DAG.

    Manifest  - parses a YAML job manifest into job definitions, builds jobs,
                submits them in dependency order and records the run
    Jobs      - container of job instances; submit / wait
    TaskDAG   - networkx DiGraph of job names built from `dependencies:`
                and Lux `inputs:`; validates references and cycles
"""
from typing import Optional, List, Any, Dict
from collections import defaultdict
from pathlib import Path
import json
import os
import sys
import time
import textwrap

import networkx as nx
from rich.columns import Columns
from rich.panel import Panel
from rich.console import Console

from .slurm import SlurmJob
import catena.lib.env as env
from ..lib import lux
from ..lib.yaml_loader import Loader, safe_loader
from ..models import JobManifest, CatenaConfig


RUNS_DIR = Path.home() / ".catena" / "runs"


class TaskDAG(nx.DiGraph):
    """
    Nodes are job names; node attribute 'job' holds the job object (a SlurmJob
    or a JobDefinition - anything with name, dependencies, inputs, outputs).
    Edge attribute 'dep_type' holds the Slurm dependency type. Edges come from:

      * explicit `dependencies:` in the manifest (any Slurm dependency type)
      * Lux `inputs:` - consuming '<job>.<output>' implies afterok on <job>

    Raises ValueError on unknown jobs, undeclared outputs, self-dependencies,
    duplicate names and cycles, so bad manifests fail before submission.
    """

    def __init__(self, jobs: List[Any]):
        super().__init__()
        self.jobs = list(jobs)
        by_name = {j.name: j for j in self.jobs}
        if len(by_name) != len(self.jobs):
            raise ValueError("job names in a manifest must be unique")

        for job in self.jobs:
            self.add_node(job.name, job=job, singleton=False)

        for job in self.jobs:
            for dep_type, names in (job.dependencies or {}).items():
                if dep_type == 'singleton':
                    self.nodes[job.name]['singleton'] = True
                    continue
                for parent in ([names] if isinstance(names, str) else names):
                    self._link(by_name, parent, job, dep_type)

            for ref in (job.inputs or {}).values():
                producer, output = lux.parse_ref(ref)
                parent = self._link(by_name, producer, job, 'afterok')
                if output not in (parent.outputs or {}):
                    raise ValueError(f"'{job.name}' reads '{ref}' but '{producer}' "
                                     f"declares no output named '{output}'")

        if not nx.is_directed_acyclic_graph(self):
            cycle = " -> ".join(u for u, _ in nx.find_cycle(self))
            raise ValueError(f"dependency cycle: {cycle}")

    def _link(self, by_name, parent_name: str, job, dep_type: str):
        parent = by_name.get(parent_name)
        if parent is None:
            raise ValueError(f"'{job.name}' depends on unknown job '{parent_name}'")
        if parent is job:
            raise ValueError(f"'{job.name}' cannot depend on itself")
        if self.has_edge(parent.name, job.name) and \
                self.edges[parent.name, job.name]['dep_type'] != dep_type:
            raise ValueError(f"'{job.name}' depends on '{parent.name}' with conflicting "
                             f"types: {self.edges[parent.name, job.name]['dep_type']} "
                             f"and {dep_type}")
        self.add_edge(parent.name, job.name, dep_type=dep_type)
        return parent

    def order(self) -> List[str]:
        """Job names in a valid submission order (stable for equal ranks)."""
        position = {job.name: i for i, job in enumerate(self.jobs)}
        return list(nx.lexicographical_topological_sort(self, key=position.__getitem__))

    def parents(self, name: str) -> Dict[str, List[str]]:
        """{dep_type: [parent names]} for one job."""
        out: Dict[str, List[str]] = defaultdict(list)
        for parent in self.predecessors(name):
            out[self.edges[parent, name]['dep_type']].append(parent)
        return dict(out)

    def get_job(self, job_name: str):
        """Return job object by job name"""
        node = self.nodes.get(job_name)
        return node["job"] if node else None


class Jobs:
    """
    Container for job instances (e.g. SlurmJob). Submission walks the DAG
    in topological order so every parent has a real Slurm job id before
    its children build their --dependency string.
    """

    def __init__(self, jobs: Optional[List[Any]] = None, on_change=None):
        # never use a mutable default: every Jobs() would share one list
        self.jobs = list(jobs) if jobs is not None else []
        self.submitted = False
        self.dag: Optional[TaskDAG] = None
        # called as on_change(job, new_state) when poll() sees a new state
        self.on_change = on_change

    def append(self, item: Any):
        self.jobs.append(item)

    def pop(self, index: int):
        return self.jobs.pop(index)

    def __getitem__(self, index: int):
        return self.jobs[index]

    def __iter__(self):
        return iter(self.jobs)

    def __len__(self):
        return len(self.jobs)

    def __str__(self):
        Console().print(self.brief())
        return ''

    def brief(self):
        return Columns([Panel(self.get_job_content(job), expand=True) for job in self.jobs])

    @property
    def job_map(self) -> Dict[Any, Any]:
        """{jobid: JobInstance} for submitted jobs"""
        return {job.jobid: job for job in self.jobs if job.jobid is not None}

    def get_job_content(self, job):
        jobid = ("[bold red]UNSUBMITTED[/bold red]" if job.jobid is None
                 else f"[green]{job.jobid}[/green]")
        parents = ", ".join(p.name for deps in job.depmap.values() for p in deps) or "none"
        return textwrap.dedent(f"""
        🤖 User: {job.user}
        🎆 Job ID: {jobid}
        📇 Job Name: {job.name}
        🔗 Depends on: {parents}
        📜 Job Script Language: {job.code.lang}
        🖥️  JWT Token Expired: {job.jwt_token_expired}
        📜 Job Script Path: {job.job_script}
        """)

    def build_dag(self) -> TaskDAG:
        """Build the DAG and give every job its parent map for --dependency."""
        self.dag = TaskDAG(self.jobs)
        for job in self.jobs:
            job.depmap = defaultdict(list)
            if self.dag.nodes[job.name]['singleton']:
                job.depmap['singleton']
            for dep_type, names in self.dag.parents(job.name).items():
                job.depmap[dep_type] = [self.dag.get_job(n) for n in names]
        return self.dag

    def submit(self, delay: Optional[int] = 0):
        dag = self.build_dag()
        for name in dag.order():
            dag.get_job(name).submit(delay=delay)
        self.submitted = True
        return self

    def poll(self, results: Dict[str, str]) -> Dict[str, str]:
        """
        One polling pass. Updates and returns `results` ({name: state}) for
        jobs not yet finished. A job whose afterok parent failed can never
        start (Slurm leaves it PENDING forever), so it is cancelled and
        reported as SKIPPED.
        """
        for job in self.jobs:
            if job.jobid is None or results.get(job.name) in SlurmJob.FINAL_STATES:
                continue
            parents = job.depmap.get('afterok', [])
            if any(results.get(p.name) in SlurmJob.FINAL_STATES - {'COMPLETED'}
                   for p in parents):
                job.cancel()
                new = 'SKIPPED'
            else:
                new = job.state()
            if new != results.get(job.name) and self.on_change is not None:
                self.on_change(job, new)
            results[job.name] = new
        return results

    def done(self, results: Dict[str, str]) -> bool:
        return all(results.get(j.name) in SlurmJob.FINAL_STATES
                   for j in self.jobs if j.jobid is not None)

    def wait(self, poll_time: int = 10) -> Dict[str, str]:
        """Block until every submitted job is finished; return {name: state}."""
        results: Dict[str, str] = {}
        while True:
            self.poll(results)
            if self.done(results):
                return results
            time.sleep(poll_time)


class Manifest:
    """
    A YAML job manifest.

        Manifest("pipeline.yml").open()                 # build jobs and submit
        Manifest("pipeline.yml", _submit=False).open()  # build jobs only
        Manifest("pipeline.yml").plan()                 # validate, no cluster needed
    """

    def __init__(self, manifest: str, _submit: Optional[bool] = True,
                 run_id: Optional[str] = None, lux_root: Optional[str] = None,
                 cluster: Optional[str] = None):
        self.jobs = Jobs()
        self.manifest = manifest
        self.submitted = False
        self._submit = _submit
        self.run_id = run_id or lux.new_run_id()
        self.lux_root: Optional[str] = lux_root
        self.definitions: List[Any] = []
        self.cluster_profile: Optional[str] = None
        self.catena_config: Optional[str] = None
        self.profile_ref: Optional[str] = None
        self.cluster_override: Optional[str] = cluster   # 'name' or 'name@conf.yml'
        self.remote = False
        self.work_dir: Optional[str] = None
        self.log_dir: Optional[str] = None
        self._context_set = False

        # add custom yaml constructor for manifest
        Loader.add_constructor('!include', Loader.include)

    # ---------- context ----------

    def _set_context(self):
        """
        Resolve the manifest path and make relative paths in it resolve
        against the manifest's own directory.
        """
        ppath = Path(self.manifest)
        env.MAIN_MANIFEST = ppath.name
        if not ppath.is_absolute():
            # when invoked from a python script, a manifest next to that
            # script wins; otherwise paths are relative to the cwd
            script = Path(sys.argv[0]).resolve() if sys.argv and sys.argv[0] else None
            if (script is not None and script.suffix == '.py' and script.is_file()
                    and 'site-packages' not in script.parts
                    and (script.parent / ppath).is_file()):
                ppath = script.parent / ppath
            ppath = ppath.resolve()
        env.CONTEXT_ROOT = ppath.parent
        self.manifest = ppath
        self._context_set = True

    def __enter__(self):
        self._set_context()
        self.load()
        self.build_jobs()
        return self

    def __exit__(self, exc_type, exc_value, exc_traceback):
        env.CONTEXT_ROOT = None
        env.MAIN_MANIFEST = None

    def open(self):
        """Open manifest context, build jobs, and submit unless _submit=False"""
        self.__enter__()
        if self._submit:
            self.submit()
        return self

    def close(self):
        """Close manifest context"""
        self.__exit__(*sys.exc_info())

    # ---------- parsing ----------

    def load(self) -> TaskDAG:
        """Parse and validate the manifest. Needs no cluster access."""
        if not self._context_set:
            self._set_context()

        with open(self.manifest, 'r') as f:
            data = safe_loader(f, Loader=Loader)

        # when using !include end up with list of lists for jobs
        if data.get('jobs') and isinstance(data['jobs'][0], list):
            data['jobs'] = [x for y in data['jobs'] for x in y]

        # same for job_options
        job_opts = data.get('job_options')
        if job_opts and isinstance(job_opts[0], list):
            data['job_options'] = [x for y in job_opts for x in y]

        parsed = JobManifest(**data)
        self.cluster_profile = parsed.cluster_profile
        self.catena_config = data.get('catena_config')
        if self.cluster_override:
            name, _, path = self.cluster_override.partition('@')
            self.cluster_profile = name
            self.catena_config = path or self.catena_config
        self.lux_root = self._resolve_lux_root(self.lux_root or parsed.lux_root,
                                               self._profile(required=False))
        self.definitions = parsed.expand_jobs()
        return TaskDAG(self.definitions)

    def plan(self) -> TaskDAG:
        """Validate the manifest and return its DAG without touching the cluster."""
        try:
            return self.load()
        finally:
            self.__exit__(None, None, None)

    def _profile(self, required: bool = True):
        """The run's cluster profile (None if it can't be read and isn't required)."""
        try:
            return CatenaConfig.read(self.catena_config).get_profile(self.cluster_profile)
        except Exception:
            if required:
                raise
            return None

    def _resolve_lux_root(self, given: Optional[str], profile) -> str:
        """
        Where Lux data lives. On the cluster's filesystem (the usual case) a
        local path. With a remote profile (`work_dir` set) a path on the
        cluster: the manifest's lux_root or <work_dir>/lux.
        """
        from ..identity import profile_path
        work_dir = profile_path(profile, 'work_dir')
        self.remote = bool(work_dir)
        self.work_dir = work_dir
        self.log_dir = (profile_path(profile, 'log_dir') or work_dir) if work_dir else None
        if not self.remote:
            return str(Path(given or lux.default_root()).expanduser())
        root = given or f"{work_dir.rstrip('/')}/lux"
        for label, path in (('work_dir', work_dir), ('lux_root', root)):
            if not str(path).startswith('/'):
                raise ValueError(f"{label} must be an absolute path on the cluster "
                                 f"for a remote profile, not '{path}'")
        return root

    def lux_env(self, jobdef) -> Dict[str, str]:
        return lux.task_env(self.lux_root, self.run_id, jobdef.name,
                            jobdef.inputs, jobdef.outputs)

    def build_jobs(self):
        """Create a SlurmJob per definition (needs the catena config and scontrol)."""
        cp = self._profile()
        profile = (self.cluster_profile if self.catena_config is None
                   else f"{self.cluster_profile}@{self.catena_config}")
        self.profile_ref = profile

        for jobdef in self.definitions:
            # TODO: use cluster_profile backend to pick job type beyond slurm
            if cp.backend != 'slurm':
                raise NotImplementedError(f"backend '{cp.backend}' is not supported yet")

            # Lux env vars ride along with the user's env_extra
            env_extra = dict(jobdef.env_extra or {})
            env_extra.update(self.lux_env(jobdef))

            # only what the manifest set: model defaults would send invalid values
            opts = jobdef.job.model_dump(exclude_unset=True, exclude_none=True) if jobdef.job else {}
            opts.pop('name', None)

            if self.remote:
                # catena can't create folders on the cluster, and Slurm fails a
                # job whose log folder is missing: logs go straight into
                # log_dir (default work_dir), which must exist
                log_dir = self.log_dir.rstrip('/')
                opts.setdefault('current_directory', self.work_dir)
                opts.setdefault('standard_out', f"{log_dir}/{self.run_id}.{jobdef.name}.%j.out")
                opts.setdefault('standard_error', f"{log_dir}/{self.run_id}.{jobdef.name}.%j.err")
            else:
                # stdout/stderr go to the run folder unless the manifest says
                # otherwise, so logs sit next to the run's data
                log_dir = Path(self.lux_root) / self.run_id / '_catena' / 'logs'
                if 'standard_out' not in opts or 'standard_error' not in opts:
                    log_dir.mkdir(parents=True, exist_ok=True)
                opts.setdefault('standard_out', str(log_dir / f"{jobdef.name}-%j.out"))
                opts.setdefault('standard_error', str(log_dir / f"{jobdef.name}-%j.err"))

            job = SlurmJob(name=jobdef.name,
                           profile=profile,
                           env_modules=jobdef.env_modules,
                           job_script=jobdef.job_script,
                           job_script_args=jobdef.job_script_args,
                           command=jobdef.command,
                           env_extra=env_extra,
                           dependencies=jobdef.dependencies,
                           inputs=jobdef.inputs,
                           outputs=jobdef.outputs,
                           remote=self.remote,
                           **opts)
            self.jobs.append(job)

        # build now so bad references / cycles fail before anything is submitted
        self.jobs.build_dag()

    # backwards compatible name
    def parse_manifest(self):
        self.load()
        self.build_jobs()

    # ---------- running ----------

    def submit(self):
        """Submit job manifest to cluster in dependency order and record the run"""
        try:
            self.jobs.submit()
        finally:
            # record whatever was submitted, even if a later job failed to submit
            self.save_run()
        self.submitted = True
        return self.jobs

    def run_record(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "manifest": str(self.manifest),
            "cluster_profile": self.cluster_profile,
            "profile": self.profile_ref or self.cluster_profile,
            "lux_root": self.lux_root,
            "remote": self.remote,
            "work_dir": self.work_dir,
            "log_dir": getattr(self, 'log_dir', None),
            "submitted": time.time(),
            "jobs": [
                {
                    "name": job.name,
                    "jobid": job.jobid,
                    "depends_on": {t: [p.name for p in ps] for t, ps in job.depmap.items() if ps},
                    "inputs": job.inputs or {},
                    "outputs": list((job.outputs or {}).keys()),
                    "stdout": getattr(job.request.job, 'standard_out', None),
                    "stderr": getattr(job.request.job, 'standard_error', None),
                }
                for job in self.jobs
            ],
        }

    def save_run(self, store=None):
        """Record the submitted run in the run store (used by status, show, events, logs)."""
        from ..store import open_store
        store = store or open_store()
        store.add_run(self.run_record())
        self.store = store
        # library users who call jobs.wait() still get every state change recorded
        self.jobs.on_change = lambda job, state: store.record_state(self.run_id, job.name, state)
        return store

    @property
    def run(self):
        """The submitted run as a catena.runs.Run (events, details, logs, timeline)."""
        from ..runs import Run
        return Run.load(self.run_id, store=getattr(self, 'store', None))
