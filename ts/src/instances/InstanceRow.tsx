/**
 * One instance: what it is, whether it is up, where it is, and how to stop it.
 */

import React, { useState } from 'react';

import { Button, ConfirmDialog, Spinner, Tag } from '../controls';
import type { Tone } from '../controls';
import { describeError } from '../util/errors';
import type { InstancesClient } from './client';
import type { InstanceLogs, InstanceState, InstanceView } from './types';

// Exhaustive `Record<InstanceState, …>` on purpose: a sixth state is a compile
// error here rather than a blank tag in the list.
const STATE_TONE: Record<InstanceState, Tone> = {
  starting: 'neutral',
  ready: 'ok',
  stalled: 'warn',
  exited: 'crit',
  // `warn` and not `crit`: `crit` is for `exited`, which is a proved outcome,
  // and this is the absence of one.
  unknown: 'warn',
};

// Operator-side phrases, not enum names — `stalled` already reads "Not ready".
// The value stays `unknown` everywhere else: the CLI, the JSON and MCP all
// print it, and only the browser relabels it.
const STATE_LABEL: Record<InstanceState, string> = {
  starting: 'Starting',
  ready: 'Ready',
  stalled: 'Not ready',
  exited: 'Exited',
  unknown: "Can't tell",
};

export interface InstanceRowProps {
  instance: InstanceView;
  /** Name of the instance this one targets, when it is a client. */
  targetName?: string;
  client: InstancesClient;
  /** A stop or a forget is in flight for this row. */
  stopping: boolean;
  onStop(instance: InstanceView): void;
  onForget(instance: InstanceView): void;
}

function LogTail({ client, id }: { client: InstancesClient; id: string }): React.ReactElement {
  const [logs, setLogs] = useState<InstanceLogs | null>(null);
  const [error, setError] = useState<string | null>(null);

  React.useEffect(() => {
    let live = true;
    client
      .logs(id, 80)
      .then((next) => live && setLogs(next))
      .catch((caught: unknown) => live && setError(describeError(caught, 'Could not load the log')));
    return () => {
      live = false;
    };
  }, [client, id]);

  if (error !== null) return <p className="le-instances__error" role="alert">{error}</p>;
  if (logs === null) return <Spinner label="Loading log" />;
  if (logs.lines.length === 0) {
    return <p className="le-instances__note">The log is empty — the process has written nothing yet.</p>;
  }
  return (
    <pre className="le-instances__log" tabIndex={0} aria-label={`Log for ${id}`}>
      {logs.truncated ? '…\n' : ''}
      {logs.lines.join('\n')}
    </pre>
  );
}

export function InstanceRow({
  instance,
  targetName,
  client,
  stopping,
  onStop,
  onForget,
}: InstanceRowProps): React.ReactElement {
  const [showLogs, setShowLogs] = useState(false);
  const [confirmingForget, setConfirmingForget] = useState(false);
  const exited = instance.state === 'exited';
  // What this row may offer is read off `instance.actions` and nothing else —
  // not `registration`, not `state`. The server decides; the row obeys.
  const canStop = instance.actions.includes('stop');
  const canForget = instance.actions.includes('forget');
  const logsId = `le-instance-logs-${instance.id}`;
  const labels = Object.entries(instance.labels);

  return (
    <li className="le-instances__row">
      <div className="le-instances__head">
        <Tag tone={STATE_TONE[instance.state]}>{STATE_LABEL[instance.state]}</Tag>
        <strong className="le-instances__name">{instance.name}</strong>
        <span className="le-instances__meta">
          {instance.project} · {instance.role} {instance.kind}
          {targetName !== undefined && ` → ${targetName}`}
        </span>
      </div>
      <div className="le-instances__detail">
        {exited ? (
          <span className="le-instances__meta">{instance.url}</span>
        ) : (
          <a href={instance.url} target="_blank" rel="noreferrer">
            {instance.url}
          </a>
        )}
        {labels.map(([key, value]) => (
          <span key={key} className="le-instances__label">
            {key}: {value}
          </span>
        ))}
      </div>
      {instance.last_error && (
        <p className="le-instances__error" role={exited ? 'alert' : undefined}>
          {instance.last_error}
        </p>
      )}
      {instance.state === 'stalled' && (
        <p className="le-instances__note">
          Running, but not answering {instance.health_path ?? 'on its port'} after{' '}
          {instance.ready_timeout_seconds}s. Check its log.
        </p>
      )}
      {instance.liveness_detail !== null && (
        <p className="le-instances__note">{instance.liveness_detail}</p>
      )}
      <div className="le-instances__actions">
        {instance.log_path !== null && (
          <Button
            variant="ghost"
            size="sm"
            aria-expanded={showLogs}
            aria-controls={logsId}
            consequence="Shows or hides the log below this row; the instance is not touched."
            onClick={() => setShowLogs((open) => !open)}
          >
            {showLogs ? 'Hide log' : 'Log'}
          </Button>
        )}
        {canStop && (
          <Button
            variant={exited ? 'ghost' : 'danger'}
            size="sm"
            disabled={stopping}
            aria-busy={stopping}
            consequence={
              exited
                ? 'Removes this finished instance from the list; its log file stays on disk.'
                : 'Stops the process and releases its port; the log file stays on disk.'
            }
            onClick={() => onStop(instance)}
          >
            {stopping ? 'Stopping…' : exited ? 'Dismiss' : 'Stop'}
          </Button>
        )}
        {canForget && (
          <Button
            variant="danger"
            size="sm"
            disabled={stopping}
            aria-busy={stopping}
            consequence="Asks before dropping the registry record; nothing is signalled yet."
            onClick={() => setConfirmingForget(true)}
          >
            {stopping ? 'Forgetting…' : 'Forget'}
          </Button>
        )}
        {!canStop && !canForget && instance.no_stop_reason !== null && (
          <span className="le-instances__meta">{instance.no_stop_reason}</span>
        )}
      </div>
      <ConfirmDialog
        open={confirmingForget}
        title={`Forget ${instance.name}?`}
        description={
          <>
            This removes the registry record only. Nothing is signalled, so if the process is
            still running it keeps port {instance.port} — find and stop it yourself.
          </>
        }
        confirmLabel="Forget record"
        confirmConsequence="Drops the registry record only; a process still running keeps its port until you stop it yourself."
        danger
        busy={stopping}
        onCancel={() => setConfirmingForget(false)}
        onConfirm={() => onForget(instance)}
      />
      {showLogs && (
        <div id={logsId}>
          <LogTail client={client} id={instance.id} />
        </div>
      )}
    </li>
  );
}
