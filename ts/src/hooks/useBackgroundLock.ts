/**
 * One scroll lock per document, refcounted and order-independent.
 *
 * Two overlapping dialogs each want the page behind them held still, and each
 * will be closed by whoever reaches it first. A boolean gets that wrong in the
 * quietest way: the first dialog to close unlocks the page behind the second one
 * that is still open. So this is a count, held per DOCUMENT rather than at
 * module scope — a refcount on the module breaks a multi-document host (an
 * iframe, a popout window) by letting the second document's dialog decrement the
 * first document's count.
 *
 * What one lock does, in order:
 *
 * 1. reads the current `overflow` and the current scroll offset, **at the first
 *    acquire** — not cached from a previous cycle, and not re-read at the
 *    second acquire, when the page's scroll has already been pinned;
 * 2. writes `overflow: hidden`;
 * 3. if, and only if, the scrollbar it removed had a width, exposes that width
 *    as `--le-scrollbar-size` and compensates with a matching `padding-right`.
 *
 * Releasing the last holder puts all three back exactly as they were found.
 *
 * ## Why the measurement is injected
 *
 * `measureScrollbar` is a seam, and it is not a testing convenience. In jsdom,
 * `document.documentElement.clientWidth` is **0** against an `innerWidth` of
 * 1024, so the reference formula `Math.max(0, innerWidth - clientWidth)`
 * evaluates to 1024 — positive, plausible, and three orders of magnitude wrong,
 * with the `Math.max(0, …)` clamp catching nothing because 1024 is already
 * positive. A lock that measured inline would write `--le-scrollbar-size: 1024px`
 * in every test in this package and no assertion about "the property carries the
 * measurement" would notice.
 *
 * ## Nothing is written for a host that had no scrollbar
 *
 * On macOS with overlay scrollbars the honest answer is 0, which is the common
 * case on the machine this kit is developed on. A measurement of 0 writes no
 * property and no padding at all: `0px` is a declaration a consumer stylesheet
 * can inherit, read and compute against, and a zero-width padding is still a
 * padding somebody will later "tidy" into a real one. That is the mechanical half
 * of the no-gutter rule; whether a backdrop stays centred on a real host is a
 * judgment only a person opening a dialog in a browser can make.
 */

import { useEffect } from 'react';

/** The custom property the removed scrollbar's width is published as. */
export const SCROLLBAR_SIZE_PROPERTY = '--le-scrollbar-size';

/** What one document's lock remembers while it is held. */
interface DocumentLock {
  holders: number;
  /** The inline `overflow` the page had at the first acquire, `''` for none. */
  overflow: string;
  /** The scroll offset at the first acquire. */
  scrollY: number;
  /** The scrollbar width the FIRST holder measured, in pixels. */
  scrollbar: number;
}

/**
 * Per document, never per module.
 *
 * A `WeakMap` so a popout window's document is collectable once it is gone: a
 * `Map` here would hold every document a session ever opened a dialog in.
 */
const locks = new WeakMap<Document, DocumentLock>();

/**
 * The width of the scrollbar this lock is about to remove, in pixels.
 *
 * The reference formula, exported so a consumer can pass it deliberately. It is
 * NOT the default this hook measures with in a test environment — see the module
 * header for why asking the document here returns 1024 in jsdom.
 */
export function measureDocumentScrollbar(doc: Document): number {
  const view = doc.defaultView;
  if (view === null) return 0;
  return Math.max(0, view.innerWidth - doc.documentElement.clientWidth);
}

export interface BackgroundLockOptions {
  /**
   * How wide the scrollbar being removed is. Injected rather than measured, so
   * both branches — a host with a scrollbar and a host without — are drivable.
   */
  measureScrollbar?: () => number;
  /** The document to lock. Defaults to the ambient one. */
  doc?: Document;
}

function acquire(doc: Document, measure: () => number): void {
  const existing = locks.get(doc);
  if (existing !== undefined) {
    // A second holder measuring an already-locked document is measuring an
    // artefact of the first lock. Its answer is discarded, and so is its chance
    // to overwrite the compensation the first holder needs — which is what makes
    // the page not jump sideways as the second dialog opens.
    existing.holders += 1;
    return;
  }

  const root = doc.documentElement;
  const view = doc.defaultView;
  const lock: DocumentLock = {
    holders: 1,
    overflow: root.style.overflow,
    scrollY: view?.scrollY ?? 0,
    scrollbar: measure(),
  };
  locks.set(doc, lock);

  root.style.overflow = 'hidden';
  if (lock.scrollbar > 0) {
    root.style.setProperty(SCROLLBAR_SIZE_PROPERTY, `${lock.scrollbar}px`);
    root.style.paddingRight = `${lock.scrollbar}px`;
  }
}

function release(doc: Document): void {
  const lock = locks.get(doc);
  if (lock === undefined) return;
  lock.holders -= 1;
  if (lock.holders > 0) return;
  locks.delete(doc);

  const root = doc.documentElement;
  if (lock.overflow === '') root.style.removeProperty('overflow');
  else root.style.overflow = lock.overflow;
  if (lock.scrollbar > 0) {
    root.style.removeProperty(SCROLLBAR_SIZE_PROPERTY);
    root.style.removeProperty('padding-right');
  }
  doc.defaultView?.scrollTo(0, lock.scrollY);
}

/**
 * Hold the background still for as long as `locked` is true.
 *
 * Acquired and released in an effect with `locked` as its dependency, so the
 * prop flipping true → false → true on one mounted component takes the lock
 * again — which is what a confirm dialog does twice a minute — and three renders
 * with `locked` unchanged are one acquire. StrictMode's mount/cleanup/mount
 * leaves the count where it found it, because the release is the effect's own
 * cleanup rather than an unmount handler.
 */
export function useBackgroundLock(locked: boolean, options: BackgroundLockOptions = {}): void {
  const { measureScrollbar, doc } = options;

  useEffect(() => {
    if (!locked) return;
    const target = doc ?? document;
    const measure = measureScrollbar ?? (() => measureDocumentScrollbar(target));
    acquire(target, measure);
    return () => release(target);
    // `measureScrollbar` is deliberately not a dependency: it is read once per
    // acquire, and a caller passing a fresh arrow every render would otherwise
    // release and re-acquire on each one.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [locked, doc]);
}
