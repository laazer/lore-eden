/**
 * Adversarial cover for the shortcut registry — stage `test-break`.
 *
 * `shortcutRegistry.test.tsx` proves R8: a binding round-trips, an observer is
 * told what changed, a rebind after mount reaches an already-rendered consumer,
 * and `PaletteEntry` carries no `shortcut` field. This file attacks the store
 * underneath those: the observer that throws, the observer that binds, the
 * caller that keeps a reference to the array it handed over, the provider whose
 * registry prop is swapped, and the two registries that must not be one.
 *
 * The registry is the part of this ticket another ticket replaces —
 * lor-what-new-62 claims a richer one (spec A2) — so the properties worth
 * pinning are the ones its replacement would also have to hold, not the shape
 * of this implementation.
 */

import { useState } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { ShortcutRegistry, ShortcutRegistryProvider, useShortcutKeys } from '../src/shell';
import { OverlayHost, entry, openFromButton, source } from './paletteFixture';

/** Renders one command's keys as text, so a rebind is visible as a string. */
function Hint({ commandId }: { commandId: string }) {
  const keys = useShortcutKeys(commandId);
  return <span data-testid={`hint-${commandId}`}>{keys === undefined ? '(none)' : keys.join('+')}</span>;
}

describe('ShortcutRegistry — the store under pressure', () => {
  it('does not alias the array the caller handed it', () => {
    // A host builds its bindings from configuration and may well reuse the
    // array it passed. A registry that keeps the reference changes what every
    // subscribed row renders with no bind() and no notification, so the rows
    // and the store disagree until something else re-renders them.
    const registry = new ShortcutRegistry();
    const keys = ['G', 'H'];
    registry.bind('nav:home', keys);
    keys.push('X');
    expect(registry.binding('nav:home')).toEqual(['G', 'H']);
  });

  it('does not hand out an array a consumer can mutate into another consumer’s view', () => {
    // The same defect from the other end: two rows reading one binding must
    // not be able to edit each other's.
    const registry = new ShortcutRegistry();
    registry.bind('nav:home', ['G', 'H']);
    const first = registry.binding('nav:home') as string[];
    try {
      first.push('X');
    } catch {
      // A frozen array is a perfectly good answer; what matters is the view
      // the next reader gets.
      /* silent-ok: the assertion below is the one that decides this */
    }
    expect(registry.binding('nav:home')).toEqual(['G', 'H']);
  });

  it('accepts an empty token list and reports it as a binding, stably', () => {
    // `bind(id, [])` is what a host does when it clears a shortcut without
    // meaning to unbind it. Whatever it means, it must mean the same thing on
    // every read — an implementation storing `[]` and reading it back as
    // undefined makes the row flicker between a hint and none on re-render.
    const registry = new ShortcutRegistry();
    registry.bind('nav:home', []);
    const reads = Array.from({ length: 5 }, () => registry.binding('nav:home'));
    expect(new Set(reads.map((read) => JSON.stringify(read ?? null))).size).toBe(1);
  });

  it('keeps every other observer when one of them throws', () => {
    // Observers are host callbacks. One that throws must not silence the rows'
    // own subscriptions — which is what a bare `for (const o of observers)
    // o(id)` does to everything registered after it.
    const registry = new ShortcutRegistry();
    const after: string[] = [];
    registry.observe(() => {
      throw new Error('host observer blew up');
    });
    registry.observe((commandId) => after.push(commandId));

    try {
      registry.bind('nav:home', ['G', 'H']);
    } catch {
      // Propagating the host's error is acceptable; losing the other
      // observer's notification is not.
      /* silent-ok: the assertion below is the one that decides this */
    }
    expect(after, 'an observer registered after a throwing one was never told').toEqual(['nav:home']);
    expect(registry.binding('nav:home')).toEqual(['G', 'H']);
  });

  it('terminates when an observer binds another command from inside the notification', () => {
    // Re-entrancy: a host that mirrors one binding onto another writes exactly
    // this. The store must not notify its way into a stack overflow, and must
    // not drop the write.
    const registry = new ShortcutRegistry();
    const seen: string[] = [];
    registry.observe((commandId) => {
      seen.push(commandId);
      if (commandId === 'nav:home' && registry.binding('nav:mirror') === undefined) {
        registry.bind('nav:mirror', ['G', 'M']);
      }
    });
    registry.bind('nav:home', ['G', 'H']);
    expect(seen).toEqual(['nav:home', 'nav:mirror']);
    expect(registry.binding('nav:mirror')).toEqual(['G', 'M']);
  });

  it('unsubscribes idempotently, and unsubscribing one observer leaves the rest', () => {
    const registry = new ShortcutRegistry();
    const kept: string[] = [];
    const off = registry.observe(() => kept.push('dropped'));
    registry.observe(() => kept.push('kept'));
    off();
    expect(() => off()).not.toThrow();
    registry.bind('nav:home', ['G', 'H']);
    expect(kept).toEqual(['kept']);
  });

  it('does not skip a sibling when an observer unsubscribes during the notification', () => {
    // Removing from the array being iterated is the classic way the observer
    // after the removed one never runs.
    const registry = new ShortcutRegistry();
    const seen: string[] = [];
    const off = registry.observe(() => {
      seen.push('first');
      off();
    });
    registry.observe(() => seen.push('second'));
    registry.bind('nav:home', ['G', 'H']);
    expect(seen).toEqual(['first', 'second']);
  });

  it('keeps two registries entirely separate', () => {
    // The module must hold no singleton: a test file, a storybook page and a
    // host with two shells all construct more than one.
    const left = new ShortcutRegistry();
    const right = new ShortcutRegistry();
    left.bind('nav:home', ['G', 'H']);
    expect(right.binding('nav:home')).toBeUndefined();
    right.bind('nav:home', ['R', 'H']);
    expect(left.binding('nav:home')).toEqual(['G', 'H']);
  });

  it('round-trips a thousand bindings without losing one', () => {
    const registry = new ShortcutRegistry();
    for (let i = 0; i < 1000; i += 1) registry.bind(`nav:cmd-${i}`, ['G', String(i)]);
    expect(registry.binding('nav:cmd-0')).toEqual(['G', '0']);
    expect(registry.binding('nav:cmd-999')).toEqual(['G', '999']);
    expect(registry.binding('nav:cmd-1000')).toBeUndefined();
  });

  it('keys bindings by exact id, with no prefix or separator cleverness', () => {
    // The ids are the namespaced entry ids (R1), so 'nav:home' and
    // 'nav:home-page' are different commands and 'nav' is not a command at all.
    const registry = new ShortcutRegistry();
    registry.bind('nav:home', ['G', 'H']);
    expect(registry.binding('nav:home-page')).toBeUndefined();
    expect(registry.binding('nav')).toBeUndefined();
    expect(registry.binding('home')).toBeUndefined();
    expect(registry.binding('')).toBeUndefined();
  });
});

describe('useShortcutKeys — the subscription under pressure (R8)', () => {
  it('follows a swapped registry rather than staying subscribed to the first', () => {
    // The provider takes the registry as a prop. A hook that reads the context
    // once, or subscribes in a `useEffect` with no dependency on it, keeps
    // rendering the old registry's binding — and the rebind assertion in
    // shortcutRegistry.test.tsx stays green, because it never swaps one.
    const left = new ShortcutRegistry();
    left.bind('nav:home', ['G', 'H']);
    const right = new ShortcutRegistry();
    right.bind('nav:home', ['R', 'H']);

    function Swapper() {
      const [registry, setRegistry] = useState(left);
      return (
        <ShortcutRegistryProvider registry={registry}>
          <button type="button" onClick={() => setRegistry(right)}>
            Swap
          </button>
          <Hint commandId="nav:home" />
        </ShortcutRegistryProvider>
      );
    }

    render(<Swapper />);
    expect(screen.getByTestId('hint-nav:home')).toHaveTextContent('G+H');
    fireEvent.click(screen.getByRole('button', { name: 'Swap' }));
    expect(screen.getByTestId('hint-nav:home')).toHaveTextContent('R+H');

    // And the new registry is the one it is listening to now.
    act(() => {
      right.bind('nav:home', ['R', 'O']);
    });
    expect(screen.getByTestId('hint-nav:home')).toHaveTextContent('R+O');

    // The old one is not.
    act(() => {
      left.bind('nav:home', ['G', 'X']);
    });
    expect(screen.getByTestId('hint-nav:home')).toHaveTextContent('R+O');
  });

  it('does not re-render every consumer for a change to one id', () => {
    // 'Leaves a consumer of another id alone' asserts the rendered text.
    // This asserts the render itself: a hook that re-renders all 59 rows on
    // every bind is the reason a registry gets reverted to a field on the
    // entry, which is the defect criterion 8 exists to prevent.
    const registry = new ShortcutRegistry();
    const renders: Record<string, number> = { 'nav:home': 0, 'nav:library': 0 };
    // The counter sits in the component that CALLS the hook, not above it: a
    // subscription re-renders its own component and not its parent, so a count
    // taken one level up is 1 whatever the hook does.
    function Counted({ commandId }: { commandId: string }) {
      renders[commandId] += 1;
      const keys = useShortcutKeys(commandId);
      return (
        <span data-testid={`hint-${commandId}`}>{keys === undefined ? '(none)' : keys.join('+')}</span>
      );
    }
    render(
      <ShortcutRegistryProvider registry={registry}>
        <Counted commandId="nav:home" />
        <Counted commandId="nav:library" />
      </ShortcutRegistryProvider>,
    );
    const before = renders['nav:library'];
    act(() => {
      registry.bind('nav:home', ['G', 'H']);
    });
    expect(renders['nav:home']).toBeGreaterThan(1);
    expect(renders['nav:library'], 'an unrelated consumer re-rendered').toBe(before);
  });

  it('survives a bind that lands while the consumer is unmounting', () => {
    // The palette unmounts on every dismissal, and a host that rebinds from a
    // command's own run() does it one tick later (D13).
    const registry = new ShortcutRegistry();
    const { unmount } = render(
      <ShortcutRegistryProvider registry={registry}>
        <Hint commandId="nav:home" />
      </ShortcutRegistryProvider>,
    );
    unmount();
    expect(() => {
      registry.bind('nav:home', ['G', 'H']);
      registry.unbind('nav:home');
    }).not.toThrow();
  });

  it('reads an id that is the empty string without throwing', () => {
    const registry = new ShortcutRegistry();
    expect(() =>
      render(
        <ShortcutRegistryProvider registry={registry}>
          <Hint commandId="" />
        </ShortcutRegistryProvider>,
      ),
    ).not.toThrow();
    expect(screen.getByTestId('hint-')).toHaveTextContent('(none)');
  });

  it('is unaffected by an observer the HOST registered that throws', () => {
    // A host observer is registered on the same registry the rows subscribe
    // to. Its failure must not take the palette's rows with it.
    const registry = new ShortcutRegistry();
    registry.observe(() => {
      throw new Error('host observer blew up');
    });
    render(
      <ShortcutRegistryProvider registry={registry}>
        <Hint commandId="nav:home" />
      </ShortcutRegistryProvider>,
    );
    try {
      act(() => {
        registry.bind('nav:home', ['G', 'H']);
      });
    } catch {
      /* silent-ok: the assertion below is the one that decides this */
    }
    expect(screen.getByTestId('hint-nav:home')).toHaveTextContent('G+H');
  });
});

describe('the palette row and the registry together (R8)', () => {
  it('renders no hint element at all for a command bound to an empty token list', () => {
    // `bind(id, [])` must not leave an empty `.le-palette-keys` span on the
    // row: an empty decoration box is a layout artefact the row's three-tag
    // ceiling (D2) then has to count, and it renders as a gap nobody can
    // explain.
    const registry = new ShortcutRegistry();
    registry.bind('nav:home', []);
    render(<OverlayHost sources={[source('nav', [entry('home', 'Home')])]} registry={registry} />);
    openFromButton();
    const row = screen.getByRole('option', { name: /Home/ });
    expect(row.querySelectorAll('kbd')).toHaveLength(0);
    expect(row.querySelectorAll('.le-palette-keys')).toHaveLength(0);
  });

  it('renders a binding whose same token appears twice', () => {
    // 'G' 'G' is a chord a configuration file produces by accident, and each
    // token becomes a <Kbd> React needs a key for — the index is the only
    // honest one, and keying by the token itself drops the duplicate and
    // renders a one-key hint for a two-key binding.
    const registry = new ShortcutRegistry();
    registry.bind('nav:home', ['G', 'G']);
    render(<OverlayHost sources={[source('nav', [entry('home', 'Home')])]} registry={registry} />);
    openFromButton();
    const keys = Array.from(
      screen.getByRole('option', { name: /Home/ }).querySelectorAll('kbd'),
    ).map((kbd) => kbd.textContent);
    expect(keys).toEqual(['G', 'G']);
  });

  it('keeps the hint off a row whose entry id only PREFIXES a bound id', () => {
    // The ids are namespaced strings (R1), so a lookup written as a
    // `startsWith` or a split on ':' hands 'nav:home' the binding of
    // 'nav:home-page'.
    const registry = new ShortcutRegistry();
    registry.bind('nav:home-page', ['G', 'P']);
    render(
      <OverlayHost
        sources={[source('nav', [entry('home', 'Home'), entry('home-page', 'Home page')])]}
        registry={registry}
      />,
    );
    openFromButton();
    expect(screen.getByRole('option', { name: /^Home$/ }).querySelectorAll('kbd')).toHaveLength(0);
    expect(screen.getByRole('option', { name: /Home page/ }).querySelectorAll('kbd')).toHaveLength(2);
  });
});
