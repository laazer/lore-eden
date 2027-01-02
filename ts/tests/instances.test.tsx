/**
 * The instances panel, including the row a probe could not answer for.
 *
 * AC4, AC5, AC6, AC7, AC9; spec R8.
 *
 * `instance()` pins the fields the UI reads, so a rename on one side fails a
 * test rather than rendering blanks. It drops `managed` and carries
 * `actions` / `no_stop_reason` / `liveness_detail` / `registration`, because
 * what a row may offer is decided by the server: `managed: boolean` was a
 * permission flag in a world-readable JSON record, and a client that decided
 * from it reproduced that defect one layer up.
 */

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  createInstancesClient,
  InstancesApiError,
  InstancesPanel,
  LaunchForm,
} from '../src/instances';
import type { InstancesClient, InstanceListing, InstanceView, TemplateInfo } from '../src/instances';
import { clearToasts } from '../src/controls/toastStore';

// The panel now reports its action failures as toasts, and the toast queue is
// deliberately a module rather than a React tree — so it outlives `cleanup()`.
// Without this, one test's failure toast is still mounted for the next one,
// and every `queryByRole('alert')` and `name: 'Dismiss'` assertion below reads
// it as the panel's own.
beforeEach(() => {
  clearToasts();
});

/**
 * The alerts the PANEL itself raises, which is what every case below asks about.
 *
 * `ToastHost` pre-mounts two empty severity live regions from its very first
 * render (lor-what-new-133 AC1 40864a8b02e8) and the panel mounts a host by
 * default, so a document-scoped `role="alert"` query now matches the assertive
 * region in every tree this file renders — whether or not anything was
 * reported. That made three assertions here false: one `findByRole('alert')`
 * that began matching two elements, and two `queryByRole('alert')` prohibitions
 * that began matching the empty region.
 *
 * Narrowed rather than deleted (AC9 9cd40fb0e5c6): each still asserts what it
 * was written to assert — whether the PANEL reported a failure. The regions are
 * excluded by where they live and not by being empty, because an empty panel
 * banner would otherwise read as the region and the prohibitions would stop
 * distinguishing the two. A toast's own text is still reachable through the
 * region, which is why the launch-failure case below is unchanged.
 */
const panelAlerts = (): HTMLElement[] =>
  screen.queryAllByRole('alert').filter((node) => node.closest('.le-toast-host') === null);

const instance = (overrides: Partial<InstanceView> = {}): InstanceView => ({
  id: 'demo-api-abc123',
  project: 'demo',
  name: 'api',
  kind: 'server',
  role: 'branch',
  template: 'api',
  pid: 42,
  registration: 'launcher',
  actions: ['stop'],
  no_stop_reason: null,
  liveness_detail: null,
  host: '127.0.0.1',
  port: 8101,
  url: 'http://127.0.0.1:8101',
  health_path: '/health',
  ready_timeout_seconds: 120,
  cwd: '/w',
  log_path: '/r/logs/demo-api-abc123.log',
  data_dir: '/r/data/demo-api-abc123',
  target_instance_id: null,
  labels: { branch: 'feat-x' },
  started_at: '2026-09-26T00:00:00Z',
  ready_at: '2026-09-26T00:00:05Z',
  exit_code: null,
  last_error: null,
  state: 'ready',
  ...overrides,
});

/** A row the probe could not answer for: no Stop, Forget instead, and a reason. */
const unprovable = (overrides: Partial<InstanceView> = {}): InstanceView =>
  instance({
    state: 'unknown',
    actions: ['forget'],
    no_stop_reason: "Can't tell whether it is still the same process",
    liveness_detail:
      'Was launched as pid 461; this host cannot prove that pid is still the same process ' +
      '(no /proc, and `ps` is unavailable). Nothing has been signalled.',
    ...overrides,
  });

const TEMPLATES: TemplateInfo[] = [
  {
    name: 'server',
    kind: 'server',
    description: 'A branch server',
    params: [
      {
        key: 'worktree',
        label: 'Worktree',
        description: '',
        required: true,
        default: null,
        choices: ['/w/main', '/w/feat-x'],
      },
      { key: 'note', label: 'Note', description: '', required: false, default: null, choices: null },
    ],
  },
];

function fakeClient(listing: InstanceListing, overrides: Partial<InstancesClient> = {}): InstancesClient {
  return {
    list: vi.fn().mockResolvedValue(listing),
    templates: vi.fn().mockResolvedValue(TEMPLATES),
    launch: vi.fn().mockResolvedValue(instance()),
    get: vi.fn(),
    health: vi.fn(),
    logs: vi.fn().mockResolvedValue({ path: '/x', lines: ['booted'], truncated: false }),
    stop: vi.fn().mockResolvedValue(undefined),
    forget: vi.fn().mockResolvedValue(undefined),
    ...overrides,
  };
}

describe('createInstancesClient', () => {
  it('turns a failure into an error carrying the server detail', async () => {
    const fetchImpl = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: 'Worktree is required' }), { status: 422 }),
    );
    const client = createInstancesClient('/api/instances/', fetchImpl);
    const error = await client.launch({ template: 'server', params: {} }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(InstancesApiError);
    expect((error as InstancesApiError).status).toBe(422);
    expect((error as InstancesApiError).message).toBe('Worktree is required');
    expect(fetchImpl).toHaveBeenCalledWith('/api/instances', expect.objectContaining({ method: 'POST' }));
  });

  it('encodes an id before putting it in the path', async () => {
    const fetchImpl = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    await createInstancesClient('/api/instances', fetchImpl).stop('a/b');
    expect(fetchImpl.mock.calls[0][0]).toBe('/api/instances/a%2Fb');
  });

  it('posts a forget to its own path, and encodes the id there too', async () => {
    // R6.5. A POST and not a DELETE: the existing DELETE stops the process,
    // and the two must not be reachable by the same request with a flag.
    const fetchImpl = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    await createInstancesClient('/api/instances', fetchImpl).forget('a/b');
    expect(fetchImpl.mock.calls[0][0]).toBe('/api/instances/a%2Fb/forget');
    expect(fetchImpl.mock.calls[0][1]).toMatchObject({ method: 'POST' });
  });
});

describe('InstancesPanel', () => {
  it('shows a skeleton, not the empty state, before the first load', () => {
    const client = fakeClient({ instances: [], unreadable: [] }, { list: vi.fn(() => new Promise<InstanceListing>(() => {})) });
    render(<InstancesPanel client={client} />);
    expect(screen.getByLabelText('Loading instances')).toBeInTheDocument();
    expect(screen.queryByText(/Nothing is running/)).not.toBeInTheDocument();
  });

  it('says how to get an instance when there are none', async () => {
    render(<InstancesPanel client={fakeClient({ instances: [], unreadable: [] })} />);
    expect(await screen.findByText(/Nothing is running/)).toBeInTheDocument();
  });

  it('reports a failed load instead of claiming nothing is running', async () => {
    const client = fakeClient({ instances: [], unreadable: [] }, {
      list: vi.fn().mockRejectedValue(new Error('connection refused')),
    });
    render(<InstancesPanel client={client} />);
    await waitFor(() => expect(panelAlerts(), 'the panel raised no alert of its own').toHaveLength(1));
    expect(panelAlerts()[0]).toHaveTextContent('connection refused');
    expect(screen.queryByText(/Nothing is running/)).not.toBeInTheDocument();
  });

  it('shows an exited instance with its error, and offers dismiss rather than stop', async () => {
    const crashed = instance({ state: 'exited', last_error: 'exited with code 3', exit_code: 3 });
    render(<InstancesPanel client={fakeClient({ instances: [crashed], unreadable: [] })} />);
    expect(await screen.findByText('exited with code 3')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Dismiss' })).toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });

  it('does not offer to stop an instance the server offered no action for', async () => {
    // AC9. The row says why, in the slot "Not managed here" used to occupy,
    // and the words come from the server rather than from a branch here.
    const main = instance({
      id: 'demo-main',
      name: 'main',
      role: 'main',
      registration: 'self',
      actions: [],
      no_stop_reason: 'It registered itself; stop it where it was started',
    });
    render(<InstancesPanel client={fakeClient({ instances: [main], unreadable: [] })} />);
    expect(
      await screen.findByText('It registered itself; stop it where it was started'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument();
  });

  it('obeys the server even when the state would suggest otherwise', async () => {
    // The row reads `instance.actions` and nothing else — not `registration`,
    // not `state`. A `ready` row the server offered no stop for gets none,
    // which is how a view-only manager reaches the operator.
    const readOnly = instance({
      state: 'ready',
      registration: 'launcher',
      actions: [],
      no_stop_reason: 'This view cannot stop instances.',
    });
    render(<InstancesPanel client={fakeClient({ instances: [readOnly], unreadable: [] })} />);
    expect(await screen.findByText('This view cannot stop instances.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Forget' })).not.toBeInTheDocument();
  });

  it('disables stop while it is in flight, so it cannot fire twice', async () => {
    let finish: () => void = () => {};
    const stop = vi.fn(() => new Promise<void>((resolve) => (finish = resolve)));
    render(<InstancesPanel client={fakeClient({ instances: [instance()], unreadable: [] }, { stop })} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Stop' }));
    const busy = await screen.findByRole('button', { name: 'Stopping…' });
    expect(busy).toBeDisabled();
    fireEvent.click(busy);
    expect(stop).toHaveBeenCalledTimes(1);
    await act(async () => finish());
  });

  it('refuses to launch until required parameters are filled, then sends only what was set', async () => {
    const client = fakeClient({ instances: [], unreadable: [] });
    render(<InstancesPanel client={client} />);
    const form = await screen.findByRole('form', { name: 'Launch an instance' });
    const launch = within(form).getByRole('button', { name: 'Launch' });
    expect(launch).toBeDisabled();
    fireEvent.change(within(form).getByLabelText('Worktree (required)'), { target: { value: '/w/feat-x' } });
    fireEvent.click(launch);
    await waitFor(() =>
      expect(client.launch).toHaveBeenCalledWith({
        template: 'server',
        name: undefined,
        params: { worktree: '/w/feat-x' },
      }),
    );
  });

  it('reports a launch failure as a toast and hands it to the host', async () => {
    // D12: a launch that did not happen is an event, so it is a toast — the
    // title names the action and the scrubbed detail carries the server's own
    // sentence. `onError` is called beside it, not instead of it.
    const onError = vi.fn();
    const client = fakeClient({ instances: [], unreadable: [] }, {
      launch: vi.fn().mockRejectedValue(new InstancesApiError(503, 'no free port')),
    });
    render(<InstancesPanel client={client} onError={onError} />);
    const form = await screen.findByRole('form', { name: 'Launch an instance' });
    fireEvent.change(within(form).getByLabelText('Worktree (required)'), { target: { value: '/w/main' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Launch' }));
    const toast = await screen.findByRole('alert');
    expect(toast).toHaveTextContent('Launch failed');
    expect(toast).toHaveTextContent('no free port');
    expect(onError).toHaveBeenCalledWith('Launch failed', expect.any(InstancesApiError));
  });

  it('names the server a client points at', async () => {
    const server = instance();
    const client = instance({ id: 'demo-ui-1', name: 'ui', kind: 'client', target_instance_id: server.id });
    render(<InstancesPanel client={fakeClient({ instances: [server, client], unreadable: [] })} />);
    expect(await screen.findByText(/branch client → api/)).toBeInTheDocument();
  });

  it('opens the log from a keyboard-reachable toggle', async () => {
    render(<InstancesPanel client={fakeClient({ instances: [instance()], unreadable: [] })} />);
    const toggle = await screen.findByRole('button', { name: 'Log' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(toggle);
    expect(await screen.findByLabelText('Log for demo-api-abc123')).toHaveTextContent('booted');
    expect(screen.getByRole('button', { name: 'Hide log' })).toHaveAttribute('aria-expanded', 'true');
  });
});

// -- AC4: the unknown row ---------------------------------------------------

describe('a row whose liveness could not be proved', () => {
  it('is tagged in operator words rather than with the enum name', async () => {
    // R8.2.1, following `stalled` → "Not ready". The enum value stays
    // `unknown` everywhere else — the CLI, the JSON and MCP all print it — and
    // only the browser relabels it.
    render(<InstancesPanel client={fakeClient({ instances: [unprovable()], unreadable: [] })} />);
    expect(await screen.findByText("Can't tell")).toBeInTheDocument();
    expect(screen.queryByText('Unknown')).not.toBeInTheDocument();
  });

  it('says which probe could not answer, beneath the tag', async () => {
    // AC4. A row that says "Can't tell" and nothing more is a dead end the
    // operator cannot act on, so the sentence names the pid and the probe.
    render(<InstancesPanel client={fakeClient({ instances: [unprovable()], unreadable: [] })} />);
    const note = await screen.findByText(/Was launched as pid 461/);
    expect(note).toHaveTextContent('this host cannot prove that pid is still the same process');
    expect(note).toHaveTextContent('Nothing has been signalled.');
  });

  it('puts that reason in the note slot and not in the error slot', async () => {
    // `last_error` means why the instance *failed*. A probe that cannot answer
    // is not a failure of the instance, and conflating the two gives the row
    // an error banner for something that may be running fine.
    render(<InstancesPanel client={fakeClient({ instances: [unprovable()], unreadable: [] })} />);
    await screen.findByText(/Was launched as pid 461/);
    expect(panelAlerts(), 'an unanswerable probe was reported as a failure').toEqual([]);
  });

  it('keeps the stalled note independent of it', async () => {
    const both = unprovable({ state: 'stalled', ready_at: null, actions: ['stop'] });
    render(<InstancesPanel client={fakeClient({ instances: [both], unreadable: [] })} />);
    expect(await screen.findByText(/Running, but not answering/)).toBeInTheDocument();
    expect(screen.getByText(/Was launched as pid 461/)).toBeInTheDocument();
  });

  it('shows no note at all when there is nothing to say', async () => {
    render(<InstancesPanel client={fakeClient({ instances: [instance()], unreadable: [] })} />);
    await screen.findByText('Ready');
    expect(screen.queryByText(/Was launched as pid/)).not.toBeInTheDocument();
  });

  // -- AC5: no Stop, and an escape hatch in its place --

  it('offers no Stop, and Forget in that slot instead', async () => {
    render(<InstancesPanel client={fakeClient({ instances: [unprovable()], unreadable: [] })} />);
    expect(await screen.findByRole('button', { name: 'Forget' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Dismiss' })).not.toBeInTheDocument();
  });

  it('asks before forgetting, and says what forgetting costs', async () => {
    // R8.2.4. The honest cost, in the dialog's own words, naming the port: the
    // process may still be running and will keep it.
    render(<InstancesPanel client={fakeClient({ instances: [unprovable()], unreadable: [] })} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Forget' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Forget api?')).toBeInTheDocument();
    expect(dialog).toHaveTextContent('This removes the registry record only.');
    expect(dialog).toHaveTextContent('it keeps port 8101');
    expect(within(dialog).getByRole('button', { name: 'Forget record' })).toBeInTheDocument();
  });

  it('asks for no reason, because there is no judgement to record', async () => {
    render(<InstancesPanel client={fakeClient({ instances: [unprovable()], unreadable: [] })} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Forget' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).queryByRole('textbox')).not.toBeInTheDocument();
  });

  it('forgets nothing until the dialog is confirmed', async () => {
    const client = fakeClient({ instances: [unprovable()], unreadable: [] });
    render(<InstancesPanel client={client} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Forget' }));
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(client.forget).not.toHaveBeenCalled();
  });

  it('forgets the record once, by its id, on confirm', async () => {
    const client = fakeClient({ instances: [unprovable()], unreadable: [] });
    render(<InstancesPanel client={client} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Forget' }));
    fireEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Forget record' }),
    );
    await waitFor(() => expect(client.forget).toHaveBeenCalledWith('demo-api-abc123'));
    expect(client.forget).toHaveBeenCalledTimes(1);
    expect(client.stop).not.toHaveBeenCalled();
  });
});

// -- AC6: in flight, and where the keyboard goes ---------------------------

describe('a forget in flight', () => {
  it('cannot be fired twice', async () => {
    // R8.3.1. The id joins the same in-flight set `stop` uses, so a second
    // press — of the row button or of the dialog's confirm — does nothing.
    let finish: () => void = () => {};
    const forget = vi.fn(() => new Promise<void>((resolve) => (finish = resolve)));
    render(<InstancesPanel client={fakeClient({ instances: [unprovable()], unreadable: [] }, { forget })} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Forget' }));
    fireEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Forget record' }),
    );
    const busy = await screen.findByRole('button', { name: 'Forgetting…' });
    fireEvent.click(busy);
    expect(forget).toHaveBeenCalledTimes(1);
    await act(async () => finish());
  });

  it('disables the row button and marks it busy', async () => {
    let finish: () => void = () => {};
    const forget = vi.fn(() => new Promise<void>((resolve) => (finish = resolve)));
    render(<InstancesPanel client={fakeClient({ instances: [unprovable()], unreadable: [] }, { forget })} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Forget' }));
    fireEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Forget record' }),
    );
    const busy = await screen.findByRole('button', { name: 'Forgetting…' });
    expect(busy).toBeDisabled();
    expect(busy).toHaveAttribute('aria-busy', 'true');
    await act(async () => finish());
  });

  it('never closes silently on a failure', async () => {
    // R8.3.3. The failure is a toast now (D12), and it is still a live region
    // titled for the action that failed. A dialog that just vanished would
    // leave the operator believing the record was cleared.
    const onError = vi.fn();
    const client = fakeClient({ instances: [unprovable()], unreadable: [] }, {
      forget: vi.fn().mockRejectedValue(new InstancesApiError(500, 'disk is read-only')),
    });
    render(<InstancesPanel client={client} onError={onError} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Forget' }));
    fireEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Forget record' }),
    );
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Could not forget api');
    expect(alert).toHaveTextContent('disk is read-only');
    expect(onError).toHaveBeenCalledWith('Could not forget api', expect.any(InstancesApiError));
  });

  it('leaves the row in place when it failed', async () => {
    const client = fakeClient({ instances: [unprovable()], unreadable: [] }, {
      forget: vi.fn().mockRejectedValue(new InstancesApiError(500, 'disk is read-only')),
    });
    render(<InstancesPanel client={client} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Forget' }));
    fireEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Forget record' }),
    );
    await screen.findByRole('alert');
    expect(screen.getByRole('button', { name: 'Forget' })).toBeInTheDocument();
  });

  it('does not disable the other rows while one is being forgotten', async () => {
    // R8.3.1 says the id joins the in-flight set. A *boolean* — `forgetting`,
    // or the dialog's own `busy` lifted to the panel — satisfies every other
    // test in this file, because every other test renders one row. With two
    // unprovable rows it freezes the second one for as long as the first write
    // takes, and the live registry's unclearable rows arrive in batches: five
    // of its nine records are leftovers.
    let finish: () => void = () => {};
    const forget = vi.fn(() => new Promise<void>((resolve) => (finish = resolve)));
    const rows = [unprovable(), unprovable({ id: 'demo-web-def456', name: 'web', port: 8102 })];
    render(<InstancesPanel client={fakeClient({ instances: rows, unreadable: [] }, { forget })} />);
    const buttons = await screen.findAllByRole('button', { name: 'Forget' });
    expect(buttons).toHaveLength(2);
    fireEvent.click(buttons[0]);
    fireEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Forget record' }),
    );
    await screen.findByRole('button', { name: 'Forgetting…' });

    const others = screen.getAllByRole('button', { name: 'Forget' });
    expect(others).toHaveLength(1);
    expect(others[0]).toBeEnabled();
    await act(async () => finish());
    expect(forget).toHaveBeenCalledTimes(1);
    expect(forget).toHaveBeenCalledWith('demo-api-abc123');
  });

  it('cannot be escaped or clicked away mid-write', async () => {
    // R8.3.2's other half: `ConfirmDialog`'s `busy` stops Escape and the
    // backdrop as well as the buttons. A dialog dismissed while the POST is in
    // flight tells the operator nothing happened, and the record is gone a
    // moment later — or is not, and they never learn which.
    let finish: () => void = () => {};
    const forget = vi.fn(() => new Promise<void>((resolve) => (finish = resolve)));
    render(<InstancesPanel client={fakeClient({ instances: [unprovable()], unreadable: [] }, { forget })} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Forget' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Forget record' }));
    await screen.findByRole('button', { name: 'Forgetting…' });

    fireEvent.keyDown(document, { key: 'Escape' });
    const backdrop = document.querySelector('.le-dialog-backdrop');
    expect(backdrop).not.toBeNull();
    fireEvent.click(backdrop as Element);

    expect(screen.getByRole('dialog')).toBeInTheDocument();
    await act(async () => finish());
    expect(forget).toHaveBeenCalledTimes(1);
  });

  it('does not move focus to Refresh when the row is still there', async () => {
    // The falsifying half of the two focus tests below. R8.3.4 moves focus
    // only when the refreshed listing no longer contains that id; a move made
    // wherever the write settles takes the keyboard away from an operator who
    // is still looking at a dialog that just failed.
    const client = fakeClient({ instances: [unprovable()], unreadable: [] }, {
      forget: vi.fn().mockRejectedValue(new InstancesApiError(500, 'disk is read-only')),
    });
    render(<InstancesPanel client={client} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Forget' }));
    fireEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Forget record' }),
    );
    await screen.findByRole('alert');

    expect(document.activeElement).not.toBe(screen.getByRole('button', { name: 'Refresh' }));
  });

  it('moves focus to Refresh once the row it was on is gone', async () => {
    // R8.3.4. `ConfirmDialog` returns focus to its opener, and the opener has
    // just unmounted with the row — so focus would land on `<body>` and the
    // keyboard would be dropped mid-task.
    const listings = [
      { instances: [unprovable()], unreadable: [] },
      { instances: [], unreadable: [] },
    ];
    const client = fakeClient(listings[0], {
      list: vi.fn().mockImplementation(() => Promise.resolve(listings.shift() ?? { instances: [], unreadable: [] })),
    });
    render(<InstancesPanel client={client} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Forget' }));
    fireEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Forget record' }),
    );
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Forget' })).not.toBeInTheDocument());
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Refresh' })),
    );
  });

  it('moves focus to Refresh when a stop removes a row too', async () => {
    // The same hole the existing Stop/Dismiss already had: today focus falls
    // to `<body>`. One rule fixes both, so both are tested.
    const listings = [
      { instances: [instance()], unreadable: [] },
      { instances: [], unreadable: [] },
    ];
    const client = fakeClient(listings[0], {
      list: vi.fn().mockImplementation(() => Promise.resolve(listings.shift() ?? { instances: [], unreadable: [] })),
    });
    render(<InstancesPanel client={client} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Stop' }));
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument());
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Refresh' })),
    );
  });
});

// -- AC7: unknown is a row state, never a panel state ---------------------

describe('an unprovable row is not a panel failure', () => {
  it('leaves the panel error empty and the row readable', async () => {
    // R8.4.2. A probe that cannot answer is not a listing failure. The row is
    // present, the tag is there, and there is no error banner.
    render(<InstancesPanel client={fakeClient({ instances: [unprovable()], unreadable: [] })} />);
    expect(await screen.findByText("Can't tell")).toBeInTheDocument();
    expect(screen.queryByText(/Could not load instances/)).not.toBeInTheDocument();
    expect(panelAlerts(), 'an unprovable row raised a panel-level alert').toEqual([]);
  });

  it('is not mistaken for an empty list', async () => {
    render(<InstancesPanel client={fakeClient({ instances: [unprovable()], unreadable: [] })} />);
    expect(await screen.findByText('api')).toBeInTheDocument();
    expect(screen.queryByText(/Nothing is running/)).not.toBeInTheDocument();
  });

  it('still shows the instance URL, because the record still says where it was', async () => {
    render(<InstancesPanel client={fakeClient({ instances: [unprovable()], unreadable: [] })} />);
    await screen.findByText("Can't tell");
    expect(screen.getByText('http://127.0.0.1:8101')).toBeInTheDocument();
  });
});

describe('the poll cadence', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  const countCalls = async (view: InstanceView, advanceMs: number): Promise<number> => {
    const client = fakeClient({ instances: [view], unreadable: [] });
    render(<InstancesPanel client={client} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    const before = (client.list as ReturnType<typeof vi.fn>).mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(advanceMs);
    });
    return (client.list as ReturnType<typeof vi.fn>).mock.calls.length - before;
  };

  it('keeps the idle cadence for a listing whose only unsettled row is unprovable', async () => {
    // R8.4.3. The fast cadence exists to catch a transition the poll itself
    // causes; re-asking an unanswerable probe every 1.5s forever changes
    // nothing and costs a probe per row. The 5s poll re-asks it.
    const polls = await countCalls(unprovable(), 4000);
    expect(polls).toBe(0);
  });

  it('re-probes it on the idle interval rather than never', async () => {
    const polls = await countCalls(unprovable(), 5100);
    expect(polls).toBeGreaterThanOrEqual(1);
  });

  it('still takes the fast cadence while anything is starting', async () => {
    // The branch the change must not disturb.
    const polls = await countCalls(instance({ state: 'starting', ready_at: null }), 1600);
    expect(polls).toBeGreaterThanOrEqual(1);
  });
});

describe('a row that goes away on its own', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('does not take the keyboard when the poll drops a row nobody acted on', async () => {
    // The focus move is keyed on the id this operator just cleared, not on
    // "the list got shorter". An instance exiting and being dismissed by
    // another window — or by the agent over MCP — must not pull focus out of
    // whatever is being typed here, every five seconds.
    const listings = [
      { instances: [instance(), instance({ id: 'demo-web-def456', name: 'web', port: 8102 })], unreadable: [] },
      { instances: [instance()], unreadable: [] },
    ];
    const client = fakeClient(listings[0], {
      list: vi.fn().mockImplementation(() => Promise.resolve(listings.shift() ?? { instances: [instance()], unreadable: [] })),
    });
    render(<InstancesPanel client={client} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    const typed = screen.getByLabelText('Worktree (required)');
    typed.focus();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5100);
    });

    expect(screen.queryByText('web')).not.toBeInTheDocument();
    expect(document.activeElement).toBe(typed);
  });
});

describe('LaunchForm', () => {
  it('keeps what was typed when the host hands it a fresh templates list', () => {
    // The panel re-fetches templates as it polls; every fetch is a new array
    // of new objects. Typed values must survive that, not reset to defaults.
    const onLaunch = vi.fn();
    const { rerender } = render(<LaunchForm templates={TEMPLATES} launching={false} onLaunch={onLaunch} />);
    fireEvent.change(screen.getByLabelText('Worktree (required)'), { target: { value: '/w/feat-x' } });
    rerender(<LaunchForm templates={structuredClone(TEMPLATES)} launching={false} onLaunch={onLaunch} />);
    expect(screen.getByLabelText('Worktree (required)')).toHaveValue('/w/feat-x');
    fireEvent.click(screen.getByRole('button', { name: 'Launch' }));
    expect(onLaunch).toHaveBeenCalledWith({ template: 'server', name: undefined, params: { worktree: '/w/feat-x' } });
  });
});
