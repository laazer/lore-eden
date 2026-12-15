/**
 * A video with its loading and failure states said out loud.
 *
 * New: neither loregarden nor loremaker plays video. The browser's own
 * `<video controls>` does the playing — it is accessible, keyboard-driven and
 * better than anything rebuilt on top — so this adds only what it leaves
 * blank:
 *
 * - **Loading** shows until the first frame can be drawn, not a black box that
 *   looks identical to a broken one.
 * - **Failure** names what went wrong from `MediaError`, in the player's place.
 *   A `<video>` that cannot decode its source shows an empty frame with a
 *   greyed-out play button and says nothing; the person concludes it is still
 *   loading and waits.
 *
 * A new `src` resets both, so a player reused for the next clip does not carry
 * the last clip's error.
 */

import React, { forwardRef, useEffect, useState } from 'react';

import { Spinner } from '../controls/feedback';
import './media.css';

export interface VideoPlayerProps
  extends Omit<React.VideoHTMLAttributes<HTMLVideoElement>, 'title' | 'children'> {
  src: string;
  /** Accessible name for the video, e.g. the clip's title. */
  title: string;
  /** Shown under the video: a prompt, a credit, settings. */
  caption?: React.ReactNode;
  /** Said instead of the browser's silence when the video cannot play. */
  errorLabel?: string;
  className?: string;
}

const MEDIA_ERRORS: Record<number, string> = {
  1: 'playback was stopped before the video loaded',
  2: 'a network error interrupted the download',
  3: 'the file could not be decoded',
  4: 'the format or address is not supported',
};

/** Why a `<video>` failed, in words, from its `MediaError` code. */
export function describeMediaError(code: number | undefined): string {
  return (code !== undefined && MEDIA_ERRORS[code]) || 'the video could not be played';
}

export const VideoPlayer = forwardRef<HTMLVideoElement, VideoPlayerProps>(function VideoPlayer(
  { src, title, caption, errorLabel = 'This video could not be played', className, controls = true, onLoadedData, onLoadedMetadata, onError, ...rest },
  ref,
) {
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [reason, setReason] = useState('');

  useEffect(() => {
    setState('loading');
    setReason('');
  }, [src]);

  return (
    <figure className={['le-video', className].filter(Boolean).join(' ')}>
      <div className="le-video__frame" data-state={state}>
        {state !== 'error' ? (
          <video
            {...rest}
            ref={ref}
            src={src}
            controls={controls}
            aria-label={title}
            // Metadata only until asked: a gallery of players must not pull
            // every clip in full the moment it renders.
            preload={rest.preload ?? 'metadata'}
            // Ready once the browser knows what it has. With preload="metadata"
            // some browsers (Safari) fetch no frame until play is pressed, so
            // waiting for loadeddata alone would spin forever over a player
            // that works.
            onLoadedMetadata={(e) => {
              setState('ready');
              onLoadedMetadata?.(e);
            }}
            onLoadedData={(e) => {
              setState('ready');
              onLoadedData?.(e);
            }}
            onError={(e) => {
              setReason(describeMediaError(e.currentTarget.error?.code));
              setState('error');
              onError?.(e);
            }}
          />
        ) : null}
        {state === 'loading' ? (
          <div className="le-video__overlay">
            <Spinner label={`Loading ${title}`} />
          </div>
        ) : null}
        {state === 'error' ? (
          <div className="le-video__overlay le-video__overlay--error" role="alert">
            <strong>{errorLabel}</strong>
            <span>{reason}</span>
          </div>
        ) : null}
      </div>
      {caption ? <figcaption className="le-video__caption">{caption}</figcaption> : null}
    </figure>
  );
});
