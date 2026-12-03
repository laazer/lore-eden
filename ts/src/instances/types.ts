/**
 * The wire shapes of `lore_eden.instances`' HTTP router.
 *
 * Mirrors `python/lore_eden/instances/models.py` and `templates.py`. The two
 * are kept in step by hand; `tests/instances.test.tsx` pins the fields the UI
 * reads so a rename on one side fails a test rather than rendering blanks.
 */

export type InstanceKind = 'server' | 'client';
export type InstanceRole = 'main' | 'branch';
export type InstanceState = 'starting' | 'ready' | 'stalled' | 'exited' | 'unknown';

/**
 * What the server says this caller may do with a row.
 *
 * Decided there and rendered here. The field it replaced — `managed: boolean` —
 * was a permission flag in a world-readable JSON record, and a client that
 * decided from one reproduced that defect a layer up. Reading a log is not in
 * here: `log_path !== null` is data, not permission.
 */
export type InstanceAction = 'stop' | 'forget';

/** Who wrote the record. Provenance, never read to decide what may be done. */
export type RegistrationSource = 'launcher' | 'self';

export interface InstanceView {
  id: string;
  project: string;
  name: string;
  kind: InstanceKind;
  role: InstanceRole;
  template: string | null;
  pid: number;
  registration: RegistrationSource;
  /** What this caller may do. The row renders exactly these and nothing else. */
  actions: InstanceAction[];
  /** Why there is no Stop, when there is not. */
  no_stop_reason: string | null;
  /**
   * Why liveness could not be proved, set only for the `unknown` state.
   *
   * Never `last_error`, which means why the instance *failed*: a probe that
   * cannot answer is not a failure of the instance, and may well be running.
   */
  liveness_detail: string | null;
  host: string;
  port: number;
  url: string;
  health_path: string | null;
  ready_timeout_seconds: number;
  cwd: string | null;
  log_path: string | null;
  data_dir: string | null;
  target_instance_id: string | null;
  labels: Record<string, string>;
  started_at: string;
  ready_at: string | null;
  exit_code: number | null;
  last_error: string | null;
  state: InstanceState;
}

export interface UnreadableRecord {
  path: string;
  error: string;
}

export interface InstanceListing {
  instances: InstanceView[];
  unreadable: UnreadableRecord[];
}

export interface TemplateParam {
  key: string;
  label: string;
  description: string;
  required: boolean;
  default: string | null;
  choices: string[] | null;
}

export interface TemplateInfo {
  name: string;
  kind: InstanceKind;
  description: string;
  params: TemplateParam[];
}

export interface LaunchRequest {
  template: string;
  name?: string;
  params: Record<string, string>;
}

export interface InstanceHealth {
  ok: boolean;
  latency_ms: number;
  error: string;
  status_code: number | null;
}

export interface InstanceLogs {
  path: string | null;
  lines: string[];
  truncated: boolean;
}
