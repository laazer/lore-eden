/**
 * AC1's detector, attacked by an author who wants to re-author the behaviour.
 *
 * `overlayHookReach.test.ts` proves the detector fires on five violations and
 * stays quiet on five correct lines. That is the right shape, and it leaves the
 * question a test breaker has to ask: **what does a violation look like if the
 * person writing it has read the detector?**
 *
 * Three answers, all of which were clean before this file existed:
 *
 * 1. **Satisfy "reaches a shared hook" without calling one.** The check was a
 *    word test, and `import { nextMenuIndex } from '../hooks/useMenuKeyboard'`
 *    contains the word. `menus/SearchMenu.tsx` passed AC1 on exactly that — an
 *    import *path* — while calling no behaviour hook at all. That is not a
 *    hypothetical: it is this tree at c531dee51fd1, and it is the finding this
 *    file was written to surface.
 * 2. **Move the listener one property along.** `document.body`,
 *    `document.documentElement`, `window.document` and
 *    `ownerDocument.defaultView` are the same page-level target and matched no
 *    pattern anchored on the bare word.
 * 3. **Go through the exempt hook.** `useEventListener` is waved past for the
 *    hotkey that *opens* the palette, and `useEventListener('keydown', e =>
 *    e.key === 'Escape' && onClose())` is `useDialogDismiss` rewritten inside
 *    that exemption.
 *
 * Each case below is a string, not a file, so the corpus is the contract: a
 * later change that loosens `overlayFindings` turns these red rather than
 * silently widening what AC1 permits.
 */

import { describe, expect, it } from 'vitest';

import {
  OVERLAY_BEHAVIOUR_HOOKS,
  OVERLAY_MARKERS,
  RAW_WIRING_PATTERNS,
  componentFiles,
  hooksReached,
  looksLikeOverlay,
  overlayFindings,
} from './primitiveSourceFixture';

/** The reasons `overlayFindings` gave, joined, for a `toContain` on the remedy. */
function reasons(rel: string, source: string): string {
  return overlayFindings(rel, source)
    .map((finding) => finding.reason)
    .join(' | ');
}

describe('reaching a hook means calling it (AC1)', () => {
  it('does not accept an import path as a call', () => {
    // `menus/SearchMenu.tsx:10` is this line. It imports `nextMenuIndex`, a
    // pure index helper, from a module whose *filename* is a behaviour hook —
    // and that filename, inside a string, cleared the only assertion standing
    // between AC1 and a floating panel with no dismissal.
    const source = `
      import { nextMenuIndex } from '../hooks/useMenuKeyboard';
      export function Menu() {
        return <div role="listbox" />;
      }
    `;
    expect(hooksReached(source)).toEqual([]);
    expect(reasons('ts/src/x/Menu.tsx', source)).toContain(
      'reaches none of the shared behaviour hooks',
    );
  });

  it('does not accept an unused import of the hook itself', () => {
    // What an author leaves behind when they replace the hook's behaviour with
    // their own and forget the import line. The import is the *least* reliable
    // evidence of reaching anything, because nothing fails when it stops being
    // used.
    const source = `
      import { useDismissOnOutside } from '../hooks/useDismissOnOutside';
      export function Panel() {
        return <div role="menu" />;
      }
    `;
    expect(hooksReached(source)).toEqual([]);
    expect(reasons('ts/src/x/Panel.tsx', source)).toContain('reaches none of');
  });

  it('does not accept the hook named in a type position', () => {
    // `ReturnType<typeof useMenuPanel>` is a type, and a type calls nothing.
    const source = `
      import type { useMenuPanel } from '../hooks/useMenuPanel';
      export function Panel({ panel }: { panel: ReturnType<typeof useMenuPanel> }) {
        return <div role="menu" {...panel.panelProps} />;
      }
    `;
    expect(hooksReached(source)).toEqual([]);
  });

  it('does not accept the hook’s name in a string', () => {
    const source = `
      export function Panel() {
        logDev('useDialogDismiss is not wired here yet');
        return <div role="dialog" />;
      }
    `;
    expect(hooksReached(source)).toEqual([]);
  });

  it('accepts a real call, including a generic one', () => {
    // The other half: tightening to a call must not reject the two spellings
    // this tree actually uses. `controls/dialog.tsx` and
    // `shell/CommandPalette.tsx` both write `useDialogFocusTrap<HTMLDivElement>()`.
    expect(hooksReached('const ref = useDialogFocusTrap<HTMLDivElement>(open);')).toEqual([
      'useDialogFocusTrap',
    ]);
    expect(hooksReached('useDialogDismiss(open ? onClose : null);')).toEqual(['useDialogDismiss']);
    expect(hooksReached('const s = useAnchoredPanelPosition(true, a, b, {});')).toEqual([
      'useAnchoredPanelPosition',
    ]);
  });

  it('control: every hook in the vocabulary is matchable by the call pattern', () => {
    // A pattern that matched none of them would make "reaches none of the
    // shared hooks" fire on every overlay in the kit, and the whole-tree
    // assertion would read as a wholesale violation rather than as a broken
    // detector.
    for (const hook of OVERLAY_BEHAVIOUR_HOOKS) {
      expect(hooksReached(`${hook}();`), hook).toEqual([hook]);
    }
  });
});

describe('a page-level listener is caught however it is addressed (AC1)', () => {
  // Each of these is `document.addEventListener` with one property in the
  // middle, and each was clean. A detector that catches one spelling of a
  // reimplementation and not its synonyms is a style rule, not a contract.

  const TARGETS = [
    'document.body',
    'document.documentElement',
    'window.document',
    'ref.current.ownerDocument',
    'ref.current.ownerDocument.defaultView',
  ];

  it('flags a dismissal keydown on any of them', () => {
    for (const target of TARGETS) {
      const source = `
        export function Panel({ onClose }: { onClose: () => void }) {
          useEffect(() => {
            ${target}.addEventListener('keydown', (e) => { if (e.key === 'Escape') onClose(); });
          }, [onClose]);
          return <div role="menu" />;
        }
      `;
      expect(reasons('ts/src/x/Panel.tsx', source), target).toContain('useDialogDismiss');
    }
  });

  it('flags an outside press on any of them', () => {
    for (const target of TARGETS) {
      const source = `
        import { useMenuPanel } from '../hooks/useMenuPanel';
        export function Panel() {
          const { panelProps } = useMenuPanel({});
          useEffect(() => { ${target}.addEventListener('pointerdown', close); }, []);
          return <div role="menu" {...panelProps} />;
        }
      `;
      expect(reasons('ts/src/x/Panel.tsx', source), target).toContain('useDismissOnOutside');
    }
  });

  it('flags keyup, which closes an overlay exactly as well as keydown', () => {
    const source = `
      import { useMenuPanel } from '../hooks/useMenuPanel';
      export function Panel({ onClose }: { onClose: () => void }) {
        useEffect(() => {
          document.addEventListener('keyup', (e) => { if (e.key === 'Escape') onClose(); });
        }, [onClose]);
        return <div role="menu" {...useMenuPanel({}).panelProps} />;
      }
    `;
    expect(reasons('ts/src/x/Panel.tsx', source)).toContain('useDialogDismiss');
  });

  it('flags mouseup and pointerup, the other two halves of an outside press', () => {
    for (const event of ['mouseup', 'pointerup']) {
      const source = `
        import { useMenuPanel } from '../hooks/useMenuPanel';
        export function Panel() {
          const { panelProps } = useMenuPanel({});
          useEffect(() => { document.addEventListener('${event}', close); }, []);
          return <div role="menu" {...panelProps} />;
        }
      `;
      expect(reasons('ts/src/x/Panel.tsx', source), event).toContain('useDismissOnOutside');
    }
  });

  it('flags a focus restore read through any route to activeElement', () => {
    // `getRootNode().activeElement` inside a shadow root, a destructured
    // `const { activeElement } = document`, and `ownerDocument.activeElement`
    // are the same read as `document.activeElement`, and all three were clean.
    for (const read of [
      'const opener = document.activeElement;',
      'const { activeElement } = document; const opener = activeElement;',
      'const opener = node.getRootNode().activeElement;',
      'const opener = node.ownerDocument.activeElement;',
    ]) {
      const source = `
        import { useMenuPanel } from '../hooks/useMenuPanel';
        export function Panel() {
          const { panelProps } = useMenuPanel({});
          ${read}
          return <div role="menu" {...panelProps} />;
        }
      `;
      expect(reasons('ts/src/x/Panel.tsx', source), read).toContain('useDialogFocusTrap');
    }
  });

  it('still passes an element-level listener for a gesture', () => {
    // The exemption that must survive all of the above. `CanvasSurface.tsx:352`
    // attaches `wheel` to its own node; a detector that called that a defect
    // would be asking for a correct line to be deleted.
    const source = `
      export function Canvas() {
        useEffect(() => {
          element.addEventListener('wheel', onWheel, { passive: false });
          panelRef.current.addEventListener('keydown', onKeyDown);
        }, []);
        return <div role="application" />;
      }
    `;
    expect(overlayFindings('ts/src/x/Canvas.tsx', source)).toEqual([]);
  });
});

describe('the exempt generic hook is not a way through (AC1)', () => {
  it('flags an Escape dismissal routed through useEventListener', () => {
    // The exemption exists for the chord that OPENS the palette. Handling
    // Escape inside it is `useDialogDismiss` rewritten — and `useDialogDismiss`
    // is not a thinner version of this line: it refuses to fire for anything
    // but the innermost overlay, which a bare listener cannot know.
    const source = `
      import { useEventListener } from '../hooks/useEventListener';
      export function Sheet({ onClose }: { onClose: () => void }) {
        useEventListener<KeyboardEvent>('keydown', (event) => {
          if (event.key === 'Escape') onClose();
        });
        return <div role="dialog" aria-modal="true" />;
      }
    `;
    expect(reasons('ts/src/x/Sheet.tsx', source)).toContain('useDialogDismiss');
  });

  it('still passes the Mod+K hotkey that opens the palette', () => {
    // `shell/CommandPalette.tsx:101-108`, verbatim in shape. The discriminator
    // is the handler, not the hook: an opener tests a chord, a dismissal tests
    // Escape.
    const source = `
      import { useDialogDismiss } from '../hooks/useDialogDismiss';
      import { useEventListener } from '../hooks/useEventListener';
      export function useCommandPaletteHotkey(onHotkey: () => void): void {
        useEventListener<KeyboardEvent>('keydown', (event) => {
          if (!isPaletteHotkey(event)) return;
          event.preventDefault();
          onHotkey();
        });
      }
      export function Palette({ open, onClose }: { open: boolean; onClose: () => void }) {
        useDialogDismiss(open ? onClose : null);
        return <div role="dialog" aria-modal="true" />;
      }
    `;
    expect(overlayFindings('ts/src/x/Palette.tsx', source)).toEqual([]);
  });

  it('control: every real .tsx stays clean under the Escape-through-useEventListener rule', () => {
    // Every `Escape` in a `.tsx` under `ts/src` is prose in a docstring that
    // the stripper blanks. If that stops being true this control says so, rather
    // than the rule firing on four files at once and reading as a regression in
    // the components.
    const flagged = componentFiles()
      .filter((file) => /useEventListener[\s\S]{0,300}?\bEscape\b/.test(file.code))
      .map((file) => file.rel);
    expect(flagged).toEqual([]);
  });
});

describe('the classifier cannot be escaped by writing the role differently (AC1)', () => {
  // The docstring of `overlayHookReach.test.ts` says a hand-maintained list of
  // overlay files passes forever, because the component that re-authors a focus
  // trap is the one nobody added to the list. A classifier keyed only on
  // *literal* role strings is that list one layer down: `role={DIALOG_ROLE}`
  // matches nothing, the file is never classified, and it is exempt from every
  // assertion in the suite — silently, with no count that would notice.

  it('classifies a dialog whose role is a constant, via aria-modal', () => {
    const source = `
      const DIALOG_ROLE = 'dialog';
      export function Sheet() {
        return <div role={DIALOG_ROLE} aria-modal="true" />;
      }
    `;
    expect(looksLikeOverlay(source)).toBe(true);
    expect(reasons('ts/src/x/Sheet.tsx', source)).toContain('reaches none of');
  });

  it('classifies a dialog whose role comes from a prop', () => {
    const source = `
      export function Sheet({ role }: { role: 'dialog' | 'alertdialog' }) {
        return <div role={role} aria-modal="true" />;
      }
    `;
    expect(looksLikeOverlay(source)).toBe(true);
  });

  it('still does not classify an ordinary component', () => {
    // A marker set loose enough to match every `.tsx` would turn the whole-tree
    // assertion into a test of the hooks' popularity. `aria-modal` is the
    // attribute a modal cannot omit and an ordinary component never writes.
    for (const plain of [
      `export function Badge({ text }: { text: string }) { return <span>{text}</span>; }`,
      `export function Row() { return <div role="group" aria-label="x" />; }`,
      `export function Meter() { return <div role="meter" aria-valuenow={1} />; }`,
      `export function Alert() { return <div role="alert" />; }`,
    ]) {
      expect(looksLikeOverlay(plain), plain.slice(0, 40)).toBe(false);
    }
  });

  it('control: the marker and wiring vocabularies are not empty', () => {
    // Every assertion in both files loops over one of these two arrays. Emptied,
    // the whole suite is green and nothing says so.
    expect(OVERLAY_MARKERS.length).toBeGreaterThanOrEqual(4);
    expect(RAW_WIRING_PATTERNS.length).toBeGreaterThanOrEqual(5);
  });
});
