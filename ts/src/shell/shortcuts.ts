/**
 * Where a command's keys live: a registry the row reads its hint from, rather
 * than a field on the command.
 *
 * A row that renders `entry.shortcut` and a row that renders
 * `useShortcutKeys(entry.id)` look identical in a screenshot. They differ the
 * moment something rebinds: the field needs a second edit in the catalog, and
 * the catalog is usually built somewhere the settings screen cannot reach. So
 * `PaletteEntry` carries no `shortcut`, and the only place a binding exists is
 * here.
 *
 * Built on `../observable/Observable`, not a second subscription mechanism. Two
 * things that choice buys, and this module keeps:
 *
 * - **Unsubscribing is the return value of `observe`**, so a caller can
 *   unsubscribe the inline arrow they actually passed.
 * - **A change is announced on the command's own channel**, and a row re-renders
 *   only for its own id. A registry that re-rendered all fifty-nine rows on
 *   every bind is the reason this gets reverted to a field on the entry.
 *
 * With no provider above it `useShortcutKeys` returns `undefined` and throws
 * nothing: a consumer that has not adopted the registry gets a palette without
 * hints, not a crash.
 *
 * lor-what-new-62 claims a richer registry — chords, conflict detection, a
 * settings surface. This is the interface it replaces, and the properties worth
 * keeping are the ones its replacement must hold too: no aliasing of a caller's
 * array, no singleton, and no observer that can silence its siblings.
 */

import { createContext, createElement, useCallback, useContext, useSyncExternalStore } from 'react';
import type { ReactNode } from 'react';

import { Observable, type Unsubscribe } from '../observable/Observable';

/** The keys a command is bound to, e.g. `['G', 'H']`. */
export type KeyTokens = readonly string[];

/**
 * The change channel, split out so `emitChanges` — which is protected on
 * `Observable`, because an observable's own writes are the only legitimate
 * source of a change — can be reached by the registry that owns it.
 */
class ShortcutChanges extends Observable<ShortcutChanges> {
  /** Tell the observers of `commandId`, and the wildcard observers, that it moved. */
  announce(commandId: string): void {
    this.emitChanges([commandId]);
  }
}

export class ShortcutRegistry {
  private readonly bindings = new Map<string, KeyTokens>();
  private readonly changes = new ShortcutChanges();
  /** Errors thrown by host observers during an announcement, raised after it. */
  private failures: unknown[] = [];
  private announcing = 0;

  /** The keys bound to `commandId`, or undefined when nothing is bound. */
  binding(commandId: string): KeyTokens | undefined {
    return this.bindings.get(commandId);
  }

  bind(commandId: string, keys: KeyTokens): void {
    // Copied and frozen: a host builds its bindings from configuration and may
    // well keep the array it passed, and a registry that aliased it would change
    // what every subscribed row renders with no bind and no notification. Frozen
    // rather than copied on read, because `useShortcutKeys` reads through
    // `useSyncExternalStore`, which requires a stable reference per value.
    this.bindings.set(commandId, Object.freeze([...keys]));
    this.announce(commandId);
  }

  unbind(commandId: string): void {
    this.bindings.delete(commandId);
    this.announce(commandId);
  }

  /** Hear every binding change, by command id. */
  observe(onChange: (commandId: string) => void): Unsubscribe {
    return this.changes.observe((_observed, changeTypes) =>
      this.deliver(onChange, changeTypes[0] ?? ''),
    );
  }

  /**
   * Call one observer without letting it silence the rest.
   *
   * Observers are host callbacks. A bare loop over them stops at the first one
   * that throws, which costs every observer registered after it — including the
   * rows' own subscriptions — their notification. The failure is kept, not
   * dropped: {@link announce} reports every one once the round is over.
   */
  private deliver<T>(onChange: (argument: T) => void, argument: T): void {
    try {
      onChange(argument);
    } catch (error) {
      this.failures.push(error);
    }
  }

  private announce(commandId: string): void {
    this.announcing += 1;
    try {
      this.changes.announce(commandId);
    } finally {
      this.announcing -= 1;
    }
    // An observer that binds another command from inside its own notification
    // is how a host mirrors one binding onto another; only the outermost round
    // reports, so a nested one does not report the same failure twice.
    if (this.announcing > 0) return;
    const failures = this.failures;
    this.failures = [];
    for (const failure of failures) {
      // Reported rather than re-thrown. Re-throwing from `bind` would hand the
      // host's bug to whoever wrote the bind — typically a settings screen that
      // did nothing wrong — and, worse, abandon the re-render the rows already
      // scheduled, so the store and the DOM would disagree about the binding
      // that was just written. `PrimitiveErrorBoundary` reports a host crash
      // the same way, unconditionally, for the same reason: a kit has no toast.
      console.error('[shell] a shortcut registry observer threw', failure);
    }
  }
}

export const ShortcutRegistryContext = createContext<ShortcutRegistry | null>(null);

export interface ShortcutRegistryProviderProps {
  registry: ShortcutRegistry;
  children: ReactNode;
}

export function ShortcutRegistryProvider({ registry, children }: ShortcutRegistryProviderProps) {
  return createElement(ShortcutRegistryContext.Provider, { value: registry }, children);
}

/**
 * The keys bound to `commandId`, re-read when they change.
 *
 * `useSyncExternalStore` rather than a `useState` + `useEffect` pair: the store
 * is outside React, and a bind that lands between render and effect would
 * otherwise be missed. The subscription is keyed on both the registry and the
 * id, so a swapped provider is followed rather than left subscribed to the one
 * it replaced, and it re-reads only when its OWN command changed — fifty-nine
 * rows must not re-render because the sixtieth was rebound.
 */
export function useShortcutKeys(commandId: string): KeyTokens | undefined {
  const registry = useContext(ShortcutRegistryContext);
  const subscribe = useCallback(
    (onStoreChange: () => void): Unsubscribe => {
      if (registry === null) return () => undefined;
      return registry.observe((changed) => {
        if (changed === commandId) onStoreChange();
      });
    },
    [registry, commandId],
  );
  const snapshot = useCallback(
    () => (registry === null ? undefined : registry.binding(commandId)),
    [registry, commandId],
  );
  return useSyncExternalStore(subscribe, snapshot, snapshot);
}
