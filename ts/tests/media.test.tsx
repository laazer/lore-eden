import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
  FileDropZone,
  MediaGallery,
  VideoPlayer,
  describeMediaError,
  fileMatchesAccept,
  partitionFiles,
} from '../src/media';

const file = (name: string, type: string, size = 10): File => {
  const f = new File(['x'], name, { type });
  // jsdom's File reports the content's length; the tests need larger ones
  // without allocating them.
  Object.defineProperty(f, 'size', { value: size });
  return f;
};

const dropFiles = (target: Element, files: File[]): void => {
  fireEvent.drop(target, { dataTransfer: { files, types: ['Files'] } });
};

describe('fileMatchesAccept', () => {
  it('matches MIME types, wildcards and extensions, case-insensitively', () => {
    const png = file('Still.PNG', 'image/png');
    expect(fileMatchesAccept(png, ['image/png'])).toBe(true);
    expect(fileMatchesAccept(png, ['image/*'])).toBe(true);
    expect(fileMatchesAccept(png, ['.png'])).toBe(true);
    expect(fileMatchesAccept(png, ['video/*', '.jpg'])).toBe(false);
  });

  it('allows anything when the list is empty', () => {
    expect(fileMatchesAccept(file('a.bin', ''), [])).toBe(true);
  });

  it('does not let `image/*` match a type that merely starts with "image"', () => {
    // `image/*` → prefix `image/`, so `imagery/x` is not an image.
    expect(fileMatchesAccept(file('a', 'imagery/x'), ['image/*'])).toBe(false);
  });
});

describe('partitionFiles', () => {
  it('says why each file was refused, with sizes a person can read', () => {
    const { accepted, rejected } = partitionFiles(
      [file('ok.png', 'image/png', 100), file('big.png', 'image/png', 30 * 1024 * 1024), file('a.txt', 'text/plain')],
      ['image/*'],
      20 * 1024 * 1024,
    );
    expect(accepted.map((f) => f.name)).toEqual(['ok.png']);
    expect(rejected.map((r) => r.reason)).toEqual(['size', 'type']);
    expect(rejected[0].message).toBe('big.png is 30.0 MB; the limit is 20.0 MB');
  });
});

describe('FileDropZone', () => {
  it('passes dropped files that fit and explains the ones that do not', () => {
    const onFiles = vi.fn();
    const onReject = vi.fn();
    render(
      <FileDropZone onFiles={onFiles} onReject={onReject} accept={['image/*']} multiple label="Drop a still" />,
    );
    const zone = screen.getByText('Drop a still').closest('.le-drop') as Element;
    dropFiles(zone, [file('a.png', 'image/png'), file('notes.txt', 'text/plain')]);

    expect(onFiles).toHaveBeenCalledWith([expect.objectContaining({ name: 'a.png' })]);
    expect(onReject).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('alert')).toHaveTextContent('notes.txt is not an allowed type');
  });

  it('never calls onFiles with an empty list', () => {
    const onFiles = vi.fn();
    render(<FileDropZone onFiles={onFiles} accept={['image/*']} label="Drop" />);
    dropFiles(screen.getByText('Drop').closest('.le-drop') as Element, [file('a.txt', 'text/plain')]);
    expect(onFiles).not.toHaveBeenCalled();
  });

  it('takes one file when not multiple, and says it dropped the rest', () => {
    const onFiles = vi.fn();
    render(<FileDropZone onFiles={onFiles} label="Drop" />);
    dropFiles(screen.getByText('Drop').closest('.le-drop') as Element, [file('a.png', 'image/png'), file('b.png', 'image/png')]);
    expect(onFiles).toHaveBeenCalledWith([expect.objectContaining({ name: 'a.png' })]);
    expect(screen.getByRole('alert')).toHaveTextContent('Only one file at a time; used a.png');
  });

  it('ignores drops while disabled', () => {
    const onFiles = vi.fn();
    render(<FileDropZone onFiles={onFiles} disabled label="Drop" />);
    dropFiles(screen.getByText('Drop').closest('.le-drop') as Element, [file('a.png', 'image/png')]);
    expect(onFiles).not.toHaveBeenCalled();
  });

  it('opens the picker from a real button, and clears the input so the same file can be picked again', () => {
    const onFiles = vi.fn();
    const { container } = render(<FileDropZone onFiles={onFiles} browseLabel="Choose a still" />);
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    const click = vi.spyOn(input, 'click');

    fireEvent.click(screen.getByRole('button', { name: 'Choose a still' }));
    expect(click).toHaveBeenCalled();

    const picked = file('a.png', 'image/png');
    Object.defineProperty(input, 'files', { value: [picked], configurable: true });
    fireEvent.change(input);
    expect(onFiles).toHaveBeenCalledWith([picked]);
    expect(input.value).toBe('');
  });

  it('keeps the over state while the pointer crosses its children', () => {
    render(<FileDropZone onFiles={vi.fn()} label="Drop" hint="PNG" />);
    const zone = screen.getByText('Drop').closest('.le-drop') as Element;
    fireEvent.dragEnter(zone);
    fireEvent.dragEnter(screen.getByText('PNG'));
    fireEvent.dragLeave(zone);
    // Still inside the child: a boolean would have flipped off here.
    expect(zone).toHaveClass('le-drop--over');
    fireEvent.dragLeave(screen.getByText('PNG'));
    expect(zone).not.toHaveClass('le-drop--over');
  });

  describe('preview', () => {
    let created: string[];
    let revoked: string[];
    beforeEach(() => {
      created = [];
      revoked = [];
      let n = 0;
      // jsdom has no object URLs.
      URL.createObjectURL = vi.fn(() => {
        const url = `blob:test/${(n += 1)}`;
        created.push(url);
        return url;
      });
      URL.revokeObjectURL = vi.fn((url: string) => {
        revoked.push(url);
      });
    });

    it('shows an image preview and revokes its URL when it goes', () => {
      const still = file('still.png', 'image/png');
      const { rerender } = render(<FileDropZone onFiles={vi.fn()} preview={still} />);
      expect(screen.getByAltText('Preview of still.png')).toHaveAttribute('src', created[0]);
      rerender(<FileDropZone onFiles={vi.fn()} preview={null} />);
      expect(revoked).toEqual([created[0]]);
    });
  });
});

describe('VideoPlayer', () => {
  it('says it is loading until the first frame arrives', () => {
    render(<VideoPlayer src="/clip.mp4" title="Emet" />);
    expect(screen.getByRole('status', { name: 'Loading Emet' })).toBeInTheDocument();
    fireEvent.loadedData(screen.getByLabelText('Emet'));
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('counts as loaded once metadata arrives, for browsers that fetch no frame until play', () => {
    render(<VideoPlayer src="/clip.mp4" title="Emet" />);
    fireEvent.loadedMetadata(screen.getByLabelText('Emet'));
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('names the failure in place of a silent black frame', () => {
    render(<VideoPlayer src="/broken.mp4" title="Emet" />);
    const video = screen.getByLabelText('Emet') as HTMLVideoElement;
    Object.defineProperty(video, 'error', { value: { code: 4 } });
    fireEvent.error(video);
    expect(screen.getByRole('alert')).toHaveTextContent('This video could not be played');
    expect(screen.getByRole('alert')).toHaveTextContent('the format or address is not supported');
  });

  it('forgets the last clip’s error when given a new one', () => {
    const { rerender } = render(<VideoPlayer src="/broken.mp4" title="Emet" />);
    fireEvent.error(screen.getByLabelText('Emet'));
    expect(screen.getByRole('alert')).toBeInTheDocument();
    rerender(<VideoPlayer src="/next.mp4" title="Emet" />);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Emet')).toHaveAttribute('src', '/next.mp4');
  });

  it('loads metadata only unless told otherwise, so a page of players does not pull every clip', () => {
    render(<VideoPlayer src="/clip.mp4" title="Emet" />);
    expect(screen.getByLabelText('Emet')).toHaveAttribute('preload', 'metadata');
  });

  it('falls back to a generic reason for an unknown error code', () => {
    expect(describeMediaError(undefined)).toBe('the video could not be played');
    expect(describeMediaError(3)).toBe('the file could not be decoded');
  });
});

describe('MediaGallery', () => {
  const items = [
    { id: 'a', title: 'emet-grimoire-124f', subtitle: '5.2 s', badges: [{ label: 'H3', tone: 'ok' as const }] },
    { id: 'b', title: 'smoke-22f', thumbnail: '/b.jpg' },
  ];

  it('makes each item a button, pressed when selected', () => {
    const onSelect = vi.fn();
    render(<MediaGallery label="Clips" items={items} selectedId="a" onSelect={onSelect} />);
    const first = screen.getByRole('button', { name: /emet-grimoire-124f/ });
    expect(first).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: /smoke-22f/ }));
    expect(onSelect).toHaveBeenCalledWith(items[1]);
  });

  it('says so when there is nothing, rather than rendering a blank area', () => {
    render(<MediaGallery label="Clips" items={[]} empty="No renders yet" />);
    expect(screen.getByRole('status', { name: 'Clips' })).toHaveTextContent('No renders yet');
  });

  it('shows placeholders while loading, and marks itself busy', () => {
    render(<MediaGallery label="Clips" items={[]} loading />);
    expect(screen.getByRole('list', { name: 'Clips' })).toHaveAttribute('aria-busy', 'true');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('lays badges and the caption over the art in the cover variant', () => {
    const { container } = render(
      <MediaGallery
        label="Clips"
        variant="cover"
        items={[{ id: 'a', title: 'emet', thumbnail: '/a.jpg', caption: '124f · 2h 49m', badges: [{ label: 'H3' }] }]}
      />,
    );
    const overlay = container.querySelector('.le-gallery__art .le-gallery__overlay');
    expect(overlay).toHaveTextContent('H3');
    expect(overlay).toHaveTextContent('124f · 2h 49m');
    // Still one button, named by everything in it, title included.
    expect(screen.getByRole('button', { name: /emet/ })).toHaveTextContent('124f · 2h 49m');
  });

  it('puts the caption under the title in the tile variant, with no overlay', () => {
    const { container } = render(
      <MediaGallery label="Clips" items={[{ id: 'a', title: 'emet', caption: '124f', badges: [{ label: 'H3' }] }]} />,
    );
    expect(container.querySelector('.le-gallery__overlay')).toBeNull();
    expect(screen.getByRole('button', { name: /emet/ })).toHaveTextContent('124f');
  });

  it('keeps showing items it already has while a refresh loads', () => {
    render(<MediaGallery label="Clips" items={items} loading />);
    expect(screen.getByRole('button', { name: /smoke-22f/ })).toBeInTheDocument();
  });
});
