/**
 * AC1 — a dismissible overlay reaches the shared hooks, or it is a finding.
 *
 * The decision this ticket takes is that the primitive layer is *owned* source
 * but its unstyled behaviour is not re-authored per component: focus traps,
 * outside-dismiss, anchored positioning and menu keyboard live once, in
 * `ts/src/hooks/`, and a component reaches them. Adopting Radix is out of scope
 * — the operator withdrew it verbatim (artifact fa048323) and `lor-what-new-239`
 * carries the swap — so "the underlying primitives" here means our own 947-line
 * hook layer, and this file is what stops the next overlay re-authoring it.
 *
 * ## Why the classifier is a function and not a list
 *
 * A hand-maintained list of overlay files passes forever: the component that
 * re-authors a focus trap is by definition the one nobody added to the list.
 * {@link overlayFindings} therefore takes file text and returns findings, the
 * whole-tree assertion feeds it the real tree, and the synthetic cases below
 * feed it text written to violate. Without those, "no overlay wires its own
 * keydown" is a sentence that is green whether the detector works or not.
 *
 * ## What counts as raw wiring, and what deliberately does not
 *
 * Raw wiring is a *document- or window-level* listener for a dismissal event,
 * or a focus-restore written by hand. A `onKeyDown` prop on the component's own
 * element is not raw wiring: typeahead inside a listbox, arrow keys along a rail
 * and Enter on a row are the component's own behaviour and have no shared hook
 * to reach. `useEventListener` is likewise not a violation — `CommandPalette`
 * uses it at :103 for the hotkey that *opens* the palette, which is not
 * dismissal, and a detector that called that a defect would be asking the
 * author to delete a correct line.
 */

import { describe, expect, it } from 'vitest';

import {
  OVERLAY_BEHAVIOUR_HOOKS,
  componentFiles,
  sharedHookNames,
  stripComments,
} from './primitiveSourceFixture';
import type { SourceFile } from './primitiveSourceFixture';

/**
 * A rendered surface that floats over the page and can be dismissed.
 *
 * Three markers, any one of which is enough, because the kit spells an overlay
 * three ways: an ARIA role that only an overlay carries, a portal, or an
 * explicitly fixed panel. `role="listbox"` is in the set because
 * `ComposerCommandMenu` and `SearchMenu` are anchored panels wearing it — the
 * ARIA review there chose combobox+listbox over menu+menuitem, and a detector
 * keyed on `menu` alone would miss both.
 */
const OVERLAY_MARKERS = [
  /role=["'](?:dialog|alertdialog|menu|listbox|tooltip)["']/,
  /createPortal\s*\(/,
  /position:\s*["']fixed["']/,
] as const;

/**
 * Hand-wired dismissal: a listener attached to `document` or `window` for an
 * event that closes something, or a focus-restore the component performs itself.
 *
 * Anchored on the receiver, not the event name. `element.addEventListener` on
 * the component's own node is how a canvas listens for `wheel`; it is
 * `document.addEventListener('mousedown', …)` that is a reimplemented
 * {@link useDismissOnOutside}.
 */
const RAW_WIRING_PATTERNS: ReadonlyArray<{ pattern: RegExp; instead: string }> = [
  {
    pattern: /\b(?:document|window|ownerDocument)\s*\.\s*addEventListener\s*\(\s*["']keydown["']/,
    instead: 'useDialogDismiss (Escape) or useMenuKeyboard (arrows, Tab, typeahead)',
  },
  {
    pattern:
      /\b(?:document|window|ownerDocument)\s*\.\s*addEventListener\s*\(\s*["'](?:mousedown|pointerdown|click|focusin)["']/,
    instead: 'useDismissOnOutside',
  },
  {
    pattern: /\bdocument\s*\.\s*activeElement\b/,
    instead: 'useDialogFocusTrap, which remembers and restores the opener',
  },
  {
    pattern: /\bgetBoundingClientRect\s*\(\s*\)[\s\S]{0,400}?\b(?:innerHeight|innerWidth)\b/,
    instead: 'useAnchoredPanelPosition, which already flips and clamps on both axes',
  },
];

export interface OverlayFinding {
  rel: string;
  reason: string;
}

/** True when this text renders something an overlay-shaped marker identifies. */
export function looksLikeOverlay(code: string): boolean {
  return OVERLAY_MARKERS.some((marker) => marker.test(code));
}

/** The shared behaviour hooks this text reaches, by name. */
export function hooksReached(code: string): string[] {
  return OVERLAY_BEHAVIOUR_HOOKS.filter((hook) => new RegExp(`\\b${hook}\\b`).test(code));
}

/**
 * Every way one file breaks AC1.
 *
 * Two independent findings, so a component that reaches a hook *and* wires its
 * own listener beside it is still caught — which is the realistic regression,
 * not a wholesale reimplementation.
 */
export function overlayFindings(rel: string, source: string): OverlayFinding[] {
  const code = stripComments(source);
  if (!looksLikeOverlay(code)) return [];
  const findings: OverlayFinding[] = [];
  if (hooksReached(code).length === 0) {
    findings.push({
      rel,
      reason:
        'renders a dismissible overlay and reaches none of the shared behaviour hooks in ' +
        `ts/src/hooks/ (${OVERLAY_BEHAVIOUR_HOOKS.join(', ')})`,
    });
  }
  for (const { pattern, instead } of RAW_WIRING_PATTERNS) {
    if (pattern.test(code)) {
      findings.push({ rel, reason: `wires ${pattern.source} by hand; reach ${instead}` });
    }
  }
  return findings;
}

function overlays(): SourceFile[] {
  return componentFiles().filter((file) => looksLikeOverlay(file.code));
}

describe('the shared hook layer exists and is what overlays reach (AC1)', () => {
  it('control: ts/src/hooks/ ships the six behaviour hooks the criterion names', () => {
    // Without this, every "reaches a shared hook" assertion below could be
    // satisfied by a vocabulary of hooks that do not exist.
    const present = sharedHookNames();
    expect(present.length).toBeGreaterThanOrEqual(12);
    for (const hook of OVERLAY_BEHAVIOUR_HOOKS) {
      expect(present, `ts/src/hooks/${hook}.ts is missing`).toContain(hook);
    }
  });

  it('control: the scan of ts/src finds at least four dismissible overlays', () => {
    // The absence assertion below is a loop. Over an empty list it is green for
    // nothing, and this ticket's whole subject is a layer that shipped unused.
    const found = overlays().map((file) => file.rel);
    expect(found.length, `overlay classifier matched ${found.length} files: ${found}`)
      .toBeGreaterThanOrEqual(4);
  });

  it('control: the classifier does not simply match every component', () => {
    // The mirror of the control above. A marker set loose enough to match all
    // 50-odd `.tsx` would make the whole-tree assertion a test of the hooks'
    // popularity rather than of overlays.
    expect(overlays().length).toBeLessThan(componentFiles().length);
  });

  it('reaches the shared hooks from every dismissible overlay, and wires none by hand', () => {
    const findings = componentFiles().flatMap((file) => overlayFindings(file.rel, file.text));
    expect(findings).toEqual([]);
  });
});

describe('the detector fires on text written to violate (AC1)', () => {
  // The tree supplies no violation once this criterion is met, so each case
  // here plants the one it is meant to catch. A detector proven only against a
  // clean tree is a detector nobody has seen work.

  const DIALOG_WITH_NO_HOOK = `
    export function Sheet({ onClose }: { onClose: () => void }) {
      return <div role="dialog" aria-modal="true" onClick={onClose} />;
    }
  `;

  const DIALOG_WIRING_ITS_OWN_ESCAPE = `
    import { useDialogFocusTrap } from '../hooks/useDialogFocusTrap';
    export function Sheet({ onClose }: { onClose: () => void }) {
      const ref = useDialogFocusTrap<HTMLDivElement>();
      useEffect(() => {
        document.addEventListener('keydown', (e) => { if (e.key === 'Escape') onClose(); });
      }, [onClose]);
      return <div role="dialog" ref={ref} />;
    }
  `;

  const PANEL_WIRING_ITS_OWN_OUTSIDE_CLICK = `
    import { useMenuPanel } from '../hooks/useMenuPanel';
    export function Panel() {
      const { panelProps } = useMenuPanel({});
      useEffect(() => {
        document.addEventListener('mousedown', close);
      }, []);
      return <div role="menu" {...panelProps} />;
    }
  `;

  const PANEL_RESTORING_FOCUS_BY_HAND = `
    import { useMenuPanel } from '../hooks/useMenuPanel';
    export function Panel() {
      const { panelProps } = useMenuPanel({});
      const opener = useRef(document.activeElement as HTMLElement | null);
      return <div role="menu" {...panelProps} />;
    }
  `;

  const PANEL_POSITIONING_BY_HAND = `
    export function Panel({ anchorRef }: { anchorRef: RefObject<HTMLElement> }) {
      const rect = anchorRef.current!.getBoundingClientRect();
      const top = rect.bottom + 6 > window.innerHeight - 8 ? rect.top - 6 : rect.bottom + 6;
      return <div role="menu" style={{ position: "fixed", top }} />;
    }
  `;

  it('flags an overlay that reaches no shared hook at all', () => {
    const found = overlayFindings('ts/src/x/Sheet.tsx', DIALOG_WITH_NO_HOOK);
    expect(found).toHaveLength(1);
    expect(found[0].reason).toContain('reaches none of the shared behaviour hooks');
  });

  it('flags a hand-wired Escape even when the focus trap is reached properly', () => {
    // The realistic regression: half the behaviour delegated, half re-authored.
    const found = overlayFindings('ts/src/x/Sheet.tsx', DIALOG_WIRING_ITS_OWN_ESCAPE);
    expect(found).toHaveLength(1);
    expect(found[0].reason).toContain('useDialogDismiss');
  });

  it('flags a hand-wired outside-click', () => {
    const found = overlayFindings('ts/src/x/Panel.tsx', PANEL_WIRING_ITS_OWN_OUTSIDE_CLICK);
    expect(found).toHaveLength(1);
    expect(found[0].reason).toContain('useDismissOnOutside');
  });

  it('flags a hand-rolled focus restore', () => {
    const found = overlayFindings('ts/src/x/Panel.tsx', PANEL_RESTORING_FOCUS_BY_HAND);
    expect(found).toHaveLength(1);
    expect(found[0].reason).toContain('useDialogFocusTrap');
  });

  it('flags hand-rolled anchored positioning', () => {
    const found = overlayFindings('ts/src/x/Panel.tsx', PANEL_POSITIONING_BY_HAND);
    expect(found.map((f) => f.reason).join(' ')).toContain('useAnchoredPanelPosition');
  });
});

describe('the detector does not fire on correct code (AC1)', () => {
  // The other half. A detector that flags everything satisfies every assertion
  // above and makes the criterion unsatisfiable, so each exemption the design
  // chose on purpose is pinned here as a case that must stay clean.

  it('passes a component that is not an overlay at all', () => {
    const plain = `export function Badge({ text }: { text: string }) { return <span>{text}</span>; }`;
    expect(overlayFindings('ts/src/x/Badge.tsx', plain)).toEqual([]);
  });

  it('passes an overlay that delegates every behaviour', () => {
    const good = `
      import { useAnchoredPanelPosition } from '../hooks/useAnchoredPanelPosition';
      import { useMenuPanel } from '../hooks/useMenuPanel';
      export function Panel() {
        const { panelProps, panelRef, triggerRef } = useMenuPanel({ dismissOnTab: true });
        const style = useAnchoredPanelPosition(true, triggerRef, panelRef, {});
        return <div role="menu" style={style} {...panelProps} />;
      }
    `;
    expect(overlayFindings('ts/src/x/Panel.tsx', good)).toEqual([]);
  });

  it('passes an onKeyDown prop on the component’s own element', () => {
    // Arrow keys along a rail and typeahead inside a listbox are the
    // component's own behaviour. `NavRail.tsx:101` and `SearchMenu.tsx:165` are
    // both this shape, and neither has a shared hook to reach.
    const typeahead = `
      import { useAnchoredPanelPosition } from '../hooks/useAnchoredPanelPosition';
      export function Combo() {
        const onKeyDown = (e: React.KeyboardEvent) => { if (e.key === 'ArrowDown') next(); };
        const style = useAnchoredPanelPosition(true, a, b, {});
        return <ul role="listbox" style={style} onKeyDown={onKeyDown} />;
      }
    `;
    expect(overlayFindings('ts/src/x/Combo.tsx', typeahead)).toEqual([]);
  });

  it('passes useEventListener used for the hotkey that opens a palette', () => {
    // `CommandPalette.tsx:103`. Opening is not dismissal, and a detector that
    // called this a defect would be asking for a correct line to be deleted.
    const hotkey = `
      import { useDialogDismiss } from '../hooks/useDialogDismiss';
      import { useEventListener } from '../hooks/useEventListener';
      export function Palette({ open, onClose }: { open: boolean; onClose: () => void }) {
        useEventListener<KeyboardEvent>('keydown', (e) => { if (e.key === 'k' && e.metaKey) openIt(); });
        useDialogDismiss(open ? onClose : null);
        return <div role="dialog" />;
      }
    `;
    expect(overlayFindings('ts/src/x/Palette.tsx', hotkey)).toEqual([]);
  });

  it('passes an element-level addEventListener for a gesture', () => {
    // `CanvasSurface.tsx:352` attaches `wheel` to its own node, which is not a
    // dismissal listener and has no shared hook standing in for it.
    const wheel = `
      export function Canvas() {
        useEffect(() => {
          element.addEventListener('wheel', onWheel, { passive: false });
        }, []);
        return <div role="application" />;
      }
    `;
    expect(overlayFindings('ts/src/x/Canvas.tsx', wheel)).toEqual([]);
  });

  it('reads the comment-stripped text, so prose about a listener is not a finding', () => {
    // The kit documents its own decisions at length. A docstring saying "there
    // is one handler and no second `keydown` listener" (ContextMenu.tsx:18) is
    // the opposite of a violation and must not read as one.
    const documented = `
      /**
       * Opened by Shift+F10, so there is one handler and no second
       * document.addEventListener('keydown', …) anywhere in this file.
       */
      import { useMenuPanel } from '../hooks/useMenuPanel';
      export function Menu() {
        const { panelProps } = useMenuPanel({});
        return <div role="menu" {...panelProps} />;
      }
    `;
    expect(overlayFindings('ts/src/x/Menu.tsx', documented)).toEqual([]);
  });
});
