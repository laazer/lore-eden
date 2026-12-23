import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";

import { useDismissOnOutside } from "../hooks/useDismissOnOutside";
import { nextMenuIndex } from "../hooks/useMenuKeyboard";
import "./menus.css";

/**
 * A text input over a filtered result list.
 *
 * **It is a combobox, not a menu.** The shape is loremaker's `SearchPopperMenu`;
 * none of its code is here, because that one puts a `textbox` inside a
 * `role="menu"`, which that role does not permit — and the rest of it is wired
 * to a notification service, a glass-effect variable set and a loading text
 * field this kit does not have. So: the input is `role="combobox"`, the list is
 * `role="listbox"`, its rows are `role="option"`, the input keeps focus
 * throughout, and `aria-activedescendant` is what moves.
 *
 * Arrow keys go through the same `nextMenuIndex` the roving ring uses, so the
 * two keyboard models cannot drift apart. Tab is **not** intercepted: the APG
 * combobox pattern keeps its input in the page tab sequence, where Tab is an
 * ordinary forward move rather than a command the widget claims.
 *
 * ## Dismissal is the shared hook's, not this file's
 *
 * The panel is `position: absolute` over the page (`menus.css:58-67`), so it
 * needs a way to stop being open that is not "delete what you typed" — and the
 * way is `useDismissOnOutside`, not a `document` listener written here. Tab is
 * left out of it (`dismissOnTab` defaults off) for the same reason it is not
 * intercepted above: in a combobox Tab is the platform's forward move.
 *
 * ## The cap, and why it is not silent
 *
 * The realistic feeds are 4,635 tracked files and 3,951 tickets. An unbounded
 * list makes arrow navigation useless; a silently cut one makes it wrong. Past
 * 50 the list renders the first 50 and one final non-selectable row saying how
 * many it left out.
 */

const MAX_RESULTS = 50;

/**
 * How long a search may be outstanding before the list says so.
 *
 * A local filter over ~14 commands resolves immediately, and a threshold of
 * zero would flash a row on every keystroke.
 */
const LOADING_DELAY_MS = 200;

export type SearchMenuOption = { id: string; label: string; detail?: string };

type SearchStatus = "ready" | "empty" | "error";

export function SearchMenu({
  label,
  search,
  onPick,
  placeholder,
}: {
  label: string;
  search: (query: string) => SearchMenuOption[] | Promise<SearchMenuOption[]>;
  onPick: (option: SearchMenuOption) => void;
  placeholder?: string;
}) {
  // Per instance, from `useId`: two mounted SearchMenus with ids derived from a
  // module counter or from the options' own ids would collide, and
  // `aria-activedescendant` would resolve into the widget the operator is not
  // using.
  const baseId = useId();
  const listId = `${baseId}-listbox`;
  const optionId = useCallback((index: number) => `${baseId}-option-${index}`, [baseId]);

  const rootRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const [options, setOptions] = useState<SearchMenuOption[]>([]);
  const [status, setStatus] = useState<SearchStatus>("ready");
  const [pending, setPending] = useState(false);
  const [slow, setSlow] = useState(false);
  const [activeIndex, setActiveIndex] = useState(-1);
  // Dismissed by a press outside the widget or by the window losing focus.
  // Typing clears it: a reader who comes back to the field wants the list.
  const [dismissed, setDismissed] = useState(false);

  // The query a reply has to belong to. Both the resolve and the reject path
  // check it: a guard on the resolve path alone lets a stale *rejection* paint
  // "Could not search." over results that arrived fine.
  const requestRef = useRef(0);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (timerRef.current !== null) clearTimeout(timerRef.current);
    };
  }, []);

  const runSearch = useCallback(
    (next: string) => {
      const id = (requestRef.current += 1);
      if (timerRef.current !== null) clearTimeout(timerRef.current);
      timerRef.current = null;
      setPending(false);
      setSlow(false);
      // The active option belongs to the result set that is being replaced.
      setActiveIndex(-1);
      // Clears a previous error or empty row, so two states never show at once.
      setStatus("ready");

      if (next === "") {
        setOptions([]);
        return;
      }

      let result: SearchMenuOption[] | Promise<SearchMenuOption[]>;
      try {
        result = search(next);
      } catch {
        // The host threw rather than rejecting. Same thing to the operator, and
        // the row below says so rather than leaving a stale list on screen.
        setStatus("error");
        return;
      }

      if (Array.isArray(result)) {
        // No timer at all on this path: a synchronous search must never reach
        // the loading state, which is what the 200ms threshold exists for.
        setOptions(result);
        setStatus(result.length === 0 ? "empty" : "ready");
        return;
      }

      setPending(true);
      timerRef.current = setTimeout(() => {
        if (requestRef.current === id && mountedRef.current) setSlow(true);
      }, LOADING_DELAY_MS);

      const settle = (apply: () => void) => {
        if (requestRef.current !== id || !mountedRef.current) return;
        if (timerRef.current !== null) clearTimeout(timerRef.current);
        timerRef.current = null;
        setPending(false);
        setSlow(false);
        apply();
      };

      result.then(
        (resolved) =>
          settle(() => {
            setOptions(resolved);
            setStatus(resolved.length === 0 ? "empty" : "ready");
          }),
        () => settle(() => setStatus("error")),
      );
    },
    [search],
  );

  const visible = options.slice(0, MAX_RESULTS);
  const overflow = options.length - visible.length;

  // Scrolled rather than assumed visible: arrowing past the fold has to bring
  // the highlight with it. `scrollIntoView?.` because jsdom has no
  // implementation of it, the same guard `ComposerCommandMenu` carries.
  useEffect(() => {
    if (activeIndex < 0) return;
    document.getElementById(optionId(activeIndex))?.scrollIntoView?.({ block: "nearest" });
  }, [activeIndex, optionId]);

  const onKeyDown = (event: ReactKeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Enter") {
      const option = activeIndex >= 0 ? visible[activeIndex] : undefined;
      // Guarded: `activeIndex` is -1 until an arrow key moves it, and an
      // unguarded pick hands the host `undefined`.
      if (option === undefined) return;
      event.preventDefault();
      onPick(option);
      return;
    }

    const next = nextMenuIndex(activeIndex, event.key, visible.length);
    // `null` is every key this widget does not own — Tab, and every letter the
    // input itself needs.
    if (next === null) return;
    event.preventDefault();
    setActiveIndex(next);
  };

  // A non-empty query is what opens the panel; a dismissal is what closes one
  // the operator has stopped using without emptying the field. Both have to be
  // in the condition: with the query alone, the only close path is deleting
  // what you typed, and a panel over the page with no dismissal is the defect
  // `useDismissOnOutside` exists to remove.
  const expanded = query !== "" && !dismissed;
  useDismissOnOutside(expanded, rootRef, () => setDismissed(true));

  // Three rows that replace the list, and the hint strip that does not. The
  // distinction is the whole of the refining state: with results already on
  // screen the list is never blanked mid-type, it just says a newer answer is
  // coming.
  const loadingRow = pending && slow && visible.length === 0;
  const refining = pending && slow && visible.length > 0;
  const emptyRow = !pending && status === "empty";
  const errorRow = !pending && status === "error";
  const listRows = !loadingRow && !emptyRow && !errorRow;

  return (
    <div className="search-menu" ref={rootRef}>
      <input
        ref={inputRef}
        type="text"
        role="combobox"
        className="search-menu-input"
        aria-label={label}
        aria-expanded={expanded}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={activeIndex >= 0 ? optionId(activeIndex) : undefined}
        placeholder={placeholder}
        value={query}
        onChange={(event) => {
          setDismissed(false);
          setQuery(event.target.value);
          runSearch(event.target.value);
        }}
        onKeyDown={onKeyDown}
      />
      {expanded ? (
        <div className="search-menu-panel">
          {refining ? <div className="search-menu-hint">Searching…</div> : null}
          <div role="listbox" id={listId} className="search-menu-list" aria-label={label}>
            {loadingRow ? <div className="search-menu-note">Searching…</div> : null}
            {emptyRow ? (
              <div className="search-menu-note">{`No matches for “${query}”`}</div>
            ) : null}
            {errorRow ? (
              <div className="search-menu-note">
                <span>Could not search.</span>
                <button
                  type="button"
                  className="btn-secondary btn-compact search-menu-retry"
                  onClick={() => {
                    // The same words against the same function: a failed search
                    // that makes the operator retype is a second failure.
                    runSearch(query);
                    inputRef.current?.focus();
                  }}
                >
                  Retry
                </button>
              </div>
            ) : null}
            {listRows
              ? visible.map((option, index) => (
                  <div
                    key={option.id}
                    id={optionId(index)}
                    role="option"
                    aria-selected={index === activeIndex}
                    className={`search-menu-option${index === activeIndex ? " is-active" : ""}`}
                    // Mouse down, not click: a click fires after blur, and
                    // blurring the input is what closes this.
                    onMouseDown={(event) => {
                      event.preventDefault();
                      onPick(option);
                    }}
                    onMouseEnter={() => setActiveIndex(index)}
                  >
                    <span className="search-menu-option-label">{option.label}</span>
                    {option.detail === undefined ? null : (
                      <span className="search-menu-option-detail">{option.detail}</span>
                    )}
                  </div>
                ))
              : null}
            {listRows && overflow > 0 ? (
              <div className="search-menu-note">{`${overflow} more — keep typing to narrow.`}</div>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}
