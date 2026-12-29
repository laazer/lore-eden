/**
 * The small display pieces: a labelled field, a tag, a keycap, a status dot,
 * a skeleton, and the list-surface set — Card, Item, Empty, CountBadge and
 * StatusPill.
 *
 * From loremaker's `liquid-glass/foundation`. Same story as `inputs.tsx` — the
 * markup and the semantics came across, the styling is new because the source
 * had none.
 *
 * ## Badge is Tag
 *
 * `Badge` is the name the 2026-09 reference surveys use; `Tag` is the name with
 * callers. It is exported as an alias rather than as a second component: a
 * rename would cost the same two call-site edits and additionally delete a name
 * consumers outside this repository may already import, and a second component
 * is the silent duplicate this package exists to prevent.
 *
 * ## Colour is never the only channel
 *
 * `StatusPill` tells its six members apart in three independent channels — the
 * word, the tone, and the dot or border treatment — so greyscaling the screen
 * still separates skipped from errored from pass. `Card` marks a selected row
 * with a leading-edge bar as well as a fill, because `--surface-2` against
 * `--bg` measures 1.26:1 in dark and 1.04:1 in light, against the 3:1 a non-text
 * indicator needs.
 */

import React, { forwardRef, useId } from 'react';

import './controls.css';

/**
 * The kit's status vocabulary, and the only one.
 *
 * `info` joins the four the table has defined all along: `Tone` omitted it, so
 * every caller with neutral news went to `warn`, and `StatusPill`'s queued and
 * running need it. There is deliberately no second family named
 * success/warning/danger.
 */
export type Tone = 'neutral' | 'ok' | 'info' | 'warn' | 'crit';

const classes = (...parts: (string | false | undefined)[]): string =>
  parts.filter(Boolean).join(' ');

const toneClass = (base: string, tone: Tone): string | false =>
  tone !== 'neutral' && `${base}--${tone}`;

/**
 * What {@link Field} needs to be able to set on its control.
 *
 * Named rather than left as `any`: React 19 types `element.props` as `unknown`,
 * and the cast that silences that would also silence a caller passing something
 * that cannot take an id.
 */
export interface FieldControlProps {
  id?: string;
  'aria-describedby'?: string;
  'aria-invalid'?: boolean | 'true' | 'false';
}

export interface FieldProps {
  label: React.ReactNode;
  /** Guidance below the control. Rendered as the error when `error` is set. */
  hint?: React.ReactNode;
  error?: React.ReactNode;
  children: React.ReactElement<FieldControlProps>;
  className?: string;
}

/**
 * A label, a control, and a hint — wired together.
 *
 * The wiring is the point. The control gets an id, the label points at it, and
 * the hint is referenced by `aria-describedby`, so a screen reader reads the
 * guidance as part of the field rather than as loose text somewhere nearby.
 * The source rendered the same three elements with none of those attributes.
 */
export function Field({ label, hint, error, children, className }: FieldProps): React.ReactElement {
  const generated = useId();
  const controlId = children.props.id ?? generated;
  const messageId = `${controlId}-message`;
  const message = error ?? hint;

  return (
    <div className={classes('le-field', className)}>
      <label className="le-field__label" htmlFor={controlId}>
        {label}
      </label>
      {React.cloneElement<FieldControlProps>(children, {
        id: controlId,
        'aria-describedby': message !== undefined ? messageId : undefined,
        'aria-invalid': error !== undefined ? true : children.props['aria-invalid'],
      })}
      {message !== undefined && (
        <span
          id={messageId}
          className={classes('le-field__hint', error !== undefined && 'le-field__hint--error')}
        >
          {message}
        </span>
      )}
    </div>
  );
}

export interface TagProps extends React.HTMLAttributes<HTMLSpanElement> {
  tone?: Tone;
}

export const Tag = forwardRef<HTMLSpanElement, TagProps>(function Tag(
  { tone = 'neutral', className, ...rest },
  ref,
) {
  return <span {...rest} ref={ref} className={classes('le-tag', toneClass('le-tag', tone), className)} />;
});

export interface KbdProps extends React.HTMLAttributes<HTMLElement> {}

/** A keycap. `<kbd>` because that is what the element is for. */
export const Kbd = forwardRef<HTMLElement, KbdProps>(function Kbd({ className, ...rest }, ref) {
  return <kbd {...rest} ref={ref} className={classes('le-kbd', className)} />;
});

export interface StatusDotProps extends React.HTMLAttributes<HTMLSpanElement> {
  tone?: Tone;
  /** What the colour means. Without it the dot says nothing to a screen reader. */
  label?: string;
}

export const StatusDot = forwardRef<HTMLSpanElement, StatusDotProps>(function StatusDot(
  { tone = 'neutral', label, className, ...rest },
  ref,
) {
  return (
    <span
      {...rest}
      ref={ref}
      // A bare coloured dot is invisible to anything that does not render
      // colour. With a label it is an image with alt text; without one it is
      // decoration and should be skipped rather than announced as nothing.
      role={label !== undefined ? 'img' : undefined}
      aria-label={label}
      aria-hidden={label === undefined || undefined}
      className={classes('le-dot', toneClass('le-dot', tone), className)}
    />
  );
});

export interface SkeletonProps extends React.HTMLAttributes<HTMLDivElement> {
  width?: string | number;
  height?: string | number;
}

export const Skeleton = forwardRef<HTMLDivElement, SkeletonProps>(function Skeleton(
  { width = '100%', height = '1rem', className, style, ...rest },
  ref,
) {
  return (
    <div
      {...rest}
      ref={ref}
      aria-hidden="true"
      className={classes('le-skeleton', className)}
      style={{ width, height, ...style }}
    />
  );
});

/**
 * `Badge` — the name the 2026-09 surveys use for the tinted pill.
 *
 * An alias of {@link Tag}, not a second component: `Badge === Tag` is asserted
 * by the suite, because a duplicate under the other name is the drift this
 * package exists to prevent.
 */
export { Tag as Badge };
export type { TagProps as BadgeProps };

/**
 * A value a slot was given that is actually something to render.
 *
 * `action={canOpen && <Button/>}` yields `false`, which a truthiness check and
 * an `!== undefined` check disagree about — and `body={0}` is a body that
 * `{body && …}` drops. Both are legal values of a `ReactNode` slot, so the test
 * is "is this one of the three nodes React renders nothing for", and nothing
 * else.
 */
const given = (node: React.ReactNode): boolean =>
  node !== undefined && node !== null && node !== false;

interface CardOwnProps {
  /** Draws the fill AND the leading-edge marker. Neither alone carries it. */
  selected?: boolean;
  /** Announced through `aria-disabled`, and the action does not fire. */
  disabled?: boolean;
  className?: string;
  children?: React.ReactNode;
}

/**
 * Everything the three forms share, typed against `HTMLElement` rather than
 * against a div.
 *
 * A handler typed for one element is not assignable to the same handler typed
 * for another, so three element-specific bases would make the shared attribute
 * object unspreadable onto two of the three tags. `HTMLElement` is the type all
 * three actually have in common.
 */
type CardCommonProps = CardOwnProps & Omit<React.HTMLAttributes<HTMLElement>, 'onClick'>;

/** A Card that is only a surface: no action, and therefore no tab stop. */
type CardSurfaceProps = CardCommonProps & {
  onClick?: never;
  href?: never;
};

/** A Card whose whole surface is a button. */
type CardButtonProps = CardCommonProps & {
  onClick: React.MouseEventHandler<HTMLElement>;
  href?: never;
};

/** A Card whose whole surface is a link. */
type CardLinkProps = CardCommonProps &
  Pick<React.AnchorHTMLAttributes<HTMLAnchorElement>, 'target' | 'rel' | 'download' | 'hrefLang'> & {
    href: string;
    onClick?: never;
  };

/**
 * The three forms are exclusive in the type, so the ambiguous call does not
 * compile rather than being resolved by whichever branch the implementation
 * happened to test first.
 */
export type CardProps = CardSurfaceProps | CardButtonProps | CardLinkProps;

/**
 * The list-item surface: low chrome, separated by whitespace rather than by a
 * rule.
 *
 * At rest it has no border, no shadow and no fill. Hover is `--surface-2`.
 * Selected is `--surface-2` **and** a 3px leading-edge marker in `--accent` —
 * the marker is what actually tells a sighted operator which card they are on,
 * and the fill is the reinforcement.
 *
 * There is no `error` state. A Card has no error of its own; its content does,
 * and an error-coloured card teaches the operator that the container failed.
 */
export const Card = forwardRef<HTMLElement, CardProps>(function Card(props, ref) {
  // Widened to the shape all three forms have in common. The union is what the
  // CALLER is held to — it is what makes `href` and `onClick` together fail to
  // compile — and a rest element over a three-way union produces a union of
  // rests that is spreadable onto none of the three tags.
  const { selected = false, disabled = false, className, children, onClick, href, ...rest } =
    props as CardCommonProps & { onClick?: React.MouseEventHandler<HTMLElement>; href?: string };
  const shared = {
    ...rest,
    className: classes('le-card', className),
    'data-selected': selected ? 'true' : undefined,
    'aria-disabled': disabled ? true : undefined,
    children,
  };

  if (typeof href === 'string') {
    // An anchor cannot be disabled: `disabled` is not one of its attributes and
    // a browser ignores it outright. So a disabled link Card stops being a link
    // — no href, no tab stop — rather than announcing that it is off and
    // navigating anyway.
    return (
      <a
        {...shared}
        ref={ref as React.ForwardedRef<HTMLAnchorElement>}
        href={disabled ? undefined : href}
        tabIndex={disabled ? -1 : undefined}
      />
    );
  }

  if (onClick !== undefined) {
    return (
      <button
        {...shared}
        ref={ref as React.ForwardedRef<HTMLButtonElement>}
        type="button"
        disabled={disabled}
        onClick={onClick}
      />
    );
  }

  return <div {...shared} ref={ref as React.ForwardedRef<HTMLDivElement>} />;
});

export interface ItemProps extends Omit<React.LiHTMLAttributes<HTMLLIElement>, 'onClick' | 'title'> {
  /** The row's name, and its one primary action when `href` or `onClick` is set. */
  title: React.ReactNode;
  /** Rendered inline with the title: an icon, a StatusPill, a repo name. */
  identity?: React.ReactNode;
  /** Rendered beneath the title, as a row of its own. */
  badges?: React.ReactNode;
  selected?: boolean;
  disabled?: boolean;
  href?: string;
  onClick?: React.MouseEventHandler<HTMLElement>;
}

/**
 * The list row: identity inline with the title, badges beneath it.
 *
 * The title is the primary action and the only one — it is the link or the
 * button. Secondary actions go in an overflow rather than in the row, which is
 * why the row reads at volume: the eye only ever has one target per row.
 *
 * Item does not group. Past about a dozen near-identical rows the consumer
 * groups with a count, and past about fifty it adds a filter; that is a layout
 * decision and not a primitive's.
 */
export const Item = forwardRef<HTMLLIElement, ItemProps>(function Item(
  { title, identity, badges, selected = false, disabled = false, href, onClick, className, children, ...rest },
  ref,
) {
  const titleClass = 'le-item__title';
  let action: React.ReactElement;
  if (typeof href === 'string') {
    action = (
      <a
        className={titleClass}
        href={disabled ? undefined : href}
        tabIndex={disabled ? -1 : undefined}
        aria-disabled={disabled ? true : undefined}
        onClick={onClick}
      >
        {title}
      </a>
    );
  } else if (onClick !== undefined) {
    action = (
      <button
        className={titleClass}
        type="button"
        disabled={disabled}
        aria-disabled={disabled ? true : undefined}
        onClick={onClick}
      >
        {title}
      </button>
    );
  } else {
    action = <span className={titleClass}>{title}</span>;
  }

  return (
    <li
      {...rest}
      ref={ref}
      className={classes('le-item', className)}
      data-selected={selected ? 'true' : undefined}
      aria-disabled={disabled ? true : undefined}
    >
      <div className="le-item__head">
        {given(identity) ? <span className="le-item__identity">{identity}</span> : null}
        {action}
      </div>
      {given(badges) ? (
        <div className="le-item__badges" data-item-badges="">
          {badges}
        </div>
      ) : null}
      {children}
    </li>
  );
});

export interface CountBadgeProps extends React.HTMLAttributes<HTMLSpanElement> {
  /** The number, rendered exactly — including zero, and never capped. */
  count: number;
}

/**
 * The small neutral number on a tab or a nav row.
 *
 * A count of 0 renders as `0`, dimmed; it is not hidden. Hiding a zero makes
 * "no items" and "no counter" the same picture, which is the empty-versus-broken
 * confusion one layer down.
 *
 * It renders an exact number and does not cap. A `99+` is a floor presented as a
 * count and is a sibling ticket's subject; deciding it here would pre-empt it.
 *
 * No role and no label of its own: the control it sits on carries the noun, and
 * a CountBadge that labelled itself would announce "9" twice on every tab.
 */
export const CountBadge = forwardRef<HTMLSpanElement, CountBadgeProps>(function CountBadge(
  { count, className, ...rest },
  ref,
) {
  return (
    <span {...rest} ref={ref} className={classes('le-count', className)}>
      {count}
    </span>
  );
});

export interface EmptyProps extends Omit<React.HTMLAttributes<HTMLDivElement>, 'title'> {
  /** An optional category above the title. */
  eyebrow?: React.ReactNode;
  /** What is not here. */
  title: NonNullable<React.ReactNode>;
  /**
   * What would be here, and how to get one. Required, and with no default: a
   * title-only empty state is what this primitive exists to replace, so it does
   * not compile rather than rendering.
   */
  body: NonNullable<React.ReactNode>;
  /** The one thing the operator can do about it, if there is one. */
  action?: React.ReactNode;
}

/**
 * The empty state as a primitive: a title, a body, and an action slot.
 *
 * `body` is required at the type level, which is how "a body and an action
 * slot, not only a title" becomes enforceable rather than aspirational. The
 * accepted limit is that `ReactNode` admits the empty string, so `body=""`
 * compiles; narrowing the type to exclude it would exclude every legitimate
 * node as well, and a runtime check would make `body` optional in practice —
 * the caller would ship and discover at render time that the primitive refused.
 * Whether a body would read the same on any empty list in the product is a
 * reviewer's judgment.
 *
 * No role by default: a list that is empty on first paint is content, not news.
 * A consumer whose list re-queries as the operator types passes `role="status"`
 * through.
 */
export const Empty = forwardRef<HTMLDivElement, EmptyProps>(function Empty(
  { eyebrow, title, body, action, className, children, ...rest },
  ref,
) {
  return (
    <div {...rest} ref={ref} className={classes('le-empty', className)}>
      {given(eyebrow) ? <p className="le-empty__eyebrow">{eyebrow}</p> : null}
      <p className="le-empty__title">{title}</p>
      <p className="le-empty__body">{body}</p>
      {given(action) ? (
        <div className="le-empty__action" data-empty-action="">
          {action}
        </div>
      ) : null}
      {children}
    </div>
  );
});

/**
 * StatusPill's closed vocabulary, as a runtime tuple.
 *
 * Exported so every test and every gallery state iterates the enumeration
 * itself rather than a list written beside it: a seventh member appears in all
 * of them the moment it exists, and a seventh member with no row in
 * {@link STATUS_PILL_SPECS} is a typecheck failure before that.
 */
export const STATUS_PILL_STATUSES = [
  'pass',
  'fail',
  'errored',
  'skipped',
  'running',
  'queued',
] as const;

export type StatusPillStatus = (typeof STATUS_PILL_STATUSES)[number];

/** How a pill's dot is drawn, or that it has none. */
export type StatusPillDot = 'filled' | 'hollow' | 'none';

interface StatusPillSpec {
  /** The word. Always rendered — there is no icon-only form. */
  word: string;
  tone: Tone;
  dot: StatusPillDot;
}

/**
 * The six members, each differing from the others in three channels.
 *
 * Skipped is the only dashed one and errored the only crit ring, so greyscaling
 * the screen still separates both from pass. Colour is never the only channel.
 */
const STATUS_PILL_SPECS: Record<StatusPillStatus, StatusPillSpec> = {
  pass: { word: 'Pass', tone: 'ok', dot: 'filled' },
  fail: { word: 'Fail', tone: 'crit', dot: 'filled' },
  errored: { word: 'Errored', tone: 'crit', dot: 'hollow' },
  skipped: { word: 'Skipped', tone: 'neutral', dot: 'none' },
  running: { word: 'Running', tone: 'info', dot: 'filled' },
  queued: { word: 'Queued', tone: 'info', dot: 'hollow' },
};

export interface StatusPillProps extends React.HTMLAttributes<HTMLSpanElement> {
  status: StatusPillStatus;
}

/**
 * A run's state, in a closed vocabulary.
 *
 * No `role` and no `aria-live`: a pill in a list is a label, and forty of them
 * announcing themselves is a list nobody can hear through. A surface whose pill
 * changes under the operator's eye puts the live region around the row.
 *
 * The dot is `aria-hidden`: the word already names the state, and a labelled dot
 * inside a pill announces it twice.
 */
export const StatusPill = forwardRef<HTMLSpanElement, StatusPillProps>(function StatusPill(
  { status, className, ...rest },
  ref,
) {
  const spec = STATUS_PILL_SPECS[status];
  if (spec === undefined) {
    // The union is closed at compile time; the value is not. A run record
    // deserialised from JSON carries whatever its producer wrote, and the
    // failure to prevent is the quiet one — a pill with a shape, a radius and no
    // word, which reads to a sighted operator as a state and to a screen reader
    // as nothing at all.
    throw new Error(
      `StatusPill: "${String(status)}" is not one of ${STATUS_PILL_STATUSES.join(', ')}. ` +
        'Map the producer\'s vocabulary onto this one at the boundary rather than ' +
        'rendering a pill with no word in it.',
    );
  }

  return (
    <span
      {...rest}
      ref={ref}
      className={classes('le-pill', toneClass('le-pill', spec.tone), className)}
      data-status={status}
      data-tone={spec.tone}
      data-dot={spec.dot}
    >
      {spec.dot === 'none' ? null : (
        <span
          className="le-pill__dot"
          data-pill-dot=""
          data-dot={spec.dot}
          data-pulse={status === 'running' ? 'true' : undefined}
          aria-hidden="true"
        />
      )}
      {spec.word}
    </span>
  );
});
