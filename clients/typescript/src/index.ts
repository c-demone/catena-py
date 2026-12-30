// SPDX-FileCopyrightText: 2022-2026 Chris Demone
// SPDX-License-Identifier: Apache-2.0
/**
 * TypeScript client for `catena serve`.
 *
 *   const catena = new Catena({ url: "http://127.0.0.1:8765", token });
 *   const { run, dag, timeline } = await catena.run("latest");
 *   const stop = catena.watch(run.run_id, {
 *     state: (s) => console.log(s.job, s.state),
 *     end: (e) => console.log("run", e.status),
 *   });
 *
 * Request bodies come from the generated OpenAPI types (schema.d.ts); the
 * response shapes the monitor uses are typed here.
 */
import type { components } from "./schema";

export type ManifestIn = components["schemas"]["ManifestIn"];
export type RunIn = components["schemas"]["RunIn"];
/** A Slurm partition as GET /clusters/{name}/partitions sends it. */
export interface Partition {
  name: string;
  /** Node list (Slurm's "configured" nodes), when slurmrestd gives it. */
  nodes: string | null;
  total_nodes: number | null;
  state: string[] | string | null;
  max_time: unknown;
}
export type RetryIn = components["schemas"]["RetryIn"];
export type SessionIn = components["schemas"]["SessionIn"];

export type ApplyIn = components["schemas"]["ApplyIn"];

/** A pipeline with recorded runs (GET /pipelines). */
export interface PipelineSummary {
  /** The key the insights endpoints take: the manifest's `name:`, else its path. */
  pipeline: string;
  /** Short name (folder/file for a path); works in place of the key when unique. */
  name: string;
  manifest: string | null;
  runs: number;
  last_submitted: number;
}

/** p50, the configured percentile (p95 by default) and the highest value. */
export type Spread = { p50: number; max: number } & Record<string, number>;

/** A recommendation for a job's next run (catena.insights). */
export interface Recommendation {
  kind: "memory" | "time" | "cpus" | "partition" | "array" | "reuse";
  /** The manifest option it changes (memory_per_node, time_limit, cpus_per_task, …). */
  field: string;
  current: number | string | null;
  /** The recommended value; null for a flag with no value (busy CPUs). */
  value: number | string | null;
  unit: string;
  reason: string;
  /** How many runs it rests on. */
  runs: number;
  /** Whether `optimize: auto` applies it (memory, time, CPUs); the rest are suggestions. */
  auto: boolean;
  /** Never below this: the highest peak memory (MB) or longest run (minutes) seen. */
  floor: number | null;
}

/** What `optimize` changed for a job at submit: {memory: {from, to, reason, by}}. */
export type Tuned = Record<string, { from: number | null; to: number; reason: string; by: "auto" | "user" }>;

export interface JobInsights {
  job: string;
  /** Runs in its history (back to a change of code or input size). */
  runs: number;
  left_out: { code_changed: number; input_size_changed: number };
  latest_run: string | null;
  requested: { cpus: number | null; memory_mb: number | null; time_minutes: number | null;
               partition: string | null; memory_field?: string; paused?: string | boolean };
  tuned_in_latest: Tuned;
  used: { peak_memory_mb: Spread | null; elapsed_seconds: Spread | null;
          cpu_efficiency: Spread | null };
  queue_wait_seconds: Spread | null;
  core_hours: { total: number; per_run: number } | null;
  /** How its runs ended: {COMPLETED: 18, OUT_OF_MEMORY: 1}. */
  endings: Record<string, number>;
  recommendations: Recommendation[];
  /** Values applied at every submit, and whether tuning is paused after a failure. */
  tuning: { overrides: Record<string, number>; paused: boolean; reason: string | null;
            updated: number | null; updated_by: string | null } | null;
}

export interface PipelineInsights {
  pipeline: string;
  name: string;
  manifest: string | null;
  mode: "off" | "suggest" | "auto";
  /** The manifest's `optimize:` settings (percentile, headrooms, …). */
  settings: Record<string, number | string>;
  window: number;
  runs: number;
  jobs: JobInsights[];
}

export type JobState =
  | "PENDING" | "CONFIGURING" | "RUNNING" | "COMPLETING" | "COMPLETED"
  | "FAILED" | "TIMEOUT" | "OUT_OF_MEMORY" | "NODE_FAIL" | "CANCELLED"
  | "SKIPPED" | "PREEMPTED"
  | "REUSED"                 // not run: outputs taken from an earlier run (reused_from)
  | string;

export type EdgeKind = "afterok" | "afterany" | "afternotok" | "after" | "aftercorr" | "singleton" | "data";

export interface GraphNode<D = Record<string, unknown>> {
  id: string;
  data: D;
  position?: { x: number; y: number };
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  kind: EdgeKind;
  sourceHandle?: string;   // data edges: output name
  targetHandle?: string;   // data edges: input name
}

/** Manifest as the editor works with it (YAML <-> graph, see catena.graph). */
export interface Graph {
  version: 1;
  manifest: Record<string, unknown>;
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export interface RunSummary {
  run_id: string;
  manifest: string | null;
  profile: string;
  cluster_profile: string | null;
  lux_root: string;
  remote: boolean;
  work_dir: string | null;
  log_dir: string | null;
  submitted: number;          // epoch seconds
  finished: number | null;
  status: "RUNNING" | "COMPLETED" | "FAILED" | "CANCELLED" | "UNKNOWN";
  parent_run: string | null;  // a retry or partial run: the run it reuses outputs from
  owner?: string | null;      // on a team server, who started it
  /** Jobs per state: in GET /runs/{id} and the live stream. */
  counts?: Record<string, number>;
  /** In GET /runs: how many jobs, and how many completed. */
  job_count?: number;
  completed?: number;
  refresh_error?: string;
}

export interface DagNodeData {
  state: JobState | null;
  jobid: string | null;
  reused_from: string | null; // state REUSED: the run whose outputs this job uses
  // a job array: its size and how many tasks are in each state
  array: { count: number; tasks: Record<string, number> | null } | null;
  outputs: string[];
  exit_code: number | null;
  reason: string | null;
}

export interface TimelineRow {
  job: string;
  jobid: string | null;
  state: JobState | null;
  nodes: string | null;
  submitted: number | null;
  started: number | null;
  ended: number | null;
  queued_seconds: number | null;
  run_seconds: number | null;
  exit_code: number | null;
  cpu_seconds: number | null;
  peak_memory_mb: number | null;
  depends_on: Record<string, string[]>;
}

export interface RunDetail {
  run: RunSummary;
  dag: { nodes: GraphNode<DagNodeData>[]; edges: GraphEdge[] };
  timeline: TimelineRow[];
}

export interface RunEvent {
  id: number;
  run_id: string;
  job: string | null;
  ts: number;
  kind: string;               // state_changed, started, output_sealed, ...
  source: "catena" | "driver";
  data: Record<string, unknown>;
}

export interface JobDetails {
  job_id: number | string;
  name: string | null;
  state: JobState | null;
  reason: string | null;
  partition: string | null;
  nodes: string | null;
  submit_time: number | null;
  start_time: number | null;
  end_time: number | null;
  exit_code: number | null;
  signal: string | null;
  cpus: number | null;
  memory_mb: number | null;
  time_limit_minutes: number | null;
  stdout: string | null;
  stderr: string | null;
  working_directory: string | null;
  user: string | null;
  account: string | null;
  usage: { cpu_seconds: number | null; peak_memory_mb: number | null; elapsed_seconds: number | null } | null;
  source: "scheduler" | "accounting";
  array_tasks: ArrayTask[] | null;   // a job array: one entry per task
}

export interface ArrayTask {
  index: number;
  state: JobState | null;
  exit_code: number | null;
  job_id: number | string | null;
  nodes: string | null;
  start_time: number | null;
  end_time: number | null;
}

export interface JobInfo {
  name: string;
  jobid: string | null;
  state: JobState | null;
  depends_on: Record<string, string[]>;
  inputs: Record<string, string>;
  outputs: string[];
  details: JobDetails | null;
  log_paths: { out: string | null; err: string | null };
}

export interface OutputInfo {
  job: string;
  output: string;
  path: string;
  sealed: boolean;
  manifest?: { kind: "table" | "blob"; format?: string; rows?: number; files?: unknown[]; [k: string]: unknown };
  error?: string;
}

/** One resource sample from the job driver (every $CATENA_SAMPLE_SECONDS, default 2). */
export interface MetricSample {
  ts: number;
  cpu: number | null;          // % of one core (400 = four busy cores)
  rss_mb: number;
  procs: number;
  gpu?: number;                // average utilisation % over the job's GPUs
  gpu_mem_mb?: number;
  gpu_mem_total_mb?: number;
  gpus?: number;
}

export interface JobMetrics {
  allocation: { cpus: number | null; mem_mb: number | null; host: string | null };
  samples: MetricSample[];
}

/** A cluster profile as the Clusters page edits it (POST/PUT /clusters). */
export interface ClusterProfile {
  name?: string;
  api_host: string;
  api_port?: string;
  api_proto?: string;
  api_version?: string;
  auth?: "scontrol" | "token" | "oidc";
  user?: string;
  oidc_user_claim?: string;
  identity?: "shared" | "impersonate" | "per_user";
  verify_user?: "auto" | "always" | "never";
  token_lifespan?: number;
  tls_verify?: boolean | string;
  ssh_tunnel?: string;
  ssh_files?: string;
  work_dir?: string;
  log_dir?: string;
}

/** A cluster in GET /clusters, with what sign-in is stored for it. */
export interface ClusterInfo extends ClusterProfile {
  name: string;
  backend: string;
  remote: boolean;
  credential: { kind: string; stored: boolean | null; expires: number | null; expired?: boolean };
  /** Team servers: the signed-in user's own values for this profile (already applied above). */
  mine?: MyClusterSettings;
}

/** One entry of the audit log (GET /audit). */
export interface AuditEntry {
  id: string;
  ts: number;
  actor: string | null;
  action: string;
  target: string | null;
  outcome: "ok" | "denied" | "failed" | string;
  detail: Record<string, unknown>;
  source: string | null;
}

/** Your ssh key for reading your logs on a cluster (team servers). */
export interface SshKeyInfo {
  cluster: string;
  public_key: string | null;
  /** The line to add to ~/.ssh/authorized_keys on the cluster. */
  authorized_keys: string | null;
}

/** What a user may set for themselves on a shared cluster profile (team servers). */
export interface MyClusterSettings {
  work_dir?: string;
  log_dir?: string;
  ssh_files?: string;
  ssh_tunnel?: string;
}

/** One step of the connection test. ok: true, false, or null (couldn't tell). */
export interface ClusterTestStep { step: string; ok: boolean | null; detail: string }
export interface ClusterTest {
  ok: boolean;
  steps: ClusterTestStep[];
  suggested_version: string | null;
  user: string | null;
  partitions: string[];
}

export interface NodeUsage {
  name: string;
  state: string | null;
  partitions: string[];
  cpus: number | null;
  alloc_cpus: number | null;
  cpu_load: number | null;     // load average
  cpu_percent: number | null;
  memory_mb: number | null;
  alloc_memory_mb: number | null;
  free_memory_mb: number | null;
  memory_used_mb: number | null;
}

export interface Session {
  id: string;
  cluster: string;
  job_id: string;
  port: number;
  folder: string | null;
  created: number;
  state: JobState;
  node: string | null;
  url: string | null;
  tunnel: string | null;
  password?: string;
}

export interface WatchHandlers {
  state?: (e: { job: string; state: JobState | null }) => void;
  event?: (e: RunEvent) => void;
  run?: (r: RunSummary) => void;
  warning?: (w: { message: string }) => void;
  end?: (e: { status: string }) => void;
}

/** How to sign in to a server (GET /auth). */
export interface AuthInfo {
  kind: string;                 // "token", "none", "oidc"…
  multi_user: boolean;
  [key: string]: unknown;       // e.g. issuer, client_id, scopes for "oidc"
}

/** The signed-in user (GET /me). */
export interface Me {
  name: string;
  slurm_user?: string;
  display_name?: string;
  email?: string | null;
  roles: string[];
  single_user: boolean;
}

export interface StoredCredential {
  cluster: string;
  stored: boolean;
  expires: number | null;       // epoch seconds
}

export class CatenaError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export class Catena {
  readonly url: string;
  private token?: string;

  constructor(opts: { url: string; token?: string }) {
    this.url = opts.url.replace(/\/$/, "") + "/api/v1";
    this.token = opts.token;
  }

  /** Replace the bearer token, e.g. after the identity provider refreshed it. */
  setToken(token: string | undefined) { this.token = token; }

  private async req<T>(method: string, path: string, body?: unknown, text = false): Promise<T> {
    const res = await fetch(this.url + path, {
      method,
      headers: {
        ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
        ...(this.token ? { Authorization: `Bearer ${this.token}` } : {}),
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    if (!res.ok) {
      let detail = res.statusText;
      try { detail = (await res.json()).detail ?? detail; } catch { /* not json */ }
      throw new CatenaError(res.status, String(detail));
    }
    if (res.status === 204) return undefined as T;
    return (text ? await res.text() : await res.json()) as T;
  }

  // server and clusters
  health() { return this.req<{ ok: boolean; version: string; plugins: string[] }>("GET", "/health"); }
  authInfo() { return this.req<AuthInfo>("GET", "/auth"); }

  // the signed-in user
  me() { return this.req<Me>("GET", "/me"); }
  myCredentials() { return this.req<StoredCredential[]>("GET", "/me/credentials"); }
  storeCredential(cluster: string, token: string) {
    return this.req<void>("PUT", `/me/credentials/${encodeURIComponent(cluster)}`, { token });
  }
  deleteCredential(cluster: string) {
    return this.req<void>("DELETE", `/me/credentials/${encodeURIComponent(cluster)}`);
  }
  /** Your ssh key for a cluster: its public half, or null. */
  mySshKey(cluster: string) {
    return this.req<SshKeyInfo>("GET", `/me/ssh-keys/${encodeURIComponent(cluster)}`);
  }
  /** Make (or replace) your ssh key for a cluster. */
  makeSshKey(cluster: string) {
    return this.req<SshKeyInfo>("POST", `/me/ssh-keys/${encodeURIComponent(cluster)}`);
  }
  deleteSshKey(cluster: string) {
    return this.req<void>("DELETE", `/me/ssh-keys/${encodeURIComponent(cluster)}`);
  }
  /** Your own values for a shared cluster profile (team servers). */
  myCluster(name: string) {
    return this.req<MyClusterSettings>("GET", `/me/clusters/${encodeURIComponent(name)}`);
  }
  /** Set them; values left out go back to the profile's. */
  setMyCluster(name: string, settings: MyClusterSettings) {
    return this.req<MyClusterSettings>("PUT", `/me/clusters/${encodeURIComponent(name)}`, settings);
  }
  clusters() { return this.req<ClusterInfo[]>("GET", "/clusters"); }
  /** Who did what, newest first (admins only on a team server). `since`: 7d, 12h, a date. */
  audit(q: { since?: string; until?: string; actor?: string; action?: string; limit?: number } = {}) {
    const params = new URLSearchParams();
    for (const [k, v] of Object.entries(q)) if (v !== undefined) params.set(k, String(v));
    const qs = params.toString();
    return this.req<AuditEntry[]>("GET", `/audit${qs ? `?${qs}` : ""}`);
  }
  addCluster(profile: ClusterProfile & { name: string }) {
    return this.req<ClusterProfile>("POST", "/clusters", profile);
  }
  saveCluster(name: string, profile: ClusterProfile) {
    return this.req<ClusterProfile>("PUT", `/clusters/${encodeURIComponent(name)}`, profile);
  }
  removeCluster(name: string) { return this.req<void>("DELETE", `/clusters/${encodeURIComponent(name)}`); }
  /** The step-by-step connection test: a saved cluster by name, or a profile before saving. */
  testCluster(nameOrProfile: string | ClusterProfile) {
    return typeof nameOrProfile === "string"
      ? this.req<ClusterTest>("POST", `/clusters/${encodeURIComponent(nameOrProfile)}/test`)
      : this.req<ClusterTest>("POST", "/clusters/test", nameOrProfile);
  }
  /** Keep a Slurm token, or a sign-in token for auth: oidc, for a cluster (desktop servers). */
  storeClusterToken(name: string, token: string) {
    return this.req<{ stored: boolean; expires: number | null }>(
      "PUT", `/clusters/${encodeURIComponent(name)}/token`, { token });
  }
  forgetClusterToken(name: string) {
    return this.req<void>("DELETE", `/clusters/${encodeURIComponent(name)}/token`);
  }
  checkCluster(name: string) { return this.req<Record<string, unknown>>("GET", `/clusters/${encodeURIComponent(name)}/check`); }

  // manifests
  validate(m: ManifestIn) { return this.req<{ ok: boolean; error?: string; jobs?: number }>("POST", "/manifests/validate", m); }
  plan(m: ManifestIn) { return this.req<{ graph: Graph; order: string[]; cluster_profile: string; remote: boolean; lux_root: string }>("POST", "/manifests/plan", m); }
  toGraph(m: ManifestIn) { return this.req<Graph>("POST", "/manifests/to-graph", m); }
  toYaml(graph: Graph) { return this.req<string>("POST", "/manifests/to-yaml", { graph }, true); }

  // runs and the monitor
  runs(limit = 20) { return this.req<RunSummary[]>("GET", `/runs?limit=${limit}`); }
  submit(r: RunIn) { return this.req<RunSummary>("POST", "/runs", r); }
  run(id: string, refresh = true) { return this.req<RunDetail>("GET", `/runs/${id}?refresh=${refresh}`); }
  cancel(id: string) { return this.req<{ cancelled: string[] }>("POST", `/runs/${id}/cancel`); }
  /** A new run of what didn't complete (and everything after it), reusing the rest. */
  retry(id: string, r: RetryIn = {}) { return this.req<RunSummary>("POST", `/runs/${id}/retry`, r); }
  timeline(id: string) { return this.req<TimelineRow[]>("GET", `/runs/${id}/timeline`); }
  events(id: string, opts: { job?: string; after?: number } = {}) {
    const q = new URLSearchParams();
    if (opts.job) q.set("job", opts.job);
    if (opts.after) q.set("after", String(opts.after));
    return this.req<RunEvent[]>("GET", `/runs/${id}/events?${q}`);
  }
  job(id: string, job: string) { return this.req<JobInfo>("GET", `/runs/${id}/jobs/${job}`); }
  /** A job's log; for a job array, one task's (default: the first that failed, else the first). */
  logs(id: string, job: string, stream: "out" | "err" = "out", offset = 0, task?: number) {
    const t = task === undefined ? "" : `&task=${task}`;
    return this.req<string>("GET", `/runs/${id}/jobs/${job}/logs?stream=${stream}&offset=${offset}${t}`, undefined, true);
  }
  outputs(id: string) { return this.req<OutputInfo[]>("GET", `/runs/${id}/outputs`); }
  /** Resource samples of a job; pass the last sample's ts as `after` to get only new ones. */
  metrics(id: string, job: string, after = 0) {
    return this.req<JobMetrics>("GET", `/runs/${id}/jobs/${job}/metrics?after=${after}`);
  }
  /** The cluster's partitions: name, nodes, state and longest time limit. */
  partitions(cluster: string) {
    return this.req<Partition[]>("GET", `/clusters/${encodeURIComponent(cluster)}/partitions`);
  }
  /** Compute nodes and their load now (optionally one partition). */
  nodes(cluster: string, partition?: string) {
    const q = partition ? `?partition=${encodeURIComponent(partition)}` : "";
    return this.req<NodeUsage[]>("GET", `/clusters/${encodeURIComponent(cluster)}/nodes${q}`);
  }
  preview(id: string, job: string, output: string, rows = 20) {
    return this.req<{ kind: string; schema?: { name: string; type: string }[]; rows: Record<string, unknown>[] | null; total_rows?: number }>(
      "GET", `/runs/${id}/outputs/${job}/${output}/preview?rows=${rows}`);
  }

  // insights: requested against used per job, and recommendations
  pipelines() { return this.req<PipelineSummary[]>("GET", "/pipelines"); }
  /** `pipeline`: a key or short name from pipelines(); `window`: how many recent runs. */
  insights(pipeline: string, opts: { job?: string; window?: number } = {}) {
    const q = new URLSearchParams();
    if (opts.job) q.set("job", opts.job);
    if (opts.window) q.set("window", String(opts.window));
    return this.req<PipelineInsights>("GET", `/pipelines/${pipelinePath(pipeline)}/insights?${q}`);
  }
  /** Ask for the job's recommended memory, time and/or CPUs from the next run on. */
  applyRecommendations(pipeline: string, job: string, kinds?: ("memory" | "time" | "cpus")[]) {
    return this.req<{ job: string; overrides: Record<string, number> }>(
      "POST", `/pipelines/${pipelinePath(pipeline)}/jobs/${encodeURIComponent(job)}/apply`,
      kinds ? { kinds } : {});
  }
  /** Back to the manifest's own values for the job. */
  resetTuning(pipeline: string, job: string) {
    return this.req<{ job: string; reset: boolean }>(
      "POST", `/pipelines/${pipelinePath(pipeline)}/jobs/${encodeURIComponent(job)}/reset`);
  }
  /** Turn tuning back on after a failure paused it for the job. */
  resumeTuning(pipeline: string, job: string) {
    return this.req<{ job: string; paused: boolean }>(
      "POST", `/pipelines/${pipelinePath(pipeline)}/jobs/${encodeURIComponent(job)}/resume`);
  }

  // live updates (server-sent events); returns a function that stops watching
  private sse(path: string, handlers: Record<string, ((data: any) => void) | undefined>): () => void {
    const sep = path.includes("?") ? "&" : "?";
    const src = new EventSource(this.url + path + (this.token ? `${sep}token=${encodeURIComponent(this.token)}` : ""));
    for (const [name, fn] of Object.entries(handlers)) {
      if (fn) src.addEventListener(name, (e) => fn(JSON.parse((e as MessageEvent).data)));
    }
    src.addEventListener("end", () => src.close());
    return () => src.close();
  }
  watch(id: string, h: WatchHandlers) { return this.sse(`/runs/${id}/stream`, h as any); }
  /**
   * Follows a job's log: what's there, then new output as it's written. `onWarning`
   * gets the server's warnings, such as a log that is on the cluster with no way to read it.
   */
  followLogs(id: string, job: string, onText: (text: string) => void, stream: "out" | "err" = "out",
             task?: number, onWarning?: (message: string) => void) {
    const t = task === undefined ? "" : `&task=${task}`;
    return this.sse(`/runs/${id}/jobs/${job}/logs/stream?stream=${stream}${t}`, {
      log: (d) => onText(d.text),
      warning: onWarning && ((d) => onWarning(d.message)),
    });
  }

  // code-server sessions on the cluster
  sessions() { return this.req<Session[]>("GET", "/sessions"); }
  startSession(s: SessionIn) { return this.req<Session>("POST", "/sessions", s); }
  session(id: string) { return this.req<Session>("GET", `/sessions/${id}`); }
  connectSession(id: string) { return this.req<{ url: string; password: string | null }>("POST", `/sessions/${id}/connect`); }
  stopSession(id: string) { return this.req<Session>("DELETE", `/sessions/${id}`); }
}

/** A pipeline key in a URL: a path keeps its slashes (the server matches them), the rest
 * of each part is encoded. */
function pipelinePath(pipeline: string): string {
  return pipeline.split("/").map(encodeURIComponent).join("/");
}
