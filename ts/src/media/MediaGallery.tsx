/**
 * A grid of media items to pick from: thumbnails, titles, a line of detail,
 * and tags for state.
 *
 * New: neither source has a gallery. Each tile is a real button, pressed when
 * selected, so choosing one is Tab, arrows of the browser's choosing, and Enter
 * — no click handler on a div. The empty and loading states are part of the
 * component rather than left to each caller, because a gallery that renders
 * nothing looks exactly like one whose request never came back.
 */

import React from 'react';

import { Skeleton, Tag, type Tone } from '../controls/display';
import './media.css';

export interface MediaBadge {
  label: string;
  tone?: Tone;
}

export interface MediaItem {
  id: string;
  title: string;
  /** Image URL for the tile. Omitted draws a placeholder with the title's initial. */
  thumbnail?: string;
  /** One line under the title: a date, a duration, a size. */
  subtitle?: string;
  badges?: readonly MediaBadge[];
  /**
   * A short stat line. In the cover variant it sits over the bottom of the
   * art, opposite the badges; in the tile variant it follows the subtitle.
   */
  caption?: string;
}

/**
 * `tile`: a compact thumbnail with everything below it.
 * `cover`: the art leads, with badges and the caption laid over its foot on a
 * scrim, so a wall of renders reads like a shelf of covers.
 */
export type MediaGalleryVariant = 'tile' | 'cover';

export interface MediaGalleryProps {
  items: readonly MediaItem[];
  /** Names the gallery for a screen reader, e.g. "Rendered clips". */
  label: string;
  selectedId?: string | null;
  onSelect?: (item: MediaItem) => void;
  /** While true, placeholder tiles stand in for the items. */
  loading?: boolean;
  /** Said when there are no items and nothing is loading. */
  empty?: React.ReactNode;
  variant?: MediaGalleryVariant;
  className?: string;
}

const SKELETON_TILES = 4;

function art(item: MediaItem): React.ReactElement {
  return item.thumbnail ? (
    <img className="le-gallery__thumb" src={item.thumbnail} alt="" loading="lazy" />
  ) : (
    <span className="le-gallery__thumb le-gallery__thumb--blank" aria-hidden>
      {item.title.slice(0, 1).toUpperCase()}
    </span>
  );
}

function badges(item: MediaItem): React.ReactNode {
  return (item.badges ?? []).map((badge) => (
    <Tag key={badge.label} tone={badge.tone}>
      {badge.label}
    </Tag>
  ));
}

export function MediaGallery({
  items,
  label,
  selectedId,
  onSelect,
  loading = false,
  empty = 'Nothing here yet.',
  variant = 'tile',
  className,
}: MediaGalleryProps): React.ReactElement {
  const rootClass = ['le-gallery', variant === 'cover' && 'le-gallery--cover', className].filter(Boolean).join(' ');
  const cover = variant === 'cover';

  if (loading && items.length === 0) {
    return (
      <div className={rootClass} aria-label={label} aria-busy="true" role="list">
        {Array.from({ length: SKELETON_TILES }, (_, i) => (
          <div key={i} className="le-gallery__tile" role="listitem">
            <Skeleton className="le-gallery__thumb" height="auto" />
            <Skeleton width="70%" />
          </div>
        ))}
      </div>
    );
  }

  if (items.length === 0) {
    return (
      <div className={`${rootClass} le-gallery--empty`} aria-label={label} role="status">
        {empty}
      </div>
    );
  }

  return (
    <ul className={rootClass} aria-label={label}>
      {items.map((item) => {
        const selected = item.id === selectedId;
        return (
          <li key={item.id} className="le-gallery__item">
            <button
              type="button"
              className={['le-gallery__tile', selected && 'le-gallery__tile--selected'].filter(Boolean).join(' ')}
              aria-pressed={onSelect ? selected : undefined}
              disabled={!onSelect}
              onClick={() => onSelect?.(item)}
            >
              {cover ? (
                <span className="le-gallery__art">
                  {art(item)}
                  {item.badges?.length || item.caption ? (
                    <span className="le-gallery__overlay">
                      <span className="le-gallery__badges">{badges(item)}</span>
                      {item.caption ? <span className="le-gallery__caption">{item.caption}</span> : null}
                    </span>
                  ) : null}
                </span>
              ) : (
                art(item)
              )}
              <span className="le-gallery__title">{item.title}</span>
              {item.subtitle ? <span className="le-gallery__subtitle">{item.subtitle}</span> : null}
              {!cover && item.caption ? <span className="le-gallery__subtitle">{item.caption}</span> : null}
              {!cover && item.badges && item.badges.length > 0 ? (
                <span className="le-gallery__badges">{badges(item)}</span>
              ) : null}
            </button>
          </li>
        );
      })}
    </ul>
  );
}
