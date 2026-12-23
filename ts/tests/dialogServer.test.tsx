// @vitest-environment node
/**
 * `Dialog` under a server render — R10's 10b.
 *
 * `createPortal` touches `document`, and `hashRouteServer.test.tsx` proves this
 * kit is rendered on a server somewhere, so the shell has to survive having no
 * DOM at all. The guard is one `useEffect`-set boolean: render `null` until
 * mounted rather than reaching for `document.body` during render. Forgetting it
 * fails here rather than in production.
 *
 * Two assertions, because one of them alone is satisfiable by the wrong thing:
 * a component that throws nothing because it renders nothing on the client
 * either would pass "does not throw", and `dialog.test.tsx` is what says the
 * client render does emit the markup.
 */

import { renderToString } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { Dialog } from '../src/controls/Dialog';

describe('Dialog on the server (R10)', () => {
  it('control: there is no DOM in this environment', () => {
    // Without this the two cases below are green in jsdom, where the portal
    // works and nothing is being tested.
    expect(typeof document).toBe('undefined');
  });

  it('renders an open dialog without throwing and emits no dialog markup (10b)', () => {
    const html = renderToString(
      <Dialog open title="Withdraw this learning" onDismiss={() => undefined}>
        <p>It leaves every future briefing.</p>
      </Dialog>,
    );
    expect(html).not.toContain('role="dialog"');
    expect(html).not.toContain('le-dialog');
    expect(html).toBe('');
  });

  it('renders a closed dialog as nothing too (10b)', () => {
    expect(
      renderToString(
        <Dialog open={false} title="Withdraw this learning" onDismiss={() => undefined} />,
      ),
    ).toBe('');
  });
});
