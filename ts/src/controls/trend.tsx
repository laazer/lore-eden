/**
 * Small trend and sequence displays: a sparkline, and a stepper of stages.
 *
 * New: neither loregarden nor loremaker has either. Both are drawn for a
 * glance, so each also says in words what it shows — a sparkline's latest
 * value and range, a stepper's current stage — because a line or a lit chip
 * means nothing to a screen reader and little to anyone who cannot separate
 * the colours.
 */

import React, { forwardRef } from 'react';

import './trend.css';

const classes = (...parts: (string | false | undefined)[]): string =>
  parts.filter(Boolean).join(' ');

export interface SparklineProps
  extends Omit<React.SVGAttributes<SVGSVGElement>, 'values' | 'format' | 'min' | 'max' | 'width' | 'height'> {
  /** Oldest first. Non-finite values are gaps, not zeros. */
  values: readonly number[];
  /** What the line is, e.g. "GPU busy". Used in the accessible summary. */
  label: string;
  /** Fixed range. Omit either end to fit the data. */
  min?: number;
  max?: number;
  /** Renders a value for the summary, e.g. `v => `${v}%``. */
  format?: (value: number) => string;
  width?: number;
  height?: number;
  /** Shades the area under the line. */
  filled?: boolean;
}

/**
 * The polyline segments for `values`, split at gaps, in a `width`×`height` box
 * with y growing downward. Exported for testing: the geometry is the part that
 * can be wrong while the picture still looks plausible.
 */
export function sparklineSegments(
  values: readonly number[],
  width: number,
  height: number,
  min?: number,
  max?: number,
): string[] {
  const finite = values.filter((v) => Number.isFinite(v));
  if (finite.length === 0) return [];
  const lo = min ?? Math.min(...finite);
  const hi = max ?? Math.max(...finite);
  const span = hi - lo;
  const stepX = values.length > 1 ? width / (values.length - 1) : 0;
  const y = (v: number): number => {
    // A flat series sits in the middle rather than on an edge, where it would
    // read as "at the minimum" or be clipped by the stroke.
    const ratio = span > 0 ? (Math.min(hi, Math.max(lo, v)) - lo) / span : 0.5;
    return +(height - ratio * height).toFixed(2);
  };
  const segments: string[] = [];
  let current: string[] = [];
  values.forEach((v, i) => {
    if (!Number.isFinite(v)) {
      if (current.length) segments.push(current.join(' '));
      current = [];
      return;
    }
    current.push(`${+(i * stepX).toFixed(2)},${y(v)}`);
  });
  if (current.length) segments.push(current.join(' '));
  return segments;
}

export const Sparkline = forwardRef<SVGSVGElement, SparklineProps>(function Sparkline(
  { values, label, min, max, format = String, width = 120, height = 28, filled = false, className, ...rest },
  ref,
) {
  const finite = values.filter((v) => Number.isFinite(v));
  const segments = sparklineSegments(values, width, height, min, max);
  const summary =
    finite.length === 0
      ? `${label}: no data yet`
      : `${label}: now ${format(finite[finite.length - 1])}, range ${format(Math.min(...finite))} to ${format(
          Math.max(...finite),
        )}`;
  return (
    <svg
      {...rest}
      ref={ref}
      className={classes('le-sparkline', className)}
      viewBox={`0 0 ${width} ${height}`}
      width={width}
      height={height}
      preserveAspectRatio="none"
      role="img"
      aria-label={summary}
    >
      {filled
        ? segments
            .filter((points) => points.includes(' '))
            .map((points) => {
              const xs = points.split(' ').map((p) => p.split(',')[0]);
              return (
                <polygon
                  key={`a${points}`}
                  className="le-sparkline__area"
                  points={`${xs[0]},${height} ${points} ${xs[xs.length - 1]},${height}`}
                />
              );
            })
        : null}
      {segments.map((points) =>
        points.includes(' ') ? (
          <polyline key={points} className="le-sparkline__line" points={points} />
        ) : (
          <circle
            key={points}
            className="le-sparkline__dot"
            cx={points.split(',')[0]}
            cy={points.split(',')[1]}
            r={1.5}
          />
        ),
      )}
    </svg>
  );
});

export type StepState = 'done' | 'current' | 'pending' | 'failed';

export interface StepperStep {
  id: string;
  label: string;
  /** A short note under the label: a duration, a count. */
  detail?: string;
}

export interface StepperProps extends Omit<React.OlHTMLAttributes<HTMLOListElement>, 'children'> {
  steps: readonly StepperStep[];
  /** The id of the stage in progress. Steps before it are done; after it, pending. */
  current?: string | null;
  /** Marks the current step as failed instead of in progress. */
  failed?: boolean;
  /** Every step done: nothing is current. */
  complete?: boolean;
  /** Names the list, e.g. "Render stages". */
  label: string;
}

/** Each step's state, from the current step's position. */
export function stepStates(
  steps: readonly StepperStep[],
  current: string | null | undefined,
  failed = false,
  complete = false,
): StepState[] {
  if (complete) return steps.map(() => 'done');
  const index = steps.findIndex((s) => s.id === current);
  return steps.map((_, i) => {
    if (index < 0) return 'pending';
    if (i < index) return 'done';
    if (i === index) return failed ? 'failed' : 'current';
    return 'pending';
  });
}

const STATE_WORDS: Record<StepState, string> = {
  done: 'done',
  current: 'in progress',
  pending: 'not started',
  failed: 'failed',
};

export const Stepper = forwardRef<HTMLOListElement, StepperProps>(function Stepper(
  { steps, current, failed = false, complete = false, label, className, ...rest },
  ref,
) {
  const states = stepStates(steps, current, failed, complete);
  return (
    <ol {...rest} ref={ref} aria-label={label} className={classes('le-stepper', className)}>
      {steps.map((step, i) => (
        <li
          key={step.id}
          className={`le-stepper__step le-stepper__step--${states[i]}`}
          aria-current={states[i] === 'current' ? 'step' : undefined}
        >
          <span className="le-stepper__marker" aria-hidden>
            {states[i] === 'done' ? '✓' : states[i] === 'failed' ? '!' : i + 1}
          </span>
          <span className="le-stepper__text">
            <span className="le-stepper__label">{step.label}</span>
            <span className="le-stepper__detail">
              {/* The state in words, for anyone the marker's colour does not reach. */}
              <span className="le-stepper__state">{STATE_WORDS[states[i]]}</span>
              {step.detail ? ` · ${step.detail}` : ''}
            </span>
          </span>
        </li>
      ))}
    </ol>
  );
});
