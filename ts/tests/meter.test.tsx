import { createRef } from 'react';
import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import {
  CapacityMeter,
  ProgressBar,
  Sparkline,
  Stepper,
  Textarea,
  deriveCapacityTone,
  sparklineSegments,
  stepStates,
} from '../src/controls';
import { progressFillStyle } from '../src/style';
import { formatBytes } from '../src/util';

const gib = (n: number): string => `${n} GB`;

describe('progressFillStyle', () => {
  it('scales instead of sizing, and clamps what it is given', () => {
    expect(progressFillStyle(50)).toEqual({ transform: 'scaleX(0.5)' });
    expect(progressFillStyle(140)).toEqual({ transform: 'scaleX(1)' });
    expect(progressFillStyle(-3)).toEqual({ transform: 'scaleX(0)' });
    expect(progressFillStyle(Number.NaN)).toEqual({ transform: 'scaleX(0)' });
  });
});

describe('formatBytes', () => {
  it('reads like a file manager, past the megabytes the source stopped at', () => {
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(40 * 1024)).toBe('40 KB');
    expect(formatBytes(1.5 * 1024 ** 2)).toBe('1.5 MB');
    // The source printed this as "10891.6 MB".
    expect(formatBytes(11420663904)).toBe('10.6 GB');
    expect(formatBytes(3 * 1024 ** 4)).toBe('3.0 TB');
  });

  it('says it does not know rather than printing NaN', () => {
    expect(formatBytes(Number.NaN)).toBe('—');
    expect(formatBytes(-1)).toBe('—');
  });
});

describe('deriveCapacityTone', () => {
  it('reads tone from what is left', () => {
    expect(deriveCapacityTone(10, 0)).toBe('unknown');
    expect(deriveCapacityTone(5, 12)).toBe('normal');
    expect(deriveCapacityTone(10, 12)).toBe('tight');
    expect(deriveCapacityTone(12, 12)).toBe('full');
  });
});

describe('CapacityMeter', () => {
  it('is a meter with its units in the value text', () => {
    render(<CapacityMeter label="VRAM" used={10} total={12} format={gib} />);
    const meter = screen.getByRole('meter', { name: 'VRAM' });
    expect(meter).toHaveAttribute('aria-valuenow', '10');
    expect(meter).toHaveAttribute('aria-valuemax', '12');
    expect(meter).toHaveAttribute('aria-valuetext', '10 GB of 12 GB');
    expect(screen.getByText('10 GB of 12 GB')).toBeInTheDocument();
  });

  it('draws no bar for an unmeasured ceiling, and says so', () => {
    const { container } = render(<CapacityMeter label="GPU" used={0} total={0} format={gib} />);
    const meter = screen.getByRole('meter', { name: 'GPU' });
    expect(meter).not.toHaveAttribute('aria-valuenow');
    expect(meter).toHaveAttribute('aria-valuetext', 'not measured');
    expect(container.querySelector('.le-meter__fill')).toBeNull();
  });

  it('counts outside use in the tone and says what it is', () => {
    render(
      <CapacityMeter label="VRAM" used={2} total={12} external={9} externalLabel="used by other apps" format={gib} />,
    );
    const meter = screen.getByRole('meter', { name: 'VRAM' });
    expect(meter).toHaveAttribute('data-tone', 'tight');
    expect(meter).toHaveAttribute('aria-valuetext', '2 GB of 12 GB, plus 9 GB used by other apps');
  });
});

describe('ProgressBar', () => {
  it('reports a determinate value with its detail', () => {
    render(<ProgressBar label="Sampling" value={3} max={20} detail="Step 3 of 20" />);
    const bar = screen.getByRole('progressbar', { name: 'Sampling' });
    expect(bar).toHaveAttribute('aria-valuenow', '3');
    expect(bar).toHaveAttribute('aria-valuemax', '20');
    expect(bar).toHaveAttribute('aria-valuetext', 'Step 3 of 20');
  });

  it('is indeterminate rather than parked at zero when it does not know', () => {
    render(<ProgressBar label="Encoding prompt" />);
    const bar = screen.getByRole('progressbar', { name: 'Encoding prompt' });
    expect(bar).not.toHaveAttribute('aria-valuenow');
    expect(bar).toHaveAttribute('aria-busy', 'true');
  });

  it('treats a non-finite value as unknown', () => {
    render(<ProgressBar label="Sampling" value={Number.NaN} />);
    expect(screen.getByRole('progressbar')).not.toHaveAttribute('aria-valuenow');
  });
});

describe('Textarea', () => {
  it('announces invalid from either source, as TextInput does', () => {
    render(
      <>
        <Textarea aria-label="a" invalid />
        <Textarea aria-label="b" aria-invalid="true" />
        <Textarea aria-label="c" />
      </>,
    );
    expect(screen.getByLabelText('a')).toHaveAttribute('aria-invalid', 'true');
    expect(screen.getByLabelText('b')).toHaveAttribute('aria-invalid', 'true');
    expect(screen.getByLabelText('c')).not.toHaveAttribute('aria-invalid');
  });

  it('forwards its ref', () => {
    const ref = createRef<HTMLTextAreaElement>();
    render(<Textarea ref={ref} aria-label="prompt" />);
    expect(ref.current).toBe(screen.getByLabelText('prompt'));
  });
});

describe('sparklineSegments', () => {
  it('maps values into the box, y growing down', () => {
    expect(sparklineSegments([0, 50, 100], 100, 10, 0, 100)).toEqual(['0,10 50,5 100,0']);
  });

  it('splits at gaps instead of drawing them as zero', () => {
    expect(sparklineSegments([1, Number.NaN, 3, 4], 30, 10, 0, 10)).toEqual(['0,9', '20,7 30,6']);
  });

  it('puts a flat series in the middle', () => {
    expect(sparklineSegments([5, 5], 10, 20)).toEqual(['0,10 10,10']);
  });

  it('clamps to a fixed range', () => {
    expect(sparklineSegments([150, -5], 10, 10, 0, 100)).toEqual(['0,0 10,10']);
  });

  it('draws nothing for no data', () => {
    expect(sparklineSegments([], 10, 10)).toEqual([]);
  });
});

describe('Sparkline', () => {
  it('says its latest value and range in words', () => {
    render(<Sparkline label="GPU busy" values={[10, 99, 40]} format={(v) => `${v}%`} />);
    expect(screen.getByRole('img', { name: 'GPU busy: now 40%, range 10% to 99%' })).toBeInTheDocument();
  });

  it('says when it has nothing yet', () => {
    render(<Sparkline label="GPU busy" values={[]} />);
    expect(screen.getByRole('img', { name: 'GPU busy: no data yet' })).toBeInTheDocument();
  });
});

describe('Stepper', () => {
  const steps = [
    { id: 'load', label: 'Load' },
    { id: 'sample', label: 'Sample', detail: '6/20' },
    { id: 'decode', label: 'Decode' },
  ];

  it('derives each state from the current step', () => {
    expect(stepStates(steps, 'sample')).toEqual(['done', 'current', 'pending']);
    expect(stepStates(steps, 'sample', true)).toEqual(['done', 'failed', 'pending']);
    expect(stepStates(steps, null)).toEqual(['pending', 'pending', 'pending']);
    expect(stepStates(steps, 'sample', false, true)).toEqual(['done', 'done', 'done']);
  });

  it('marks the current step for assistive tech and says each state in words', () => {
    render(<Stepper label="Render stages" steps={steps} current="sample" />);
    const list = screen.getByRole('list', { name: 'Render stages' });
    const items = within(list).getAllByRole('listitem');
    expect(items[1]).toHaveAttribute('aria-current', 'step');
    expect(items[0]).toHaveTextContent('done');
    expect(items[1]).toHaveTextContent('in progress · 6/20');
    expect(items[2]).toHaveTextContent('not started');
  });
});
