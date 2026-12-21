/**
 * A byte count for a person to read: `512 B`, `40 KB`, `1.5 MB`, `11.2 GB`.
 *
 * From loregarden's `formatSize` in `chat/ComposerAttachments.tsx`, which
 * stopped at megabytes — so a model file read `10891.0 MB`. This continues to
 * GB and TB, and says so for input that is not a byte count rather than
 * printing `NaN MB`.
 *
 * Binary units (1 KB = 1024 B) written with the familiar labels, as the source
 * did and as most file managers do.
 */

const UNITS = ['KB', 'MB', 'GB', 'TB'] as const;

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '—';
  if (bytes < 1024) return `${Math.round(bytes)} B`;
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  // Whole kilobytes, as the source showed them; one decimal from MB up, where
  // the difference between 1.4 and 1.9 GB is the thing being read.
  return unit === 0 ? `${Math.round(value)} KB` : `${value.toFixed(1)} ${UNITS[unit]}`;
}
