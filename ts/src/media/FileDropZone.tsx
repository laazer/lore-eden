/**
 * A place to drop files, or pick them, with the checks done before the caller
 * sees anything.
 *
 * New, with two behaviours carried from loregarden's composer attachments
 * (`chat/ComposerAttachments.tsx`), where each was learned the hard way:
 *
 * - The hidden input is cleared after every pick, so choosing the same file
 *   twice still fires a change. Without it the second pick does nothing.
 * - A preview's object URL is revoked when the preview goes, so a session of
 *   picks does not keep every image it ever showed in memory.
 *
 * What it adds: drag-and-drop, and validation by type and size that *explains*
 * a refusal in the zone. A drop that is silently ignored reads as "drag and
 * drop is broken", which is the opposite of what happened.
 *
 * The zone is not itself clickable. The picker opens from a real button inside
 * it, so the keyboard path is a Tab and an Enter with no role/tabIndex
 * emulation of a button on a div.
 */

import React, { useEffect, useId, useMemo, useRef, useState } from 'react';

import { Button } from '../controls/inputs';
import { formatBytes } from '../util/formatBytes';
import './media.css';

export interface FileRejection {
  file: File;
  reason: 'type' | 'size';
  message: string;
}

export interface FileDropZoneProps {
  /** Called with the files that passed. Never called with an empty list. */
  onFiles: (files: File[]) => void;
  /** Called with the files that did not, after their reasons are shown. */
  onReject?: (rejections: FileRejection[]) => void;
  /**
   * Allowed types, as the `accept` attribute takes them: MIME types
   * (`image/png`), wildcards (`image/*`) or extensions (`.png`). Empty allows any.
   */
  accept?: readonly string[];
  /** Largest file accepted, in bytes. */
  maxBytes?: number;
  multiple?: boolean;
  disabled?: boolean;
  /** The zone's heading. */
  label?: string;
  /** What fits, e.g. "PNG or JPEG, up to 20 MB". */
  hint?: string;
  browseLabel?: string;
  /** A chosen image to preview in the zone; the caller owns which one it is. */
  preview?: File | null;
  className?: string;
}

/** Whether `file` matches one entry of an `accept` list. */
export function fileMatchesAccept(file: File, accept: readonly string[]): boolean {
  if (accept.length === 0) return true;
  const name = file.name.toLowerCase();
  const type = file.type.toLowerCase();
  return accept.some((raw) => {
    const entry = raw.trim().toLowerCase();
    if (entry.startsWith('.')) return name.endsWith(entry);
    if (entry.endsWith('/*')) return type.startsWith(entry.slice(0, -1));
    return type === entry;
  });
}

export function partitionFiles(
  files: readonly File[],
  accept: readonly string[],
  maxBytes: number | undefined,
): { accepted: File[]; rejected: FileRejection[] } {
  const accepted: File[] = [];
  const rejected: FileRejection[] = [];
  for (const file of files) {
    if (!fileMatchesAccept(file, accept)) {
      rejected.push({ file, reason: 'type', message: `${file.name} is not an allowed type` });
    } else if (maxBytes !== undefined && file.size > maxBytes) {
      rejected.push({
        file,
        reason: 'size',
        message: `${file.name} is ${formatBytes(file.size)}; the limit is ${formatBytes(maxBytes)}`,
      });
    } else {
      accepted.push(file);
    }
  }
  return { accepted, rejected };
}

function PreviewImage({ file }: { file: File }): React.ReactElement {
  const url = useMemo(() => URL.createObjectURL(file), [file]);
  useEffect(() => () => URL.revokeObjectURL(url), [url]);
  return <img className="le-drop__preview" src={url} alt={`Preview of ${file.name}`} />;
}

export function FileDropZone({
  onFiles,
  onReject,
  accept = [],
  maxBytes,
  multiple = false,
  disabled = false,
  label = 'Drop a file here',
  hint,
  browseLabel = 'Choose a file',
  preview,
  className,
}: FileDropZoneProps): React.ReactElement {
  const inputRef = useRef<HTMLInputElement>(null);
  const hintId = useId();
  const errorId = useId();
  const [over, setOver] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);
  // dragenter/dragleave fire for every child crossed, so a boolean flips off
  // while the pointer is still inside. A depth count does not.
  const depth = useRef(0);

  const take = (list: FileList | null): void => {
    if (disabled || !list) return;
    const files = Array.from(list);
    const chosen = multiple ? files : files.slice(0, 1);
    const { accepted, rejected } = partitionFiles(chosen, accept, maxBytes);
    const extra = !multiple && files.length > 1 ? [`Only one file at a time; used ${files[0].name}`] : [];
    setErrors([...rejected.map((r) => r.message), ...extra]);
    if (rejected.length) onReject?.(rejected);
    if (accepted.length) onFiles(accepted);
  };

  const showPreview = preview && preview.type.startsWith('image/');

  return (
    <div
      className={[
        'le-drop',
        over && 'le-drop--over',
        disabled && 'le-drop--disabled',
        errors.length > 0 && 'le-drop--error',
        className,
      ]
        .filter(Boolean)
        .join(' ')}
      onDragEnter={(e) => {
        e.preventDefault();
        if (disabled) return;
        depth.current += 1;
        setOver(true);
      }}
      onDragOver={(e) => {
        // Without preventDefault on dragover the browser refuses the drop and
        // opens the file in the tab instead.
        e.preventDefault();
        e.dataTransfer.dropEffect = disabled ? 'none' : 'copy';
      }}
      onDragLeave={() => {
        depth.current = Math.max(0, depth.current - 1);
        if (depth.current === 0) setOver(false);
      }}
      onDrop={(e) => {
        e.preventDefault();
        depth.current = 0;
        setOver(false);
        take(e.dataTransfer.files);
      }}
    >
      {showPreview ? <PreviewImage file={preview} /> : null}
      <div className="le-drop__body">
        <span className="le-drop__label">{label}</span>
        {hint ? (
          <span id={hintId} className="le-drop__hint">
            {hint}
          </span>
        ) : null}
        {preview ? <span className="le-drop__chosen">{preview.name}</span> : null}
        <Button
          variant="ghost"
          size="sm"
          disabled={disabled}
          aria-describedby={[hint ? hintId : '', errors.length ? errorId : ''].filter(Boolean).join(' ') || undefined}
          consequence="Opens the file picker; nothing is uploaded until you choose a file."
          onClick={() => inputRef.current?.click()}
        >
          {browseLabel}
        </Button>
      </div>
      {errors.length > 0 ? (
        <ul id={errorId} className="le-drop__errors" role="alert">
          {errors.map((message) => (
            <li key={message}>{message}</li>
          ))}
        </ul>
      ) : null}
      <input
        ref={inputRef}
        type="file"
        className="le-drop__input"
        accept={accept.join(',') || undefined}
        multiple={multiple}
        disabled={disabled}
        tabIndex={-1}
        aria-hidden
        onChange={(e) => {
          take(e.target.files);
          // Cleared so picking the same file again still fires a change.
          e.target.value = '';
        }}
      />
    </div>
  );
}
