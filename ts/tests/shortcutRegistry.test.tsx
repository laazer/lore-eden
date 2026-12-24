/**
 * The shortcut registry the palette row reads its hint from: spec R8.
 *
 * Criterion 8 is a criterion about WHERE a fact lives. A row that renders
 * `entry.shortcut` and a row that renders `useShortcutKeys(entry.id)` look
 * identical in a snapshot; they differ only when something rebinds. So the
 * assertions below are about the subscription — a `bind()` AFTER first render
 * must reach the already-rendered consumer — and about the field's absence from
 * `PaletteEntry`, which is what stops an author satisfying the row visually
 * while defeating the rebind (spec R-A3).
 *
 * The registry is built on `ts/src/observable/Observable.ts` (A2), so this file
 * also pins the one thing that choice buys: unsubscribing is the return value of
 * `observe`, not a function handed back to an `off()`.
 */

import { useState } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import {
  ShortcutRegistry,
  ShortcutRegistryProvider,
  useShortcutKeys,
  type PaletteEntry,
} from '../src/shell';

/** Renders one command's keys as text, so a rebind is visible as a string. */
function Hint({ commandId }: { commandId: string }) {
  const keys = useShortcutKeys(commandId);
  return <span data-testid={`hint-${commandId}`}>{keys === undefined ? '(none)' : keys.join('+')}</span>;
}

describe('ShortcutRegistry — the store itself', () => {
  it('reports no binding for a command nobody bound', () => {
    expect(new ShortcutRegistry().binding('nav:home')).toBeUndefined();
  });

  it('round-trips a binding', () => {
    const registry = new ShortcutRegistry();
    registry.bind('nav:home', ['G', 'H']);
    expect(registry.binding('nav:home')).toEqual(['G', 'H']);
  });

  it('replaces a binding rather than appending to it', () => {
    const registry = new ShortcutRegistry();
    registry.bind('nav:home', ['G', 'H']);
    registry.bind('nav:home', ['G', 'O']);
    expect(registry.binding('nav:home')).toEqual(['G', 'O']);
  });

  it('removes a binding on unbind, and unbinding an absent id is not an error', () => {
    const registry = new ShortcutRegistry();
    registry.bind('nav:home', ['G', 'H']);
    registry.unbind('nav:home');
    expect(registry.binding('nav:home')).toBeUndefined();
    expect(() => registry.unbind('nav:never')).not.toThrow();
  });

  it('keys bindings by the namespaced entry id, so two sources cannot share one by accident', () => {
    const registry = new ShortcutRegistry();
    registry.bind('nav:new', ['G', 'N']);
    registry.bind('run:new', ['R', 'N']);
    expect(registry.binding('nav:new')).toEqual(['G', 'N']);
    expect(registry.binding('run:new')).toEqual(['R', 'N']);
  });

  it('tells an observer which command changed, on bind and on unbind', () => {
    const registry = new ShortcutRegistry();
    const seen: string[] = [];
    registry.observe((commandId) => seen.push(commandId));
    registry.bind('nav:home', ['G', 'H']);
    registry.unbind('nav:home');
    expect(seen).toEqual(['nav:home', 'nav:home']);
  });

  it('unsubscribes through the function observe returned, not by handing the callback back', () => {
    const registry = new ShortcutRegistry();
    const seen: string[] = [];
    // An inline arrow is what callers actually pass; a registry that required
    // the same reference back could not unsubscribe one at all.
    const off = registry.observe((commandId) => seen.push(commandId));
    registry.bind('nav:home', ['G', 'H']);
    off();
    registry.bind('nav:home', ['G', 'O']);
    expect(seen).toEqual(['nav:home']);
  });
});

describe('useShortcutKeys — the subscription (R8)', () => {
  it('AC8.2 returns undefined and throws nothing with no provider above it', () => {
    expect(() => render(<Hint commandId="nav:home" />)).not.toThrow();
    expect(screen.getByTestId('hint-nav:home')).toHaveTextContent('(none)');
  });

  it('reads the binding that was already there at first render', () => {
    const registry = new ShortcutRegistry();
    registry.bind('nav:home', ['G', 'H']);
    render(
      <ShortcutRegistryProvider registry={registry}>
        <Hint commandId="nav:home" />
      </ShortcutRegistryProvider>,
    );
    expect(screen.getByTestId('hint-nav:home')).toHaveTextContent('G+H');
  });

  it('AC8.1 reflects a rebind that happens AFTER first render, with no second edit', () => {
    // The load-bearing half of criterion 8. A registry constructed pre-bound
    // and never rebound passes against an implementation that reads once and
    // caches (spec R-A3), so the bind below happens after mount.
    const registry = new ShortcutRegistry();
    registry.bind('nav:home', ['G', 'H']);
    render(
      <ShortcutRegistryProvider registry={registry}>
        <Hint commandId="nav:home" />
      </ShortcutRegistryProvider>,
    );
    expect(screen.getByTestId('hint-nav:home')).toHaveTextContent('G+H');

    act(() => {
      registry.bind('nav:home', ['G', 'O']);
    });
    expect(screen.getByTestId('hint-nav:home')).toHaveTextContent('G+O');
  });

  it('AC8.1 reflects an unbind after first render too', () => {
    const registry = new ShortcutRegistry();
    registry.bind('nav:home', ['G', 'H']);
    render(
      <ShortcutRegistryProvider registry={registry}>
        <Hint commandId="nav:home" />
      </ShortcutRegistryProvider>,
    );
    act(() => {
      registry.unbind('nav:home');
    });
    expect(screen.getByTestId('hint-nav:home')).toHaveTextContent('(none)');
  });

  it('leaves a consumer of another id alone when a binding changes', () => {
    const registry = new ShortcutRegistry();
    registry.bind('nav:home', ['G', 'H']);
    render(
      <ShortcutRegistryProvider registry={registry}>
        <Hint commandId="nav:home" />
        <Hint commandId="nav:library" />
      </ShortcutRegistryProvider>,
    );
    act(() => {
      registry.bind('nav:home', ['G', 'O']);
    });
    expect(screen.getByTestId('hint-nav:home')).toHaveTextContent('G+O');
    expect(screen.getByTestId('hint-nav:library')).toHaveTextContent('(none)');
  });

  it('picks up a binding for an id that had none when the consumer first rendered', () => {
    const registry = new ShortcutRegistry();
    render(
      <ShortcutRegistryProvider registry={registry}>
        <Hint commandId="nav:home" />
      </ShortcutRegistryProvider>,
    );
    expect(screen.getByTestId('hint-nav:home')).toHaveTextContent('(none)');
    act(() => {
      registry.bind('nav:home', ['G', 'H']);
    });
    expect(screen.getByTestId('hint-nav:home')).toHaveTextContent('G+H');
  });

  it('unsubscribes on unmount, asserted on the unsubscribe itself rather than on a React warning', () => {
    // React 19 no longer warns about a state update on an unmounted component,
    // so "no console error" would be green for nothing. The registry's own
    // unsubscribe is wrapped instead, and the assertion is that every
    // subscription the render opened was closed again.
    const registry = new ShortcutRegistry();
    const closed: boolean[] = [];
    const observe = registry.observe.bind(registry);
    registry.observe = (onChange) => {
      const at = closed.push(false) - 1;
      const off = observe(onChange);
      return () => {
        closed[at] = true;
        off();
      };
    };

    const { unmount } = render(
      <ShortcutRegistryProvider registry={registry}>
        <Hint commandId="nav:home" />
      </ShortcutRegistryProvider>,
    );
    expect(closed.length, 'useShortcutKeys never subscribed, so the rebind in AC8.1 cannot work')
      .toBeGreaterThan(0);
    unmount();
    expect(closed.every(Boolean)).toBe(true);
    expect(() => registry.bind('nav:home', ['G', 'H'])).not.toThrow();
  });

  it('follows the id when the consumer is re-rendered with a different one', () => {
    const registry = new ShortcutRegistry();
    registry.bind('nav:home', ['G', 'H']);
    registry.bind('nav:library', ['G', 'L']);
    function Switcher() {
      const [id, setId] = useState('nav:home');
      return (
        <>
          <button type="button" onClick={() => setId('nav:library')}>
            Switch
          </button>
          <Hint commandId={id} />
        </>
      );
    }
    render(
      <ShortcutRegistryProvider registry={registry}>
        <Switcher />
      </ShortcutRegistryProvider>,
    );
    expect(screen.getByTestId('hint-nav:home')).toHaveTextContent('G+H');
    fireEvent.click(screen.getByRole('button', { name: 'Switch' }));
    expect(screen.getByTestId('hint-nav:library')).toHaveTextContent('G+L');
  });
});

/**
 * A compile-time proof that `PaletteEntry` has no `shortcut` key.
 *
 * Expressed as a conditional type rather than as a `@ts-expect-error` on an
 * object literal, because the directive form has two states that look alike: it
 * errors as "unused" while the module does not exist yet, and errors again if
 * someone re-adds the field. This form has one meaning — `tsc --noEmit` fails
 * exactly when the field is back, optional or not.
 */
type HasNoShortcutKey<T> = 'shortcut' extends keyof T ? never : true;

describe('PaletteEntry carries no shortcut field (R8, AC8.3)', () => {
  it('has no `shortcut` key — its absence IS the enforcement of criterion 8', () => {
    // If PaletteEntry grows a `shortcut` field, HasNoShortcutKey resolves to
    // `never` and this assignment stops compiling. A row could then render a
    // hint from the entry and look right while a rebind changed nothing.
    const proof: HasNoShortcutKey<PaletteEntry> = true;
    expect(proof).toBe(true);

    // The fields criterion 8's replacement DOES carry, so the proof above is
    // not green over a type that lost everything.
    const ok: PaletteEntry = { id: 'nav:home', title: 'Home', groupId: 'go', run: () => {} };
    expect(Object.keys(ok).sort()).toEqual(['groupId', 'id', 'run', 'title']);
  });
});
