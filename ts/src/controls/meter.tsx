/**
 * Levels and progress: a capacity meter and a progress bar.
 *
 * `CapacityMeter` is extracted from loregarden's `ui/CapacityMeter.tsx`, whose
 * decisions are the substance and carry over intact:
 *
 * - **An unmeasured ceiling is not an empty one.** `total <= 0` draws no bar
 *   and says so in words; a bar drawn from `0 / 0` reads as "completely free".
 * - **Never colour alone.** The tone is written beside the bar as text too.
 * - **`meter`, not `progressbar`.** A level within a known range is not progress
 *   toward completion, and `aria-valuetext` carries the units.
 *
 * `ProgressBar` is new. It is the other half: work moving toward an end, which
 * may not know where its end is yet (indeterminate) and may know how many steps
 * it has without knowing how long they take.
 *
 * Both draw their fill with `progressFillStyle` (also from loregarden), which
 * scales on the compositor instead of animating width.
 */

import React, { forwardRef } from 'react';

import { progressFillStyle } from '../style/progressFill';
import './meter.css';

export type CapacityTone = 'normal' | 'tight' | 'full' | 'unknown';

const classes = (...parts: (string | false | undefined)[]): string =>
  parts.filter(Boolean).join(' ');

export interface CapacityMeterProps {
  /** What is being measured, e.g. "VRAM". Rendered, and used as the accessible name. */
  label: string;
  used: number;
  /** The ceiling. Zero or less means unmeasured — see the module note. */
  total: number;
  /** Renders an amount for display, units included. */
  format: (value: number) => string;
  /** Overrides the tone derived from the ratio. */
  tone?: CapacityTone;
  /** Said instead of the numbers when the ceiling is unmeasured. */
  unknownLabel?: string;
  /**
   * Taken by something this meter does not book. Drawn as a second, hatched
   * segment after `used`, written out beside the numbers, and counted in the
   * tone: a pool that books little on a machine already full is full.
   */
  external?: number;
  /** Names what `external` is, after its amount: "3.6 GB mapped from RAM". */
  externalLabel?: string;
  className?: string;
}

/**
 * Tone from how little is left, not how much is used. The thresholds sit where
 * the reader's answer to "can I start something?" changes.
 */
export function deriveCapacityTone(used: number, total: number): CapacityTone {
  if (total <= 0) return 'unknown';
  const free = total - used;
  if (free <= 0) return 'full';
  if (free / total < 0.25) return 'tight';
  return 'normal';
}

export function CapacityMeter({
  label,
  used,
  total,
  format,
  tone,
  unknownLabel = 'not measured',
  external = 0,
  externalLabel = 'taken elsewhere',
  className,
}: CapacityMeterProps): React.ReactElement {
  const outside = Math.max(0, external);
  const resolved = tone ?? deriveCapacityTone(used + outside, total);
  const measured = total > 0;
  // Clamped so an over-booked pool draws a full bar rather than one
  // overflowing its track.
  const toPercent = (value: number): number =>
    measured ? Math.min(100, Math.max(0, (value / total) * 100)) : 0;
  const outsideNote = outside > 0 ? `${format(outside)} ${externalLabel}` : '';
  const amounts = measured ? `${format(used)} of ${format(total)}` : unknownLabel;
  const valueText = measured && outsideNote ? `${amounts}, plus ${outsideNote}` : amounts;

  return (
    <div className={classes('le-meter', className)}>
      <div className="le-meter__head">
        <span className="le-meter__label">{label}</span>
        <span className={`le-meter__value le-meter__value--${resolved}`}>{amounts}</span>
      </div>
      <div
        className={`le-meter__track le-meter__track--${resolved}`}
        role="meter"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={measured ? total : undefined}
        aria-valuenow={measured ? used : undefined}
        aria-valuetext={valueText}
        data-tone={resolved}
      >
        {measured && outside > 0 ? (
          <span
            className="le-meter__fill le-meter__fill--external"
            style={progressFillStyle(toPercent(used + outside))}
            aria-hidden
          />
        ) : null}
        {measured ? (
          <span className="le-meter__fill" style={progressFillStyle(toPercent(used))} aria-hidden />
        ) : null}
      </div>
      {measured && outsideNote ? (
        <span className="le-meter__note">
          {/* The note wears the hatch, so it reads as that segment's key. */}
          <span className="le-meter__swatch" aria-hidden />+ {outsideNote}
        </span>
      ) : null}
    </div>
  );
}

export type ProgressTone = 'neutral' | 'ok' | 'warn' | 'crit';

export interface ProgressBarProps extends Omit<React.HTMLAttributes<HTMLDivElement>, 'children'> {
  /** What is progressing. Rendered, and used as the accessible name. */
  label: string;
  /** Done so far. Omit, or pass a non-finite value, for indeterminate. */
  value?: number;
  max?: number;
  /** Written beside the label and read to a screen reader: "Step 3 of 20 · 2 h left". */
  detail?: string;
  tone?: ProgressTone;
}

/**
 * Progress toward completion.
 *
 * Indeterminate is a state, not a zero: work that has started but cannot say
 * how far along it is draws a moving band and omits `aria-valuenow`, which is
 * how a screen reader learns the difference. A bar parked at 0% says "not
 * started", which is a different and wrong thing to say about running work.
 */
export const ProgressBar = forwardRef<HTMLDivElement, ProgressBarProps>(function ProgressBar(
  { label, value, max = 100, detail, tone = 'neutral', className, ...rest },
  ref,
) {
  const determinate = value !== undefined && Number.isFinite(value) && max > 0;
  const percent = determinate ? Math.min(100, Math.max(0, ((value as number) / max) * 100)) : 0;
  return (
    <div {...rest} ref={ref} className={classes('le-progress', tone !== 'neutral' && `le-progress--${tone}`, className)}>
      <div className="le-meter__head">
        <span className="le-meter__label">{label}</span>
        {detail ? <span className="le-meter__value">{detail}</span> : null}
      </div>
      <div
        className={classes('le-meter__track', !determinate && 'le-progress__track--indeterminate')}
        role="progressbar"
        aria-label={label}
        aria-valuemin={determinate ? 0 : undefined}
        aria-valuemax={determinate ? max : undefined}
        aria-valuenow={determinate ? value : undefined}
        aria-valuetext={detail}
        aria-busy={!determinate || undefined}
      >
        {determinate ? (
          <span className="le-meter__fill le-progress__fill" style={progressFillStyle(percent)} aria-hidden />
        ) : (
          <span className="le-progress__band" aria-hidden />
        )}
      </div>
    </div>
  );
});
