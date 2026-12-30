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
from typing import Any, Callable, Dict, List, Optional
from collections import defaultdict
from pathlib import Path
import json
import os
import sys
import time
import textwrap

from loguru import logger
import networkx as nx
from rich.columns import Columns
from rich.panel import Panel
from rich.console import Console

from .slurm import SlurmJob
from .local import LocalJob
import catena.lib.env as env
from ..lib import lux
from ..lib.yaml_loader import Loader, safe_loader
from ..models import JobManifest, CatenaConfig
from ..insights import Tuner, job_code, pipeline_key, record_tuned, requested_from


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

    `external` names jobs that belong to the manifest but are not run this time
    (their outputs are reused from an earlier run): links to them are left out,
    since they are already complete. The full manifest is validated separately.
    """

    def __init__(self, jobs: List[Any], external=()):
        super().__init__()
        self.jobs = list(jobs)
        self.external = frozenset(external)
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
                    if parent not in self.external:
                        self._link(by_name, parent, job, dep_type)

            for ref in (job.inputs or {}).values():
                producer, output = lux.parse_ref(ref)
                if producer in self.external:
                    continue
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

    def build_dag(self, external=()) -> TaskDAG:
        """Build the DAG and give every job its parent map for --dependency.
        Links to `external` jobs (not run this time) are left out."""
        self.dag = TaskDAG(self.jobs, external)
        for job in self.jobs:
            job.depmap = defaultdict(list)
            if self.dag.nodes[job.name]['singleton']:
                job.depmap['singleton']
            for dep_type, names in self.dag.parents(job.name).items():
                job.depmap[dep_type] = [self.dag.get_job(n) for n in names]
        return self.dag

    def submit(self, delay: Optional[int] = 0, on_submit: Optional[Callable] = None):
        """Submit every job, parents first. `on_submit(job)` is called as each job is
        accepted, so its id can be recorded before the next one goes."""
        dag = self.build_dag(self.dag.external if self.dag is not None else ())
        for name in dag.order():
            job = dag.get_job(name)
            job.submit(delay=delay)
            if on_submit is not None:
                on_submit(job)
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

    Retry a run from where it failed: every job that didn't complete, and every job
    after it, runs again in a new run; completed jobs are reused:

        Manifest.retry_of(Run.load("20261217-0102-ab12cd")).open()

    Run part of the manifest, reusing the outputs of an earlier run for the jobs
    that aren't run:

        Manifest("pipeline.yml", only=["stats"], from_run="latest").open()
        Manifest("pipeline.yml", only=["clean"], downstream=True).open()

    `only` names the jobs to run; `downstream` adds every job that depends on them.
    A job they need that isn't run must have completed in `from_run` (a run id, a
    unique prefix, or 'latest' for this manifest's newest run): its outputs are read
    from that run's folder, nothing is copied, and the job shows as REUSED.
    """

    def __init__(self, manifest: str, _submit: Optional[bool] = True,
                 run_id: Optional[str] = None, lux_root: Optional[str] = None,
                 cluster: Optional[str] = None, only: Optional[List[str]] = None,
                 downstream: bool = False, from_run: Optional[str] = None,
                 retry: Optional[str] = None, partition: Optional[str] = None,
                 sample: Optional[float] = None):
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
        # partial runs: which jobs run, and outputs reused from earlier runs
        self.only = list(only) if only else None
        self.downstream = downstream
        self.from_run = from_run
        self.parent_run: Optional[str] = None
        self.retry = retry                            # run id: re-run what didn't complete
        self.selected: Optional[set] = None          # None: every job
        self.reuse: Dict[str, Dict[str, Any]] = {}   # job -> {run, lux_root}
        self.notify: List[Dict[str, Any]] = []        # webhooks for the run's end
        # a run here reading a remote run's outputs: copy a sample of each, up to this
        # many MB (catena.lib.sample); None reads them where they are
        self.sample_mb: Optional[float] = sample
        self.sampled: Dict[str, Dict[str, Any]] = {}  # 'job.output' -> the sample's manifest
        # where relative paths in the manifest resolve; default its own folder (a manifest
        # sent as text sits in a temporary folder, its paths still mean the project's)
        self.base_dir: Optional[Path] = None
        # a partition for every job that doesn't name its own
        self.partition: Optional[str] = partition
        # the signed-in user's limits on a multi-user server (catena.limits); checked
        # when the jobs are built, None for none
        self.limits = None
        # the run's code (catena.lib.snapshot): set by build_jobs, kept in the run record
        self.snapshot_spec: Optional[Dict[str, Any]] = None
        self.code: Optional[Dict[str, Any]] = None
        # insights (catena.insights): the pipeline's name and `optimize:` settings, and
        # per job what it asks for (after tuning) and a hash of what it runs
        self.pipeline_name: Optional[str] = None
        self.optimize_spec = None
        self.requested: Dict[str, Dict[str, Any]] = {}
        self.job_codes: Dict[str, str] = {}
        self.tuning_notes: Dict[str, List[str]] = {}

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
        env.CONTEXT_ROOT = Path(self.base_dir) if self.base_dir else ppath.parent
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
        self.notify = [n.model_dump() for n in parsed.notifications()]
        self.snapshot_spec = parsed.snapshot.model_dump() if parsed.snapshot else None
        self.pipeline_name = parsed.name
        self.optimize_spec = parsed.optimize
        self.cluster_profile = parsed.cluster_profile
        self.catena_config = data.get('catena_config')
        if self.cluster_override:
            name, _, path = self.cluster_override.partition('@')
            self.cluster_profile = name
            self.catena_config = path or self.catena_config
        self.lux_root = self._resolve_lux_root(self.lux_root or parsed.lux_root,
                                               self._profile(required=False))
        self.definitions = parsed.expand_jobs()
        dag = TaskDAG(self.definitions)
        self._select(dag)
        return dag

    @classmethod
    def retry_of(cls, run, manifest: Optional[str] = None, run_id: Optional[str] = None,
                 _submit: bool = False) -> 'Manifest':
        """
        A manifest set up to retry `run` (a catena.runs.Run): same manifest file
        (as it is now, so fixes apply), cluster profile and Lux root.
        """
        run = cls._settle(run)
        record = run.record
        path = manifest or record.get('manifest')
        if not path or not Path(path).is_file():
            raise FileNotFoundError(f"the manifest of run {run.run_id} is no longer at {path}; "
                                    f"give its new path")
        return cls(str(path), _submit=_submit, run_id=run_id, lux_root=record.get('lux_root'),
                   cluster=record.get('profile'), retry=run.run_id)

    @staticmethod
    def _settle(run):
        """Before a retry, bring the run's job states up to date from the cluster.

        The run store only knows what a catena that was watching saw. One that stopped
        early (killed, its terminal closed, `catena run` without --wait) leaves jobs
        that Slurm finished long ago still pending in the store, and a retry from those
        states would run them again (test plan E1). A job that is still pending or
        running can't be retried at all: it would run twice.
        """
        from ..executors import FINAL_STATES
        # A job Slurm accepted just before catena stopped has no id in the store yet.
        # Find it by its tag, so the retry waits for it or reuses it instead of
        # submitting it a second time.
        run.adopt_tagged(force=True)
        if all(j.state in FINAL_STATES for j in run.jobs if j.jobid is not None):
            return run
        try:
            run.refresh(events=False)
        except Exception as e:
            raise ValueError(f"can't check run {run.run_id} with the cluster before retrying "
                             f"({e}); its recorded states may be out of date") from None
        busy = [j.name for j in run.jobs if j.jobid is not None and j.state not in FINAL_STATES]
        if busy:
            shown = ', '.join(busy[:5]) + (f' and {len(busy) - 5} more' if len(busy) > 5 else '')
            raise ValueError(f"{len(busy)} job{'s' if len(busy) > 1 else ''} of run {run.run_id} "
                             f"{'are' if len(busy) > 1 else 'is'} still pending or running "
                             f"({shown}): retrying now would run them twice. Wait for them "
                             f"(catena status {run.run_id} --watch), or cancel the run "
                             f"(catena cancel {run.run_id}), then retry")
        return run

    # ---------- partial runs ----------

    def _select(self, dag: TaskDAG) -> None:
        """
        Work out which jobs run (`only`, plus descendants with `downstream`) and,
        for the jobs they need that don't run, which earlier run's outputs to use.
        Raises ValueError with what to do when a needed job has no usable outputs.
        """
        if self.retry:
            self.from_run = self.retry
            rows = {j['name']: j for j in self._source_run()['jobs']}
            self.only = [n for n in dag.order()
                         if (rows.get(n) or {}).get('state') not in ('COMPLETED', 'REUSED')]
            self.downstream = True
            if not self.only:
                raise ValueError(f"nothing to retry: every job of run {self.retry} completed")
        if self.only is None:
            if self.from_run:
                raise ValueError("--from-run reuses outputs for the jobs you don't run: "
                                 "name the jobs to run with --only")
            self.selected, self.reuse = None, {}
            return
        unknown = [n for n in self.only if n not in dag]
        if unknown:
            raise ValueError(f"no job named {', '.join(map(repr, unknown))} in the manifest "
                             f"(jobs: {', '.join(dag.order())})")
        selected = set(self.only)
        if self.downstream:
            for name in list(selected):
                selected |= nx.descendants(dag, name)
        needed = set().union(*(nx.ancestors(dag, n) for n in selected)) - selected
        self.selected = selected
        self.reuse = {}
        if not needed and not self.from_run:
            return
        if not self.from_run:
            raise ValueError(f"{', '.join(sorted(needed))} must run first: add them to --only, "
                             f"or reuse their outputs with --from-run <run> (or 'latest')")
        source = self._source_run()
        self.parent_run = source['run_id']
        rows = {j['name']: j for j in source['jobs']}
        from ..store import open_store
        store = open_store()
        missing = []
        for name in dag.order():
            if name in selected:
                continue
            row = rows.get(name) or {}
            usable = row.get('state') in ('COMPLETED', 'REUSED')
            if not usable:
                if name in needed:
                    missing.append(f"{name} ({row.get('state') or 'not in that run'})")
                continue
            run = row.get('reused_from') or source['run_id']
            origin = store.get_run(run) if run != source['run_id'] else source
            self.reuse[name] = {'run': run,
                                'lux_root': (origin or source).get('lux_root') or source['lux_root'],
                                'remote': bool((origin or source).get('remote')),
                                'cluster': (origin or source).get('cluster_profile')}
        if missing:
            raise ValueError(f"run {source['run_id']} has no outputs to reuse for: "
                             f"{', '.join(missing)}; add them to --only to run them again")

    def _source_run(self) -> Dict[str, Any]:
        """The run given by from_run, as a stored record."""
        from ..identity import current
        from ..store import open_store
        store = open_store()
        p = current()
        owner = p.name if p is not None and not p.is_admin else None
        if self.from_run == 'latest':
            run_id = store.latest_run_of(str(self.manifest), owner=owner)
            if run_id is None:
                raise ValueError(f"no earlier run of {self.manifest} to reuse outputs from")
        else:
            run_id = store.find_run(self.from_run, owner=owner)
            if run_id is None:
                raise ValueError(f"no recorded run {self.from_run!r} to reuse outputs from")
        return store.get_run(run_id)

    def runs(self, name: str) -> bool:
        """Whether job `name` is run (not skipped or reused) this time."""
        return self.selected is None or name in self.selected

    def _check_reused_outputs(self) -> None:
        """On the cluster's own filesystem, check every reused input is still there. A run
        on this machine reading a remote run's outputs copies a sample of each with
        `sample` (catena.lib.sample), and refuses without it."""
        if self.remote or not self.reuse:
            return
        for jobdef in self.definitions:
            if not self.runs(jobdef.name):
                continue
            for local, ref in (jobdef.inputs or {}).items():
                producer, output = lux.parse_ref(ref)
                src = self.reuse.get(producer)
                if src is None:
                    continue
                if src.get('remote') and self.sample_mb is not None:
                    self._sample_input(producer, output, src)
                    continue
                path = Path(str(lux.run_folder(src['lux_root'], src['run']))) / producer / output
                if not (path / '_lux.json').is_file():
                    if src.get('remote'):
                        raise ValueError(
                            f"'{jobdef.name}' reads {ref} from run {src['run']}, which ran on "
                            f"cluster {src.get('cluster') or '?'}: its outputs are on the cluster "
                            f"({path}), not on this machine. Copy a sample of them here with "
                            f"--sample [MB], run '{producer}' here too (add it to --only), or "
                            f"run on the cluster")
                    raise ValueError(f"'{jobdef.name}' reads {ref} from run {src['run']}, but "
                                     f"{path} is gone or incomplete; run '{producer}' again "
                                     f"(add it to --only)")

    def _sample_input(self, producer: str, output: str, src: Dict[str, Any]) -> None:
        """Copy a sample of a remote run's output to this run's Lux root and read it from
        there: the producer's reused outputs then come from <lux root>/_samples/<run>."""
        from ..lib.files import FileAccessError
        from ..lib.sample import fetch_sample
        from ..runs import Run
        samples = Path(self.lux_root) / '_samples'
        if not src.get('sampled'):
            src['remote_lux_root'] = src['lux_root']
        root = f"{lux.run_folder(src['remote_lux_root'], src['run'])}/{producer}/{output}"
        dest = Path(str(lux.run_folder(str(samples), src['run']))) / producer / output
        try:
            files = Run.load(src['run']).files
            budget = None if self.sample_mb < 0 else self.sample_mb     # < 0: the default
            meta = fetch_sample(files, root, dest, budget, run=src['run'])
        except FileAccessError as e:
            raise ValueError(f"couldn't copy a sample of {producer}.{output} from run "
                             f"{src['run']}: {e}") from None
        src.update(lux_root=str(samples), sampled=True)
        self.sampled[f'{producer}.{output}'] = meta
        s = meta.get('sample') or {}
        logger.info(f"{producer}.{output}: a sample of {s.get('files')} of "
                    f"{s.get('of_files')} files ({(s.get('bytes') or 0) / 1024 / 1024:.1f} MB"
                    + (f", {meta.get('rows')} of {s.get('rows_of')} rows" if 'rows' in meta
                       else '') + f") from run {src['run']}")

    def plan(self) -> TaskDAG:
        """Validate the manifest and return its DAG without touching the cluster."""
        try:
            return self.load()
        finally:
            self.__exit__(None, None, None)

    def _profile(self, required: bool = True):
        """The run's cluster profile (None if it can't be read and isn't required)."""
        from ..models.config import LOCAL, local_profile
        try:
            return CatenaConfig.read(self.catena_config).get_profile(self.cluster_profile)
        except FileNotFoundError:
            if self.cluster_profile == LOCAL:          # needs no catena config
                return local_profile()
            if required:
                raise
            return None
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
        sources = {name: str(lux.run_folder(src['lux_root'], src['run']))
                   for name, src in self.reuse.items()}
        return lux.task_env(self.lux_root, self.run_id, jobdef.name,
                            jobdef.inputs, jobdef.outputs, sources=sources)

    def build_jobs(self):
        """Create a SlurmJob per definition (needs the catena config and scontrol)."""
        cp = self._profile()
        profile = (self.cluster_profile if self.catena_config is None
                   else f"{self.cluster_profile}@{self.catena_config}")
        self.profile_ref = profile

        from .. import limits as _limits
        _limits.check_cluster(self.limits, self.cluster_profile)
        over: List[str] = []
        self._check_reused_outputs()
        # where the jobs' data lives (catena.lib.lux_backends); refused early if unusable
        from ..lib.lux_backends import backend_for
        self.lux_backend = backend_for(getattr(cp, 'lux_backend', None) if cp.backend == 'slurm' else 'local')
        if any(d.inputs or d.outputs for d in self.definitions):
            self.lux_backend.check()
        snap = self._snapshot()
        self._names = {d.name for d in self.definitions}
        tuner = self._tuner(cp)
        for jobdef in self.definitions:
            if not self.runs(jobdef.name):
                continue
            if cp.backend not in ('slurm', 'local'):
                raise NotImplementedError(f"backend '{cp.backend}' is not supported yet")

            # Lux env vars ride along with the user's env_extra
            env_extra = dict(jobdef.env_extra or {})
            env_extra.update(self.lux_env(jobdef))

            # only what the manifest set: model defaults would send invalid values
            opts = jobdef.job.model_dump(exclude_unset=True, exclude_none=True) if jobdef.job else {}
            opts.pop('name', None)
            if self.partition and cp.backend == 'slurm':
                opts.setdefault('partition', self.partition)
            own_cwd = 'current_directory' in opts
            # insights: what the job runs, and the requests `optimize` changes
            code = self.job_codes[jobdef.name] = job_code(jobdef, self._base())
            if tuner is not None:
                try:
                    opts, self.requested[jobdef.name] = tuner.apply(jobdef.name, opts, code)
                except Exception as e:           # never let insights stop a run
                    logger.warning(f"insights: couldn't tune {jobdef.name}: {e}")
                    self.requested[jobdef.name] = requested_from(opts)
            else:
                self.requested[jobdef.name] = requested_from(opts)
            # the user's limits see what goes to Slurm: --partition and tuning counted
            over += _limits.check_job(self.limits, jobdef.name, opts,
                                      requested_from(opts))

            # one log per array task: %A is the array's job id, %a the task
            jid = '%A_%a' if jobdef.array is not None else '%j'
            if self.remote:
                # catena can't create folders on the cluster, and Slurm fails a
                # job whose log folder is missing: logs go straight into
                # log_dir (default work_dir), which must exist
                log_dir = self.log_dir.rstrip('/')
                opts.setdefault('current_directory', self.work_dir)
                opts.setdefault('standard_out', f"{log_dir}/{self.run_id}.{jobdef.name}.{jid}.out")
                opts.setdefault('standard_error', f"{log_dir}/{self.run_id}.{jobdef.name}.{jid}.err")
            else:
                # stdout/stderr go to the run folder unless the manifest says
                # otherwise, so logs sit next to the run's data
                log_dir = Path(self.lux_root) / self.run_id / '_catena' / 'logs'
                if 'standard_out' not in opts or 'standard_error' not in opts:
                    log_dir.mkdir(parents=True, exist_ok=True)
                opts.setdefault('standard_out', str(log_dir / f"{jobdef.name}-{jid}.out"))
                opts.setdefault('standard_error', str(log_dir / f"{jobdef.name}-{jid}.err"))

            job_class = LocalJob if cp.backend == 'local' else SlurmJob
            job = job_class(name=jobdef.name,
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
                           retries=jobdef.retries,
                           retry_delay=jobdef.retry_delay,
                           timeout=jobdef.timeout,
                           array=jobdef.array,
                           array_parallel=jobdef.array_parallel,
                           container=jobdef.container,
                           lux_backend=self.lux_backend.name,
                           code_snapshot=self._code_block(snap, jobdef, move=not own_cwd),
                           **opts)
            self.jobs.append(job)
        if over:
            raise _limits.LimitError(over)

        # build now so bad references / cycles fail before anything is submitted
        self.jobs.build_dag(external={d.name for d in self.definitions if not self.runs(d.name)})

    def _base(self) -> Path:
        return Path(self.base_dir) if self.base_dir else Path(self.manifest).parent

    @property
    def pipeline(self) -> Optional[str]:
        """The key insights group this manifest's runs by (catena.insights.pipeline_key)."""
        from_text = (self.base_dir is not None
                     and Path(self.manifest).parent.resolve() != Path(self.base_dir).resolve())
        return pipeline_key(self.pipeline_name, str(self.manifest),
                            str(self.base_dir) if self.base_dir else None, from_text)

    def _tuner(self, cp):
        """The Tuner for this submit, or None when `optimize: off` or the run store
        can't be read (insights never stop a run)."""
        spec = self.optimize_spec
        if spec is not None and spec.mode == 'off':
            return None
        try:
            from ..store import _owner, open_store
            from ..limits import tightest
            # tuning stays inside the cluster's bounds and the user's own
            bounds = tightest(getattr(cp, 'optimize_limits', None),
                              self.limits.optimize if self.limits is not None else None)
            tuner = Tuner(open_store(), self.pipeline, spec, owner=_owner(), limits=bounds)
        except Exception as e:
            logger.warning(f"insights: couldn't read this pipeline's history: {e}")
            return None
        self.tuning_notes = tuner.notes
        return tuner

    def _snapshot(self):
        """
        Take the project's code snapshot (also when only planning, so code over the
        limit is caught early). submit() stores it when the run's Lux root is on this
        machine; for a remote run it travels in the jobs' drivers.
        """
        from ..lib import snapshot
        enabled, max_mb, exclude = snapshot.settings(self.snapshot_spec)
        self._snap = None
        if not enabled:
            return None
        base = Path(self.base_dir) if self.base_dir else Path(self.manifest).parent
        skip = [] if self.remote else [Path(self.lux_root)]
        snap = snapshot.collect(base, max_mb=max_mb, exclude=exclude, skip=skip)
        self.code = snap.record()
        self._snap = snap
        return snap

    def _code_block(self, snap, jobdef, move: bool = True) -> Optional[str]:
        """The driver bash for a remote job: jobs with no dependency in this run carry
        the archive (the first to start unpacks it); the others find it there."""
        if snap is None or not self.remote:
            return None
        from ..lib import snapshot
        parents = [p for ps in (jobdef.dependencies or {}).values()
                   for p in ([ps] if isinstance(ps, str) else ps)]
        # an input from another job of this run makes it a parent too
        parents += [str(src).split('.', 1)[0] for src in (jobdef.inputs or {}).values()]
        carries = not any(p != jobdef.name and self.runs(p) and p in self._names
                          for p in parents)
        return snapshot.driver_block(snap.hash, snap.payload() if carries else None,
                                     f"CATENA_CODE_{snap.hash}", move=move)

    # backwards compatible name
    def parse_manifest(self):
        self.load()
        self.build_jobs()

    # ---------- running ----------

    def submit(self):
        """Submit job manifest to cluster in dependency order and record the run"""
        if getattr(self, '_snap', None) is not None and not self.remote:
            from ..lib import snapshot
            snapshot.store(self._snap, self.lux_root)
        # The run is recorded before its first job goes, and each job's id as soon as
        # Slurm accepts it. A catena that is killed half way (test plan E1) then leaves a
        # run that `catena status` shows and `catena retry` finishes, instead of jobs in
        # Slurm that no run knows about.
        store = self.save_run()
        for ref, meta in self.sampled.items():
            producer = ref.split('.', 1)[0]
            store.add_event(self.run_id, producer, 'sampled',
                            {'output': ref, **(meta.get('sample') or {}),
                             'rows': meta.get('rows')})
        try:
            record_tuned(store, self.run_id,
                         [{'name': n, 'requested': r} for n, r in self.requested.items()],
                         self.optimize_spec.mode if self.optimize_spec else 'suggest')
        except Exception as e:
            logger.warning(f"insights: couldn't record tuned events: {e}")
        self.jobs.submit(on_submit=lambda job: store.set_job_id(self.run_id, job.name,
                                                                job.jobid))
        self.submitted = True
        return self.jobs

    def run_record(self) -> Dict[str, Any]:
        submitted = {job.name: job for job in self.jobs}
        jobs = []
        # manifest order, with jobs reused from an earlier run in their place
        for jobdef in self.definitions or [j for j in self.jobs]:
            job = submitted.get(jobdef.name)
            if job is not None:
                jobs.append({
                    "name": job.name,
                    "jobid": job.jobid,
                    "depends_on": {t: [p.name for p in ps] for t, ps in job.depmap.items() if ps},
                    "inputs": job.inputs or {},
                    "outputs": list((job.outputs or {}).keys()),
                    "stdout": getattr(job.request.job, 'standard_out', None),
                    "stderr": getattr(job.request.job, 'standard_error', None),
                    "array": ({"count": job.array.count, "slurm": job.array.slurm,
                               "params": job.array.params}
                              if getattr(job, 'array', None) is not None else None),
                    "code": self.job_codes.get(job.name),
                    "requested": self.requested.get(job.name),
                })
            elif jobdef.name in self.reuse:
                jobs.append({
                    "name": jobdef.name, "jobid": None, "state": "REUSED",
                    "reused_from": self.reuse[jobdef.name]['run'],
                    "depends_on": {}, "inputs": jobdef.inputs or {},
                    "outputs": list((jobdef.outputs or {}).keys()),
                })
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
            "parent_run": self.parent_run,
            "notify": self.notify or None,
            "code": self.code,
            "pipeline": self.pipeline,
            "optimize": (self.optimize_spec.model_dump() if self.optimize_spec is not None
                         else None),
            "jobs": jobs,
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
