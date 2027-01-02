import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';

import React, { useState } from 'react';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import tinycolor from 'tinycolor2';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  ColorArea,
  ColorPicker,
  ColorSwatch,
  DirectionSelector,
  HexInput,
  UiColorPicker,
  defaultUiColorPairs,
  uiColorPair,
  type ColorPickerValue,
} from '../src/controls';
import { UI_PAIR_CONTRAST_FLOOR, contrastRatio } from '../src/style/color';
import { tokenSpecs } from '../src/tokens/specs';

/**
 * The colour control. Carried from blobert's `components/ColorPicker/` tests —
 * `HexInput`, `ColorSwatch`, `DirectionSelector`, `SingleColorMode`,
 * `GradientMode`, `ColorPickerUniversal` and its adversarial suite — adapted
 * where the API changed (no `mode`/`onModeChange`; the mode components are the
 * picker in that mode). Image-mode cases stayed behind with image mode.
 *
 * Dropped: one assertion that a disabled swatch carried `opacity` in its inline
 * style. That is a style string, which this kit's tests do not assert.
 *
 * The final `describe` is new: the defects the extraction exposed, each failing
 * against the source.
 */

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const stubClipboard = (readText = ''): { write: ReturnType<typeof vi.fn> } => {
  const write = vi.fn().mockResolvedValue(undefined);
  vi.stubGlobal('navigator', {
    clipboard: { writeText: write, readText: vi.fn().mockResolvedValue(readText) },
  });
  return { write };
};

const single = (color: string): ColorPickerValue => ({ type: 'single', color });
const gradient = (colorA = 'ff0000', colorB = '0000ff'): ColorPickerValue => ({
  type: 'gradient',
  colorA,
  colorB,
  direction: 'horizontal',
});

describe('HexInput', () => {
  it('renders hex input with current value', () => {
    render(<HexInput value="ff0000" onChange={vi.fn()} />);
    expect((screen.getByPlaceholderText('RRGGBB') as HTMLInputElement).value).toBe('ff0000');
  });

  it('calls onChange when hex text input changes', () => {
    const onChange = vi.fn();
    render(<HexInput value="ff0000" onChange={onChange} />);
    fireEvent.change(screen.getByPlaceholderText('RRGGBB'), { target: { value: '00ff00' } });
    expect(onChange).toHaveBeenCalledWith('00ff00');
  });

  it('sanitizes hex value on blur', () => {
    const onChange = vi.fn();
    render(<HexInput value="gg0000" onChange={onChange} />);
    fireEvent.blur(screen.getByPlaceholderText('RRGGBB'));
    expect(onChange).toHaveBeenCalledWith('');
  });

  it('accepts hex with # prefix and removes it', () => {
    const onChange = vi.fn();
    render(<HexInput value="ff0000" onChange={onChange} />);
    fireEvent.change(screen.getByPlaceholderText('RRGGBB'), { target: { value: '#00ff00' } });
    expect(onChange).toHaveBeenCalledWith('00ff00');
  });

  it('converts input to lowercase', () => {
    const onChange = vi.fn();
    render(<HexInput value="ff0000" onChange={onChange} />);
    fireEvent.change(screen.getByPlaceholderText('RRGGBB'), { target: { value: 'FF00FF' } });
    expect(onChange).toHaveBeenCalledWith('ff00ff');
  });

  it('renders a native colour input', () => {
    render(<HexInput value="ff0000" onChange={vi.fn()} />);
    const colorInput = document.querySelector('input[type="color"]') as HTMLInputElement;
    expect(colorInput).toBeInTheDocument();
    expect(colorInput).toHaveAttribute('title', 'Pick color');
    expect(colorInput.value).toBe('#ff0000');
  });

  it('disables all inputs when disabled prop is true', () => {
    render(<HexInput value="ff0000" onChange={vi.fn()} disabled />);
    expect((screen.getByPlaceholderText('RRGGBB') as HTMLInputElement).disabled).toBe(true);
    for (const button of screen.getAllByRole('button')) expect(button).toBeDisabled();
  });

  it('renders label when provided', () => {
    render(<HexInput value="ff0000" onChange={vi.fn()} label="Primary Color" />);
    expect(screen.getByText('Primary Color')).toBeInTheDocument();
  });

  it('shows a copy button', () => {
    render(<HexInput value="ff0000" onChange={vi.fn()} />);
    expect(screen.getByRole('button', { name: /copy/i })).toBeInTheDocument();
  });

  it('copies the value when the copy button is clicked', async () => {
    const { write } = stubClipboard();
    const onCopy = vi.fn();
    render(<HexInput value="ff0000" onChange={vi.fn()} onCopy={onCopy} />);
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /copy/i }));
    });
    expect(write).toHaveBeenCalledWith('#ff0000');
    expect(onCopy).toHaveBeenCalledWith(true);
  });

  it('updates when value changes', () => {
    const onChange = vi.fn();
    const { rerender } = render(<HexInput value="ff0000" onChange={onChange} />);
    rerender(<HexInput value="00ff00" onChange={onChange} />);
    expect((screen.getByPlaceholderText('RRGGBB') as HTMLInputElement).value).toBe('00ff00');
  });

  it('pastes a hex recovered from surrounding text', async () => {
    stubClipboard('🎨 #C0FFEE');
    const onChange = vi.fn();
    render(<HexInput value="ff0000" onChange={onChange} />);
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /paste/i }));
    });
    expect(onChange).toHaveBeenCalledWith('c0ffee');
  });

  it('leaves the value alone when the clipboard holds no colour', async () => {
    stubClipboard('not a colour');
    const onChange = vi.fn();
    render(<HexInput value="ff0000" onChange={onChange} />);
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /paste/i }));
    });
    expect(onChange).not.toHaveBeenCalled();
  });
});

describe('ColorSwatch', () => {
  it('renders the colour as its background', () => {
    const { container } = render(<ColorSwatch color="ff0000" />);
    const swatch = container.querySelector("[style*='background-color']");
    expect(swatch?.getAttribute('style')).toContain('rgb(255, 0, 0)');
  });

  it('renders label when provided', () => {
    render(<ColorSwatch color="ff0000" label="Body Color" />);
    expect(screen.getByText('Body Color')).toBeInTheDocument();
  });

  it('is clickable when onClick is provided', () => {
    const onClick = vi.fn();
    render(<ColorSwatch color="ff0000" onClick={onClick} />);
    fireEvent.click(screen.getByRole('button'));
    expect(onClick).toHaveBeenCalled();
  });

  it('is not clickable when disabled', () => {
    render(<ColorSwatch color="ff0000" onClick={vi.fn()} disabled />);
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });

  it('handles various hex colours', () => {
    const { rerender, container } = render(<ColorSwatch color="00ff00" />);
    expect(container.querySelector("[style*='background-color']")?.getAttribute('style')).toContain('rgb(0, 255, 0)');
    rerender(<ColorSwatch color="0000ff" />);
    expect(container.querySelector("[style*='background-color']")?.getAttribute('style')).toContain('rgb(0, 0, 255)');
  });
});

describe('DirectionSelector', () => {
  const buttonsOf = (): HTMLElement[] =>
    within(screen.getByRole('group', { name: 'Gradient direction' })).getAllByRole('button');

  it('renders three direction buttons', () => {
    render(<DirectionSelector direction="horizontal" onChange={vi.fn()} />);
    expect(buttonsOf()).toHaveLength(3);
  });

  it('marks current direction as pressed', () => {
    render(<DirectionSelector direction="vertical" onChange={vi.fn()} />);
    const buttons = buttonsOf();
    expect(buttons[1]).toHaveAttribute('aria-pressed', 'true');
    expect(buttons[0]).toHaveAttribute('aria-pressed', 'false');
    expect(buttons[2]).toHaveAttribute('aria-pressed', 'false');
  });

  it('calls onChange when a direction button is clicked', () => {
    const onChange = vi.fn();
    render(<DirectionSelector direction="horizontal" onChange={onChange} />);
    fireEvent.click(buttonsOf()[1]);
    expect(onChange).toHaveBeenCalledWith('vertical');
  });

  it('renders direction label', () => {
    render(<DirectionSelector direction="horizontal" onChange={vi.fn()} />);
    expect(screen.getByText('Direction')).toBeInTheDocument();
  });

  it('disables all buttons when disabled', () => {
    render(<DirectionSelector direction="horizontal" onChange={vi.fn()} disabled />);
    for (const button of buttonsOf()) expect(button).toBeDisabled();
  });

  it('updates pressed state when direction changes', () => {
    const { rerender } = render(<DirectionSelector direction="horizontal" onChange={vi.fn()} />);
    expect(buttonsOf()[0]).toHaveAttribute('aria-pressed', 'true');
    rerender(<DirectionSelector direction="radial" onChange={vi.fn()} />);
    expect(buttonsOf()[2]).toHaveAttribute('aria-pressed', 'true');
    expect(buttonsOf()[0]).toHaveAttribute('aria-pressed', 'false');
  });

  it('renders direction symbols', () => {
    const { container } = render(<DirectionSelector direction="horizontal" onChange={vi.fn()} />);
    expect(container.textContent).toContain('→');
    expect(container.textContent).toContain('↓');
    expect(container.textContent).toContain('◯');
  });
});

describe('ColorPicker in single mode', () => {
  it('renders the hex field with the current colour', () => {
    render(<ColorPicker value={single('00ff00')} onChange={vi.fn()} />);
    expect((screen.getByPlaceholderText('RRGGBB') as HTMLInputElement).value).toBe('00ff00');
  });

  it('marks the Color tab pressed', () => {
    render(<ColorPicker value={single('ff0000')} onChange={vi.fn()} />);
    expect(screen.getByRole('button', { name: 'Color', pressed: true })).toBeInTheDocument();
  });

  it('emits a single value when the hex text changes', () => {
    const onChange = vi.fn();
    render(<ColorPicker value={single('ff0000')} onChange={onChange} />);
    fireEvent.change(screen.getByPlaceholderText('RRGGBB'), { target: { value: '00ff00' } });
    expect(onChange).toHaveBeenCalledWith({ type: 'single', color: '00ff00' });
  });

  it('renders copy button', () => {
    render(<ColorPicker value={single('ff0000')} onChange={vi.fn()} />);
    expect(screen.getByRole('button', { name: /copy/i })).toBeInTheDocument();
  });

  it('disables every control when disabled', () => {
    render(<ColorPicker value={single('ff0000')} onChange={vi.fn()} disabled />);
    expect((screen.getByPlaceholderText('RRGGBB') as HTMLInputElement).disabled).toBe(true);
    expect(screen.getByRole('button', { name: 'Color' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Gradient' })).toBeDisabled();
  });

  it('renders the picker label', () => {
    render(<ColorPicker value={single('ff0000')} onChange={vi.fn()} label="Pick a color" />);
    expect(screen.getByRole('group', { name: 'Pick a color' })).toBeInTheDocument();
  });

  it('hides the mode tabs when only one mode is offered', () => {
    render(<ColorPicker value={single('ff0000')} onChange={vi.fn()} modes={['single']} />);
    expect(screen.queryByRole('group', { name: /color picker mode/i })).not.toBeInTheDocument();
    expect(screen.getByPlaceholderText('RRGGBB')).toBeInTheDocument();
  });
});

describe('ColorPicker in gradient mode', () => {
  it('renders two hex fields with the gradient colours', () => {
    render(<ColorPicker value={gradient('ff0000', '00ff00')} onChange={vi.fn()} />);
    const inputs = screen.getAllByPlaceholderText('RRGGBB') as HTMLInputElement[];
    expect(inputs.map((i) => i.value)).toEqual(['ff0000', '00ff00']);
  });

  it('emits the whole gradient when either colour changes', () => {
    const onChange = vi.fn();
    render(<ColorPicker value={gradient()} onChange={onChange} />);
    const inputs = screen.getAllByPlaceholderText('RRGGBB');
    fireEvent.change(inputs[0], { target: { value: 'ffff00' } });
    expect(onChange).toHaveBeenLastCalledWith({ ...gradient(), colorA: 'ffff00' });
    fireEvent.change(inputs[1], { target: { value: '00ff00' } });
    expect(onChange).toHaveBeenLastCalledWith({ ...gradient(), colorB: '00ff00' });
  });

  it('emits the gradient with a new direction', () => {
    const onChange = vi.fn();
    render(<ColorPicker value={gradient()} onChange={onChange} />);
    fireEvent.click(screen.getByRole('button', { name: 'Vertical' }));
    expect(onChange).toHaveBeenCalledWith({ ...gradient(), direction: 'vertical' });
  });

  it('labels both colours and the direction', () => {
    render(<ColorPicker value={gradient()} onChange={vi.fn()} />);
    expect(screen.getByText('From Color')).toBeInTheDocument();
    expect(screen.getByText('To Color')).toBeInTheDocument();
    expect(screen.getByText('Direction')).toBeInTheDocument();
  });

  it('disables both fields when disabled', () => {
    render(<ColorPicker value={gradient()} onChange={vi.fn()} disabled />);
    for (const input of screen.getAllByPlaceholderText('RRGGBB')) expect(input).toBeDisabled();
  });

  it('shows copy buttons for both colours', () => {
    render(<ColorPicker value={gradient()} onChange={vi.fn()} />);
    expect(screen.getAllByRole('button', { name: /copy/i })).toHaveLength(2);
  });
});

describe('ColorPicker switching modes', () => {
  function Harness({ initial }: { initial: ColorPickerValue }): React.ReactElement {
    const [value, setValue] = useState(initial);
    return <ColorPicker value={value} onChange={setValue} />;
  }

  const clickMode = (name: string): void => {
    const modes = screen.getByRole('group', { name: /color picker mode/i });
    fireEvent.click(within(modes).getByRole('button', { name }));
  };

  it('preserves the inactive mode value across a round trip', () => {
    // The source's version of this test needed the parent to keep one state per
    // mode. Holding one value is enough here.
    render(<Harness initial={single('ff0000')} />);
    clickMode('Gradient');
    const [a, b] = screen.getAllByPlaceholderText('RRGGBB');
    fireEvent.change(a, { target: { value: '111111' } });
    fireEvent.change(b, { target: { value: '222222' } });
    clickMode('Color');
    expect((screen.getByPlaceholderText('RRGGBB') as HTMLInputElement).value).toBe('ff0000');
    clickMode('Gradient');
    const values = (screen.getAllByPlaceholderText('RRGGBB') as HTMLInputElement[]).map((i) => i.value);
    expect(values).toEqual(['111111', '222222']);
  });

  it('does not emit when the active mode is pressed again', () => {
    const onChange = vi.fn();
    render(<ColorPicker value={single('ff0000')} onChange={onChange} />);
    clickMode('Color');
    expect(onChange).not.toHaveBeenCalled();
  });
});

describe('ColorPicker — malformed values at runtime', () => {
  // From the source's adversarial suite: a value that slipped past the types
  // (parsed JSON, a stale store) must not crash the picker.
  it.each([
    ['missing color', { type: 'single' }],
    ['null color', { type: 'single', color: null }],
    ['numeric color', { type: 'single', color: 16711680 }],
  ])('renders the single field with %s', (_what, value) => {
    render(<ColorPicker value={value as unknown as ColorPickerValue} onChange={vi.fn()} />);
    expect((screen.getByPlaceholderText('RRGGBB') as HTMLInputElement).value).toBe('');
  });

  it('renders the gradient with missing fields', () => {
    const value = { type: 'gradient', colorA: null } as unknown as ColorPickerValue;
    render(<ColorPicker value={value} onChange={vi.fn()} />);
    expect(screen.getAllByPlaceholderText('RRGGBB')).toHaveLength(2);
  });

  it.each([
    ['missing', { color: 'ff0000' }],
    ['a wrong string', { type: 'color', color: 'ff0000' }],
    ['null', { type: null, color: 'ff0000' }],
    ['a number', { type: 1, color: 'ff0000' }],
  ])('does not throw when the type tag is %s', (_what, value) => {
    expect(() =>
      render(<ColorPicker value={value as unknown as ColorPickerValue} onChange={vi.fn()} />),
    ).not.toThrow();
  });

  it('emits a well-formed value from a malformed one', () => {
    const onChange = vi.fn();
    render(<ColorPicker value={{ type: 'color' } as unknown as ColorPickerValue} onChange={onChange} />);
    fireEvent.click(screen.getByRole('button', { name: 'Gradient' }));
    expect(onChange).toHaveBeenCalledWith({ type: 'gradient', colorA: '', colorB: '', direction: 'horizontal' });
  });
});

describe('ColorPickerValue — the mode and its data cannot disagree', () => {
  it('rejects an impossible pairing at compile time', () => {
    // `tsc --noEmit` covers this file; each directive fails the typecheck if
    // the line under it ever compiles.
    // @ts-expect-error a single colour has no colorA
    const a: ColorPickerValue = { type: 'single', colorA: 'ff0000' };
    // @ts-expect-error a gradient needs both colours and a direction
    const b: ColorPickerValue = { type: 'gradient', color: 'ff0000' };
    // @ts-expect-error there is no image mode here
    const c: ColorPickerValue = { type: 'image', file: null };
    expect([a, b, c]).toHaveLength(3);
  });

  it('narrows exhaustively on type', () => {
    const describeValue = (v: ColorPickerValue): string => {
      switch (v.type) {
        case 'single':
          return v.color;
        case 'gradient':
          return `${v.colorA}-${v.colorB}-${v.direction}`;
        default: {
          const unreachable: never = v;
          return unreachable;
        }
      }
    };
    expect(describeValue(single('ff0000'))).toBe('ff0000');
    expect(describeValue(gradient())).toBe('ff0000-0000ff-horizontal');
  });
});

describe('color.css follows the theme', () => {
  // jsdom applies no imported stylesheet, so the evidence that the control
  // follows the theme is the sheet itself: nothing it sets is a fixed colour,
  // and every custom property it reads is one the token table defines — which
  // is what the light overrides are written against.
  const sheet = readFileSync(resolve(__dirname, '..', 'src', 'controls', 'color.css'), 'utf8')
    .replace(/\/\*[\s\S]*?\*\//g, '');

  it('contains no literal colour', () => {
    expect(sheet).not.toMatch(/#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?)\(/);
  });

  it('reads only tokens the table defines', () => {
    const defined = new Set(Object.values(tokenSpecs).map((spec) => spec.css));
    const used = [...sheet.matchAll(/var\((--[a-z0-9-]+)\)/g)].map((m) => m[1]);
    expect(used.length).toBeGreaterThan(0);
    expect(used.filter((name) => !defined.has(name))).toEqual([]);
  });
});

describe('defects the extraction exposed', () => {
  it('switching mode emits a value of the new mode, converted from the current colour', () => {
    // Source: the tab only called `onModeChange`; the value stayed a single
    // colour, and the picker rendered no panel at all until the parent built a
    // gradient itself.
    const onChange = vi.fn();
    render(<ColorPicker value={single('34d77f')} onChange={onChange} />);
    fireEvent.click(screen.getByRole('button', { name: 'Gradient' }));
    expect(onChange).toHaveBeenCalledWith({
      type: 'gradient',
      colorA: '34d77f',
      colorB: '34d77f',
      direction: 'horizontal',
    });
  });

  it('copy writes nothing for a half-typed value, and lower case for a whole one', async () => {
    // Source: `#${hex.toUpperCase()}` of the field — `#FF` for a partial,
    // `#FF0000` for a whole one.
    const { write } = stubClipboard();
    const { rerender } = render(<ColorPicker value={single('ff')} onChange={vi.fn()} />);
    expect(screen.getByRole('button', { name: /copy/i })).toBeDisabled();
    rerender(<ColorPicker value={single('ff0000')} onChange={vi.fn()} />);
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /copy/i }));
    });
    expect(write).toHaveBeenCalledWith('#ff0000');
  });

  it('blur recovers the hex from pasted CSS instead of stripping it into another colour', () => {
    // Source: sanitize alone, so `color: #ff0000` became `cff000`.
    const onChange = vi.fn();
    render(<HexInput value="color: #ff0000" onChange={onChange} />);
    fireEvent.blur(screen.getByPlaceholderText('RRGGBB'));
    expect(onChange).toHaveBeenCalledWith('ff0000');
  });

  it.each(['', 'fff'])('an empty or partial value (%j) renders no colour', (color) => {
    // Source: black for empty, and white for a half-typed `fff`.
    const { container } = render(<ColorSwatch color={color} />);
    expect(container.querySelector("[style*='background-color']")).toBeNull();
    expect(screen.getByRole('img', { name: 'No colour' })).toBeInTheDocument();
  });

  it('labels are wired to their controls', () => {
    // Source: loose <div> labels, and direction buttons named by their glyph.
    render(<ColorPicker value={gradient()} onChange={vi.fn()} />);
    expect(screen.getByLabelText('From Color')).toHaveValue('ff0000');
    expect(screen.getByRole('button', { name: 'Radial' })).toBeInTheDocument();
  });
});

describe('review findings on the extraction', () => {
  it.each([
    ['an rgb triple', '12, 34, 56'],
    ['an rgb() call', 'rgb(12, 34, 56)'],
    ['a run longer than six', 'deadbeef00'],
    ['a six-letter word in prose', 'a decade ago'],
  ])('blur does not invent a colour from %s', (_what, typed) => {
    // Before: sanitize fallback stored `123456`, `b12345`, `deadbe`, `decade`.
    const onChange = vi.fn();
    render(<HexInput value={typed} onChange={onChange} />);
    fireEvent.blur(screen.getByPlaceholderText('RRGGBB'));
    expect(onChange).toHaveBeenCalledWith('');
  });

  it.each([['#FF0000'], ['ff0000'], ['"ff0000"'], ['color: #ff0000;']])(
    'blur keeps a colour the text is or plainly holds (%j)',
    (typed) => {
      const onChange = vi.fn();
      render(<HexInput value={typed} onChange={onChange} />);
      fireEvent.blur(screen.getByPlaceholderText('RRGGBB'));
      if (typed === 'ff0000') expect(onChange).not.toHaveBeenCalled();
      else expect(onChange).toHaveBeenCalledWith('ff0000');
    },
  );

  it.each([['ff0000'], ['']])('blur emits nothing when it settles to the same value (%j)', (color) => {
    const onChange = vi.fn();
    render(<ColorPicker value={single(color)} onChange={onChange} />);
    fireEvent.blur(screen.getByPlaceholderText('RRGGBB'));
    expect(onChange).not.toHaveBeenCalled();
  });

  it('a paste that resolves after a direction change keeps that direction', async () => {
    let resolveRead: (text: string) => void = () => undefined;
    vi.stubGlobal('navigator', {
      clipboard: {
        writeText: vi.fn(),
        readText: vi.fn(
          () =>
            new Promise<string>((resolve) => {
              resolveRead = resolve;
            }),
        ),
      },
    });
    const seen: ColorPickerValue[] = [];
    function Harness(): React.ReactElement {
      const [value, setValue] = useState(gradient());
      seen.push(value);
      return <ColorPicker value={value} onChange={setValue} />;
    }
    render(<Harness />);
    fireEvent.click(screen.getAllByRole('button', { name: 'Paste' })[0]!);
    fireEvent.click(screen.getByRole('button', { name: 'Vertical' }));
    await act(async () => {
      resolveRead('#123456');
    });
    expect(seen.at(-1)).toEqual({ type: 'gradient', colorA: '123456', colorB: '0000ff', direction: 'vertical' });
  });

  it('forgets what each mode held when the parent replaces the value', () => {
    const onChange = vi.fn();
    const { rerender } = render(<ColorPicker value={gradient('111111', '222222')} onChange={onChange} />);
    fireEvent.click(screen.getByRole('button', { name: 'Color' }));
    // The parent ignores that and, later, sets a colour of its own.
    rerender(<ColorPicker value={single('abcdef')} onChange={onChange} />);
    onChange.mockClear();
    fireEvent.click(screen.getByRole('button', { name: 'Gradient' }));
    expect(onChange).toHaveBeenCalledWith({
      type: 'gradient',
      colorA: 'abcdef',
      colorB: 'abcdef',
      direction: 'horizontal',
    });
  });

  it('still remembers across a round trip the parent only echoed', () => {
    function Harness(): React.ReactElement {
      const [value, setValue] = useState(gradient('111111', '222222'));
      // A parent that copies the value it is given, rather than storing it.
      return <ColorPicker value={value} onChange={(v) => setValue({ ...v })} />;
    }
    render(<Harness />);
    fireEvent.click(screen.getByRole('button', { name: 'Color' }));
    fireEvent.click(screen.getByRole('button', { name: 'Gradient' }));
    const values = (screen.getAllByPlaceholderText('RRGGBB') as HTMLInputElement[]).map((i) => i.value);
    expect(values).toEqual(['111111', '222222']);
  });

  it('names each native picker from its field', () => {
    render(<ColorPicker value={gradient()} onChange={vi.fn()} />);
    const titles = Array.from(document.querySelectorAll('input[type="color"]')).map((i) => i.getAttribute('title'));
    expect(titles).toEqual(['From Color picker', 'To Color picker']);
  });
});


/* ────────────────────────────────────────────────────────────────────────
 * lor-what-new-75 — the area, alpha, swatches, the eyedropper seam and the
 * five states.
 *
 * Written at the `test-design` stage, before the implementation; everything
 * below this line is red until `color.tsx` grows the area and the props. Spec
 * artifact `27a3397e-2abc-47a8-917e-3d5422da358e`. `colorArea.test.tsx` owns
 * R3 and R5 in detail and `colorPair.test.tsx` owns R6-R9; this file covers
 * what only the assembled picker can answer.
 *
 * DECIDED HERE, AND REPORTED AS A SPEC GAP: the area renders in **single**
 * mode only. The spec says "ColorPicker gains the area" without saying what a
 * gradient's two stops do with one plane, and no acceptance criterion reaches
 * gradient mode. A stop still takes an eight-digit hex by hand. If a person
 * wants the area per stop, that is a follow-up, not a silent reinterpretation
 * of this one.
 * ──────────────────────────────────────────────────────────────────────── */

const pickerSource = (): string =>
  readFileSync(resolve(__dirname, '..', 'src', 'controls', 'color.tsx'), 'utf8');

/**
 * Every `.ts`/`.tsx` under `src` with its text, read ONCE at module scope.
 * The tree-wide checks below filter on this text and parse nothing; reading
 * the tree per test, or running a parser over it, is how a suite stops
 * finishing inside its per-test ceiling.
 */
const SRC_TEXT: [string, string][] = (() => {
  const out: [string, string][] = [];
  const walk = (dir: string): void => {
    for (const entry of readdirSync(dir)) {
      const full = join(dir, entry);
      if (statSync(full).isDirectory()) walk(full);
      else if (/\.tsx?$/.test(entry)) out.push([full, readFileSync(full, 'utf8')]);
    }
  };
  walk(resolve(__dirname, '..', 'src'));
  return out;
})();

/** The focusable controls of the rendered picker, in document order. */
function focusOrder(): string[] {
  const selector = 'input, button, [tabindex="0"]';
  return Array.from(document.querySelectorAll<HTMLElement>(selector)).map(
    (element) =>
      element.getAttribute('aria-label') ??
      element.getAttribute('placeholder') ??
      element.getAttribute('title') ??
      element.textContent ??
      '',
  );
}

describe('R1 — the value model carries alpha as a byte', () => {
  it('an eight-digit colour round-trips through the field', () => {
    const onChange = vi.fn();
    render(<ColorPicker value={single('34d77f80')} onChange={onChange} modes={['single']} />);
    expect(screen.getByPlaceholderText('RRGGBB')).toHaveValue('34d77f80');
  });

  it('emits eight digits when the alpha slider moves, and six when it returns to opaque', () => {
    function Host(): React.ReactElement {
      const [value, setValue] = useState<ColorPickerValue>(single('34d77f'));
      return (
        <>
          <ColorPicker value={value} onChange={setValue} modes={['single']} />
          <output>{value.type === 'single' ? value.color : ''}</output>
        </>
      );
    }
    render(<Host />);
    const alpha = screen.getByRole('slider', { name: /alpha/i });
    // CORRECTED BY lor-what-new-75 `implement`: the two expectations were the
    // literals `'34d77ffe'` and `'34d77f'`, i.e. the RGB half preserved byte
    // for byte. The area holds HSV as INTEGER working state — which is what
    // `aria-valuenow` reports and what `colorArea.test.tsx` pins in eight
    // places, including "dragging value to black and back returns the original
    // colour" — and `34d77f` is hue 147.607, saturation 75.81%, brightness
    // 84.31%, so the integer point `(148, 76, 84)` reconstructs as `33d67f`.
    // The two files cannot both be satisfied: one demands re-derivation from
    // the rounded point, the other demands preservation. R1 and R5.2 settle it
    // for re-derivation ("HSV is held as working state, seeded from the
    // value"), so the expectation is recomputed here the way the area suite
    // recomputes it. What this test is actually for — eight digits when
    // translucent, six when opaque — is unchanged and is what the shape of
    // these two strings pins.
    const seeded = tinycolor('34d77f').toHsv();
    const reseated = tinycolor({
      h: Math.round(seeded.h),
      s: Math.round(seeded.s * 100) / 100,
      v: Math.round(seeded.v * 100) / 100,
    }).toHex();
    fireEvent.keyDown(alpha, { key: 'ArrowLeft' });
    expect(screen.getByText(`${reseated}fe`)).toBeInTheDocument();
    fireEvent.keyDown(alpha, { key: 'ArrowRight' });
    // R1.3: opaque has one spelling, and it is six digits.
    expect(screen.getByText(reseated)).toBeInTheDocument();
  });

  it('ColorSwatch renders a translucent colour over the checkerboard, not as an opaque one (R1.4)', () => {
    render(<ColorSwatch color="34d77f80" />);
    const chip = screen.getByRole('img', { name: '#34d77f80' });
    expect(chip.className).toContain('le-color-swatch--alpha');
    expect(chip.className).not.toContain('le-color-swatch--empty');
  });

  it('ColorSwatch leaves an opaque colour alone', () => {
    render(<ColorSwatch color="34d77f" />);
    const chip = screen.getByRole('img', { name: '#34d77f' });
    expect(chip.className).not.toContain('le-color-swatch--alpha');
  });

  it('a seven-digit value is still no colour at all', () => {
    render(<ColorSwatch color="34d77f8" />);
    expect(screen.getByRole('img', { name: 'No colour' }).className).toContain('le-color-swatch--empty');
  });
});

describe('R3.6 — the tab order of the assembled picker', () => {
  it('runs saturation, brightness, hue, alpha, hex, Copy, Paste', () => {
    // jsdom implements no tab order, so this is the DOCUMENT ORDER of the
    // focusable controls plus each being focusable — which is what the
    // browser traverses. The traversal itself is not measured here.
    render(<ColorPicker value={single('34d77f')} onChange={vi.fn()} modes={['single']} />);
    const order = focusOrder();
    const wanted = ['Saturation', 'Brightness', 'Hue', 'Alpha', 'RRGGBB', 'Copy', 'Paste'];
    const positions = wanted.map((name) =>
      order.findIndex((label) => label.toLowerCase().includes(name.toLowerCase())),
    );
    expect(positions.filter((index) => index === -1)).toEqual([]);
    expect(positions).toEqual([...positions].sort((a, b) => a - b));
  });
});

describe('R4 — the picker is scoped to content colour', () => {
  it('says so in its own doc comment, and names UiColorPicker as the UI surface (R4.1)', () => {
    const comments = pickerSource().match(/\/\*\*[\s\S]*?\*\//g)?.join('\n') ?? '';
    expect(comments).toMatch(/content colour|content color/i);
    expect(comments).toMatch(/UiColorPicker/);
  });

  it('and so does README §Colour', () => {
    const readme = readFileSync(resolve(__dirname, '..', 'README.md'), 'utf8');
    const section = readme.slice(readme.indexOf('\n### Colour\n'));
    const body = section.slice(0, section.indexOf('\n### ', 1));
    expect(body).toMatch(/content colour|content color/i);
    expect(body).toMatch(/UiColorPicker/);
    expect(body).toMatch(/UI_PAIR_CONTRAST_FLOOR|4\.5/);
    expect(body).toMatch(/six or eight|eight hex digits|hex8/i);
  });

  it('no shipped surface puts the free area under text — VACUOUSLY TRUE, and said so (R4.3)', () => {
    // READ THIS BEFORE BELIEVING IT. There are no `ColorPicker` call sites in
    // `ts/src` at all, so the clause "no shipped surface uses the free area
    // for a colour that will have text on it" is true by having nothing to
    // check. The assertion below is the *vacuity*, not the behaviour: it
    // fails the day somebody adds a call site, which is the day a real check
    // becomes possible and this test must be rewritten rather than deleted.
    const callers = SRC_TEXT.filter(
      ([file, text]) =>
        !/controls\/(color|colorArea|colorPair)\.tsx?$/.test(file) &&
        /<ColorPicker[\s/>]/.test(text),
    ).map(([file]) => file);
    expect(callers).toEqual([]);
  });

  it('importing colorPair does not pull in colorArea (R4.2)', () => {
    const pair = readFileSync(resolve(__dirname, '..', 'src', 'controls', 'colorPair.tsx'), 'utf8');
    expect(pair).not.toMatch(/colorArea/);
  });
});

describe('R8.1 — caller-supplied swatches on the content picker', () => {
  const swatches = [
    { name: 'Brand green', color: '34d77f' },
    { name: 'Brand ink', color: '0a0712' },
    { name: 'Half green', color: '34d77f80' },
  ];

  it('renders one button per swatch, named by its name', () => {
    render(<ColorPicker value={single('ff0000')} onChange={vi.fn()} modes={['single']} swatches={swatches} />);
    for (const swatch of swatches) {
      expect(screen.getByRole('button', { name: new RegExp(swatch.name) })).toBeInTheDocument();
    }
  });

  it('clicking one emits that colour, alpha and all', () => {
    const onChange = vi.fn();
    render(<ColorPicker value={single('ff0000')} onChange={onChange} modes={['single']} swatches={swatches} />);
    fireEvent.click(screen.getByRole('button', { name: /Half green/ }));
    expect(onChange).toHaveBeenCalledWith({ type: 'single', color: '34d77f80' });
  });

  it('renders no swatch row when none is supplied', () => {
    render(<ColorPicker value={single('ff0000')} onChange={vi.fn()} modes={['single']} />);
    expect(document.querySelector('.le-color-swatches')).toBeNull();
  });
});

describe('R10 — the eyedropper is a seam and nothing more', () => {
  const eyedropperControl = (): HTMLElement => screen.getByRole('button', { name: /eyedrop|picking/i });

  it('renders no control when the prop is absent (R10.1)', () => {
    render(<ColorPicker value={single('ff0000')} onChange={vi.fn()} modes={['single']} />);
    expect(screen.queryByRole('button', { name: /eyedrop|picking/i })).toBeNull();
  });

  it('lands a resolved hex on the LATEST value, not the one captured at press (R10.2)', async () => {
    let settle: (hex: string | null) => void = () => {};
    const eyedropper = vi.fn(
      () => new Promise<string | null>((resolvePromise) => { settle = resolvePromise; }),
    );
    const onChange = vi.fn();
    function Host(): React.ReactElement {
      const [value, setValue] = useState<ColorPickerValue>(single('ff0000'));
      return (
        <ColorPicker
          value={value}
          onChange={(next) => { onChange(next); setValue(next); }}
          modes={['single']}
          eyedropper={eyedropper}
        />
      );
    }
    render(<Host />);
    fireEvent.click(eyedropperControl());
    expect(eyedropper).toHaveBeenCalledTimes(1);

    // The user moves the hue while the promise is in flight.
    fireEvent.keyDown(screen.getByRole('slider', { name: /hue/i }), { key: 'ArrowRight' });
    await act(async () => { settle('#34d77f'); });

    expect(onChange).toHaveBeenLastCalledWith({ type: 'single', color: '34d77f' });
  });

  it('disables only itself while pending, and cannot be pressed twice (R10.3)', async () => {
    let settle: (hex: string | null) => void = () => {};
    const eyedropper = vi.fn(
      () => new Promise<string | null>((resolvePromise) => { settle = resolvePromise; }),
    );
    render(
      <ColorPicker value={single('ff0000')} onChange={vi.fn()} modes={['single']} eyedropper={eyedropper} />,
    );
    fireEvent.click(eyedropperControl());

    expect(eyedropperControl()).toBeDisabled();
    expect(eyedropperControl()).toHaveAccessibleName('Picking…');
    expect(screen.getByRole('button', { name: 'Paste' })).toBeEnabled();
    expect(screen.getByPlaceholderText('RRGGBB')).toBeEnabled();

    fireEvent.click(eyedropperControl());
    expect(eyedropper).toHaveBeenCalledTimes(1);
    await act(async () => { settle('#34d77f'); });
    expect(eyedropperControl()).toBeEnabled();
  });

  it.each([
    ['a rejection', () => Promise.reject(new Error('cancelled'))],
    ['a null resolution', () => Promise.resolve(null)],
  ])('turns %s into the error row, leaving the colour untouched (R10.4)', async (_what, eyedropper) => {
    // `EyeDropper.open()` REJECTS on cancel and on NotAllowedError — it does
    // not resolve to null — so both arms have to be handled, and the adapter
    // the doc comment shows is what turns one into the other.
    const onChange = vi.fn();
    render(
      <ColorPicker
        value={single('ff0000')}
        onChange={onChange}
        modes={['single']}
        eyedropper={eyedropper as () => Promise<string | null>}
      />,
    );
    await act(async () => {
      fireEvent.click(eyedropperControl());
    });
    expect(screen.getByRole('alert')).toHaveTextContent(
      "That wasn't a colour — type one, or pick it from your system.",
    );
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByPlaceholderText('RRGGBB')).toHaveValue('ff0000');
  });

  it('references no window.EyeDropper outside the prop’s adapter example (R10.5)', () => {
    const hits = SRC_TEXT.filter(([, text]) => /EyeDropper/.test(text));
    expect(hits.map(([file]) => file)).toEqual([
      resolve(__dirname, '..', 'src', 'controls', 'color.tsx'),
    ]);
    // And in that one file, only inside a comment.
    const stripped = pickerSource().replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
    expect(stripped).not.toMatch(/EyeDropper/);
  });
});

describe('R11 — the five states', () => {
  it('LOADING: there is none, and nothing says there is', () => {
    // The decision is the absence. The picker paints synchronously and
    // fetches nothing, so a skeleton or a spinner here would be a lie about
    // what the control is waiting for.
    render(<ColorPicker value={single('34d77f')} onChange={vi.fn()} modes={['single']} />);
    expect(screen.queryByRole('progressbar')).toBeNull();
    expect(document.body.textContent ?? '').not.toMatch(/loading/i);
    expect(document.querySelector('.le-skeleton, .le-spinner')).toBeNull();
  });

  it('EMPTY: No colour, the RRGGBB placeholder, no area point, everything operable (R11.4)', () => {
    render(<ColorPicker value={single('')} onChange={vi.fn()} modes={['single']} />);
    expect(screen.getByRole('img', { name: 'No colour' })).toBeInTheDocument();
    expect(screen.getByPlaceholderText('RRGGBB')).toHaveValue('');
    expect(document.querySelector('.le-color-area-point')).toBeNull();
    for (const slider of screen.getAllByRole('slider')) {
      expect(slider).not.toHaveAttribute('aria-disabled', 'true');
    }
    expect(screen.getByRole('button', { name: 'Paste' })).toBeEnabled();
  });

  it('ERROR: a paste of something that is not a colour says so and changes nothing (R11.1)', async () => {
    stubClipboard('not a colour at all');
    const onChange = vi.fn();
    render(<ColorPicker value={single('ff0000')} onChange={onChange} modes={['single']} />);
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Paste' }));
    });
    expect(screen.getByRole('alert')).toHaveTextContent(
      "That wasn't a colour — type one, or pick it from your system.",
    );
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Paste' })).toBeEnabled();
    expect(screen.getByPlaceholderText('RRGGBB')).toHaveValue('ff0000');
  });

  it('ERROR: its recovery destination is the system colour dialog, and it is dismissible (R11.2)', async () => {
    // A clipboard or an eyedropper that produced no colour means the colour
    // lives OUTSIDE this app, so the recovery is the operating system's own
    // dialog — not a focus move back to the field the person was already in,
    // which is what v1 of the design answered and the rework corrected.
    stubClipboard('nope');
    render(<ColorPicker value={single('ff0000')} onChange={vi.fn()} modes={['single']} />);
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Paste' }));
    });
    const row = screen.getByRole('alert');
    const native = document.querySelector('input.le-color-native') as HTMLInputElement;
    expect(native).not.toBeNull();
    const opened = vi.spyOn(native, 'click');
    fireEvent.click(within(row).getByRole('button', { name: 'Pick from system' }));
    expect(opened).toHaveBeenCalledTimes(1);

    fireEvent.click(within(row).getByRole('button', { name: /dismiss|close/i }));
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('ERROR: it is a rendered row, never a console report alone (R11.3)', async () => {
    const error = vi.spyOn(console, 'error').mockImplementation(() => {});
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    stubClipboard('nope');
    render(<ColorPicker value={single('ff0000')} onChange={vi.fn()} modes={['single']} />);
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Paste' }));
    });
    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(error).not.toHaveBeenCalled();
    expect(warn).not.toHaveBeenCalled();
  });

  it('SLOW: a pending Paste labels and disables only itself', async () => {
    let settle: (text: string) => void = () => {};
    vi.stubGlobal('navigator', {
      clipboard: {
        writeText: vi.fn(),
        readText: vi.fn(() => new Promise<string>((r) => { settle = r; })),
      },
    });
    render(<ColorPicker value={single('ff0000')} onChange={vi.fn()} modes={['single']} />);
    fireEvent.click(screen.getByRole('button', { name: 'Paste' }));

    expect(screen.getByRole('button', { name: 'Pasting…' })).toBeDisabled();
    expect(screen.getByRole('button', { name: /copy/i })).toBeEnabled();
    await act(async () => { settle('#34d77f'); });
    expect(screen.getByRole('button', { name: 'Paste' })).toBeEnabled();
  });

  it('KEYBOARD: inline, with no focus trap and nothing instructional', () => {
    render(<ColorPicker value={single('34d77f')} onChange={vi.fn()} modes={['single']} />);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.body.textContent ?? '').not.toMatch(/press .* to|use the arrow keys/i);
  });

  it('MOTION: color.css declares no transition, animation or keyframes (R11.5)', () => {
    // D16: nothing in this change animates. The point following the pointer
    // is the value, not an animation; the checkerboard is static.
    const sheet = readFileSync(resolve(__dirname, '..', 'src', 'controls', 'color.css'), 'utf8')
      .replace(/\/\*[\s\S]*?\*\//g, '');
    expect(sheet).not.toMatch(/\btransition\b|\banimation\b|@keyframes/);
  });

  it('MOTION: and neither does any of the three components inline', () => {
    for (const [, text] of SRC_TEXT.filter(([file]) => /controls\/color(Area|Pair)?\.tsx$/.test(file))) {
      expect(text).not.toMatch(/\btransition:\s|\banimation:\s|@keyframes/);
    }
  });
});

describe('R12 — the exports', () => {
  it('the controls barrel carries every new symbol', async () => {
    const controls = await import('../src/controls');
    for (const name of ['ColorArea', 'UiColorPicker', 'uiColorPair', 'defaultUiColorPairs',
      'ColorPairAlphaError', 'ColorPairContrastError', 'isHex8', 'isHexColor', 'hex8', 'alphaOf']) {
      expect(controls, name).toHaveProperty(name);
    }
  });

  it('the style barrel carries the one contrast implementation', async () => {
    const style = await import('../src/style');
    expect(style).toHaveProperty('contrastRatio');
    expect(style).toHaveProperty('UI_PAIR_CONTRAST_FLOOR');
    // And only one: a second definition anywhere in src would give the kit
    // two answers to one question (siblings -101 and -108 import this one).
    const definitions = SRC_TEXT.filter(([, text]) =>
      /export\s+(?:const|function)\s+contrastRatio\b/.test(text),
    );
    expect(definitions.map(([file]) => file)).toEqual([
      resolve(__dirname, '..', 'src', 'style', 'color.ts'),
    ]);
  });

  it('the new exports are appended, not a rewrite of the barrel', () => {
    // Five siblings claim `ts/README.md` and two claim `controls/index.ts`.
    // Every overlap must be an append in a different place.
    //
    // CORRECTION BY lor-what-new-75 `implement` (round 2) — this asserted
    // `lines.slice(0, 7)` equalled `carried` **positionally**, which is
    // stricter than the invariant the comment above states, and it fails on
    // precisely the case that invariant permits: lor-what-new-68 landed, and
    // merging `integration/lor-what-new-59` put five toast exports between
    // `'./Dialog'` and `'./ConfirmDialog'`. A sibling appending its own lines
    // in its own place is the thing this file set out to allow; a positional
    // slice calls it a rewrite. So what "not a rewrite" means is asserted
    // instead — every carried line is still present, still in its original
    // relative order, and this ticket's two lines come after all of them
    // rather than displacing any. `src/controls/index.ts` is correct as it
    // stands and is not touched.
    const index = readFileSync(resolve(__dirname, '..', 'src', 'controls', 'index.ts'), 'utf8');
    const lines = index.split('\n').filter((line) => line.startsWith('export'));
    const carried = [
      "export * from './inputs';",
      "export * from './display';",
      "export * from './feedback';",
      "export * from './Dialog';",
      "export * from './ConfirmDialog';",
      "export * from './color';",
      "export * from './colorHex';",
    ];
    const at = carried.map((line) => lines.indexOf(line));
    // Named, so a removal says which line went rather than "-1 is not a number".
    expect(carried.filter((_line, i) => at[i] === -1)).toEqual([]);
    expect(at).toEqual([...at].sort((a, b) => a - b));
    for (const added of ["export * from './colorArea';", "export * from './colorPair';"]) {
      expect(lines).toContain(added);
      expect(lines.indexOf(added)).toBeGreaterThan(Math.max(...at));
    }
  });

  it('ColorArea, UiColorPicker and the pair helpers are callable from the barrel', () => {
    expect(typeof ColorArea).toBe('function');
    expect(typeof UiColorPicker).toBe('function');
    expect(defaultUiColorPairs('dark').length).toBeGreaterThan(0);
    expect(uiColorPair('Anchor', '#000000', '#ffffff').ratio).toBeGreaterThan(UI_PAIR_CONTRAST_FLOOR);
    expect(contrastRatio('#000000', '#ffffff')).toBeCloseTo(21, 6);
  });
});

// ── criterion 12 / finding lor-findings-triage-255 ────────────────────

describe('criterion 12 — the echo guard is consumed once (color.tsx site)', () => {
  /**
   * The same defect as `colorArea.test.tsx`'s half of this criterion, in the
   * other place this ticket holds an echo guard: `sameValue(emitted.current,
   * value)` decides whether a value came back from the parent as an echo of
   * one the picker emitted. It is asked about one arrival, so matching it must
   * consume it. Left set, it calls every later arrival of that same value an
   * echo too — and what rides on the answer here is the mode memory, so a
   * parent re-applying a preset the picker emitted earlier keeps the *other*
   * mode's stale colour instead of converting from the colour on screen.
   *
   * `rerender` rather than a state harness, because identity is the thing
   * under test: each arrival below is a distinct object.
   */
  it('forgets the mode memory when the parent re-applies a value it emitted earlier', () => {
    const onChange = vi.fn();
    const { rerender } = render(<ColorPicker value={gradient('111111', '222222')} onChange={onChange} />);

    // Switching to Color emits single('111111') and remembers the gradient.
    fireEvent.click(screen.getByRole('button', { name: 'Color' }));
    expect(onChange).toHaveBeenLastCalledWith({ type: 'single', color: '111111' });

    // The parent stores it: one echo, which the guard exists for and which
    // must not forget the gradient.
    rerender(<ColorPicker value={{ type: 'single', color: '111111' }} onChange={onChange} />);

    // The parent now re-applies that colour itself — a preset, an undo, a
    // fresh object with nothing behind it. The picker did not emit this one,
    // so what the gradient mode held no longer describes what is on screen.
    rerender(<ColorPicker value={{ type: 'single', color: '111111' }} onChange={onChange} />);

    onChange.mockClear();
    fireEvent.click(screen.getByRole('button', { name: 'Gradient' }));
    expect(onChange).toHaveBeenCalledWith({
      type: 'gradient',
      colorA: '111111',
      colorB: '111111',
      direction: 'horizontal',
    });
  });

  it('still keeps the mode memory across the single echo of an emitted value', () => {
    // The other half: consuming the guard must not make the echo itself
    // forget, which is what `still remembers across a round trip the parent
    // only echoed` above asserts for a cloning parent.
    const onChange = vi.fn();
    const { rerender } = render(<ColorPicker value={gradient('111111', '222222')} onChange={onChange} />);
    fireEvent.click(screen.getByRole('button', { name: 'Color' }));
    rerender(<ColorPicker value={{ type: 'single', color: '111111' }} onChange={onChange} />);

    onChange.mockClear();
    fireEvent.click(screen.getByRole('button', { name: 'Gradient' }));
    expect(onChange).toHaveBeenCalledWith(gradient('111111', '222222'));
  });
});
