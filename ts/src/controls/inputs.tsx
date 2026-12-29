/**
 * Form controls: a button, a text input, a select, a switch, a checkbox.
 *
 * Extracted from loremaker's `liquid-glass/input`, whose **behaviour** is worth
 * having — controlled/uncontrolled handling done properly, an indeterminate
 * checkbox driven through a ref because the DOM offers no attribute for it,
 * disabled semantics, labels wired to their control.
 *
 * Its **styling** was not extracted, because there was none: the source emits
 * class names that no stylesheet in that application defines. See
 * `controls.css`, which is written rather than copied.
 *
 * Every control forwards its ref. A component library that does not is one a
 * caller cannot focus, measure, or scroll to, and the omission only surfaces
 * once somebody needs it.
 */

import React, { forwardRef, useEffect, useId, useRef } from 'react';

import './inputs.css';
// `controls.css` as well: `.le-sr-only` and `.le-btn[data-consequence]` live
// there, because they are the two halves of the `consequence` mechanism and one
// of them is not a button rule.
import './inputs.css';
// `controls.css` as well: `.le-sr-only` and `.le-btn[data-consequence]` live
// there, because they are the two halves of the `consequence` mechanism and one
// of them is not a button rule.
import './controls.css';

export type ButtonVariant = 'primary' | 'ghost' | 'danger';
export type ControlSize = 'sm' | 'md';

const classes = (...parts: (string | false | undefined)[]): string =>
  parts.filter(Boolean).join(' ');

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ControlSize;
  /**
   * What this action does AND what it leaves behind, in a sentence.
   *
   * Required, with no default and no optional form. Defaulting it to the empty
   * string would make every call site compile and the requirement
   * unfalsifiable, so the type is the enumeration: `tsc --noEmit` is what walks
   * all seventeen call sites.
   *
   * The form is Frame's: "Remove the worktree (un-merged work stays on its
   * branch)" — not a restatement of the label. The test of a bad one is whether
   * deleting it loses information.
   *
   * A `string`, not a node: it has to be both the description's text and the
   * value `attr()` reads, and neither can be an element.
   */
  consequence: string;
}

/**
 * An action, with what it costs attached to it.
 *
 * `consequence` reaches the operator twice and through neither of the obvious
 * channels:
 *
 * - **`aria-describedby`** pointing at a visually-hidden `<span>` beside the
 *   button, so it is announced as a DESCRIPTION. A description is not a name
 *   (APG rules 4 and 5), and the span sits outside the button so it cannot
 *   become part of the name computation.
 * - **`data-consequence`**, which `controls.css` reads with
 *   `content: attr(data-consequence)` on `:hover` AND `:focus-visible`.
 *
 * The `title` attribute is not written at all, and that is the decision rather
 * than an omission. `title` is in the UX gate's own naming attributes, so a
 * Button that always set it would silence the accessible-name check for every
 * icon-only button in every consumer — and make a sentence about what the
 * action leaves behind into the control's name. The CSS form additionally fixes
 * `title`'s two defects: it never appears on keyboard focus, and it is not
 * reliably announced.
 *
 * The accepted limit is that a `::after` tooltip cannot escape an
 * `overflow: hidden` ancestor and will clip. It is a hint; the description is
 * the `aria-describedby`, which does not clip.
 */
export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  {
    variant = 'primary',
    size,
    className,
    type = 'button',
    consequence,
    'aria-describedby': describedBy,
    ...rest
  },
  ref,
) {
  // Per instance, never derived from the sentence: identical copy is the normal
  // case for a repeated row action, and an id built from the text produces
  // duplicate ids across a list of forty — which is invalid, and which makes
  // `getElementById` return whichever came first.
  const consequenceId = `${useId()}-consequence`;
  // An empty sentence type-checks. What must not follow is a described-by
  // resolving to an empty span: announced as the button, then a pause the
  // operator reads as a dropped word. And `[data-consequence]::after` selects on
  // presence, so an empty attribute draws an empty box on hover.
  const spoken = consequence !== '';
  // Both sources count. `Field` clones its child with its own `aria-describedby`;
  // written as a bare attribute after the spread, this component's value would
  // silently overwrite it and the hint would be announced by nothing.
  const described = [describedBy, spoken ? consequenceId : undefined].filter(Boolean).join(' ');

  // `type` defaults to "button". HTML defaults it to "submit", so a button
  // inside a form that omits it submits — which is a bug that looks like a
  // routing problem and is found by nobody until the form has one.
  return (
    <>
      <button
        {...rest}
        ref={ref}
        type={type}
        aria-describedby={described === '' ? undefined : described}
        data-consequence={spoken ? consequence : undefined}
        className={classes('le-btn', `le-btn--${variant}`, size === 'sm' && 'le-btn--sm', className)}
      />
      {spoken ? (
        <span id={consequenceId} className="le-sr-only">
          {consequence}
        </span>
      ) : null}
    </>
  );
});

export interface TextInputProps
  extends Omit<React.InputHTMLAttributes<HTMLInputElement>, 'size'> {
  invalid?: boolean;
}

export const TextInput = forwardRef<HTMLInputElement, TextInputProps>(function TextInput(
  { invalid, className, type = 'text', 'aria-invalid': ariaInvalid, ...rest },
  ref,
) {
  // Either source counts. Written as a bare attribute after the spread, the
  // component's own value silently overwrote one a parent had set — so a
  // `Field` reporting an error produced a control that announced nothing.
  // Composition failures look like this: both halves correct alone.
  const marked = invalid === true || ariaInvalid === true || ariaInvalid === 'true';

  return (
    <input
      {...rest}
      ref={ref}
      type={type}
      // Announced, not merely coloured: a red border tells a sighted user and
      // nobody else.
      aria-invalid={marked || undefined}
      className={classes('le-input', marked && 'le-input--invalid', className)}
    />
  );
});

export interface TextareaProps extends React.TextareaHTMLAttributes<HTMLTextAreaElement> {
  invalid?: boolean;
}

/**
 * A multi-line text field.
 *
 * From loregarden's `ui/Textarea.tsx`, a pass-through whose note said it was
 * "the one place a themed textarea will change when light mode lands". It lands
 * here: it wears the input's tokens, so it follows the theme, and it takes the
 * same `invalid` contract as {@link TextInput} — a `Field` error is announced on
 * a textarea exactly as on an input, not only drawn.
 */
export const Textarea = forwardRef<HTMLTextAreaElement, TextareaProps>(function Textarea(
  { invalid, className, rows = 4, 'aria-invalid': ariaInvalid, ...rest },
  ref,
) {
  const marked = invalid === true || ariaInvalid === true || ariaInvalid === 'true';
  return (
    <textarea
      {...rest}
      ref={ref}
      rows={rows}
      aria-invalid={marked || undefined}
      className={classes('le-input', 'le-textarea', marked && 'le-input--invalid', className)}
    />
  );
});

export interface SelectOption {
  value: string;
  label: string;
  disabled?: boolean;
}

export interface SelectProps extends React.SelectHTMLAttributes<HTMLSelectElement> {
  options: readonly SelectOption[];
  placeholder?: string;
}

export const Select = forwardRef<HTMLSelectElement, SelectProps>(function Select(
  { options, placeholder, className, ...rest },
  ref,
) {
  return (
    <select {...rest} ref={ref} className={classes('le-select', className)}>
      {placeholder !== undefined && (
        <option value="" disabled>
          {placeholder}
        </option>
      )}
      {options.map((option) => (
        <option key={option.value} value={option.value} disabled={option.disabled}>
          {option.label}
        </option>
      ))}
    </select>
  );
});

export interface SwitchProps
  extends Omit<React.InputHTMLAttributes<HTMLInputElement>, 'size' | 'type'> {
  size?: ControlSize;
}

export const Switch = forwardRef<HTMLInputElement, SwitchProps>(function Switch(
  { size, className, ...rest },
  ref,
) {
  return (
    <input
      {...rest}
      ref={ref}
      type="checkbox"
      // `role="switch"` rather than a styled checkbox alone: a screen reader
      // says "on/off" instead of "checked", which is what the control means.
      role="switch"
      className={classes('le-switch', size === 'sm' && 'le-switch--sm', className)}
    />
  );
});

export interface CheckboxProps
  extends Omit<React.InputHTMLAttributes<HTMLInputElement>, 'type'> {
  label?: React.ReactNode;
  /** Neither checked nor unchecked. Set through the DOM; there is no attribute. */
  indeterminate?: boolean;
}

export const Checkbox = forwardRef<HTMLInputElement, CheckboxProps>(function Checkbox(
  { label, indeterminate, className, id, ...rest },
  ref,
) {
  const own = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const node = own.current;
    if (node !== null) node.indeterminate = indeterminate ?? false;
  }, [indeterminate]);

  const attach = (node: HTMLInputElement | null): void => {
    own.current = node;
    if (typeof ref === 'function') ref(node);
    else if (ref !== null) ref.current = node;
  };

  const input = (
    <input
      {...rest}
      ref={attach}
      id={id}
      type="checkbox"
      className={classes('le-checkbox', className)}
    />
  );

  if (label === undefined) return input;

  // Wrapped in the label rather than paired by `htmlFor`, so clicking the text
  // toggles the box even when no id was given. The source required an id and
  // silently produced an unlinked label without one.
  return (
    <label className="le-checkbox-row">
      {input}
      <span>{label}</span>
    </label>
  );
});
