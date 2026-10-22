import { useCallback, useEffect, useId, useRef, useSyncExternalStore } from "react";
import { useTranslation } from "react-i18next";

import { ApiError, attachmentUrl, removeAttachment, uploadAttachment, type Attachment } from "../api";
import { Icon } from "../components/Icon";
import { showWhy } from "../components/WhyNote";
import { Ltr } from "../components/Ltr";
import { formatCount, sizeText } from "../components/numbers";
import { errorText } from "./ConversationList";

// Images sent with a message (006 US2, FR-004, FR-005, FR-011). Each picked, pasted or dropped
// image uploads at once to Rubban's own state (never a member's folder) and shows as a chip:
// thumbnail, name, size, progress, and remove. Send waits for every upload; a refusal is said on
// its own chip and that image is not sent. The chips outlive leaving the thread, as the draft
// text does (FR-091); an unsent upload expires on the service after a day. An upload belongs to
// one conversation, so the chips are kept per conversation: when a thread moves to another one,
// the old chips go (their uploads aborted, their thumbnails released, the unsent images deleted).

export const MAX_ATTACHMENTS = 5;
export const MAX_BYTES = 10_485_760;
export const IMAGE_TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp"] as const;
const ACCEPT = IMAGE_TYPES.join(",");

/** One image in the box: uploading, attached (``id`` set), or refused (``error`` set). */
export interface Chip {
  key: string;
  name: string;
  size: number;
  url: string | null; // a local object URL for the thumbnail
  state: "uploading" | "done" | "failed";
  progress: number; // 0..1
  id: string | null;
  error: { code: string; params: Record<string, unknown> } | null;
}

/** Whether Send may be pressed for this text and these chips (blocked states aside): never while
 * an image uploads, and only with text or at least one attached image. */
export function sendState(text: string, chips: readonly Chip[]): "uploading" | "empty" | "ready" {
  if (chips.some((c) => c.state === "uploading")) return "uploading";
  if (text.trim() === "" && !chips.some((c) => c.state === "done")) return "empty";
  return "ready";
}

/** The ids to send with a message, in the order the images were added. */
export function readyIds(chips: readonly Chip[]): string[] {
  return chips.flatMap((c) => (c.state === "done" && c.id ? [c.id] : []));
}

/** Files as chips, in order: images within the limits upload; the rest (and any past the fifth
 * counting the chips already there) are refused here, each with its reason. */
export function planChips(existing: readonly Chip[], files: readonly File[], makeKey: () => string): { chip: Chip; file: File | null }[] {
  let room = MAX_ATTACHMENTS - existing.filter((c) => c.state !== "failed").length;
  return files.map((file) => {
    const base = { key: makeKey(), name: file.name, size: file.size, url: null, progress: 0, id: null };
    const refuse = (code: string, params: Record<string, unknown> = {}) => ({
      chip: { ...base, state: "failed" as const, error: { code, params } },
      file: null,
    });
    if (!(IMAGE_TYPES as readonly string[]).includes(file.type)) return refuse("not_an_image");
    if (file.size > MAX_BYTES) return refuse("attachment_too_large", { max: MAX_BYTES });
    if (room <= 0) return refuse("too_many_attachments", { max: MAX_ATTACHMENTS });
    room -= 1;
    return { chip: { ...base, state: "uploading" as const, error: null }, file };
  });
}

// --- the per-conversation store: chips survive leaving and coming back to a thread -----------

const EMPTY: Chip[] = [];
const chipsOf = new Map<string, Chip[]>();
const boxOf = new Map<string, string>(); // a thread (its scope) to the box of its conversation now
const listeners = new Map<string, Set<() => void>>();
const uploads = new Map<string, AbortController>(); // by chip key
let counter = 0;

function read(box: string): Chip[] {
  return chipsOf.get(box) ?? EMPTY;
}

function write(box: string, change: (chips: Chip[]) => Chip[]) {
  const next = change(read(box));
  if (next.length === 0) chipsOf.delete(box);
  else chipsOf.set(box, next);
  listeners.get(box)?.forEach((l) => l());
}

function patch(box: string, key: string, over: Partial<Chip>) {
  write(box, (chips) => chips.map((c) => (c.key === key ? { ...c, ...over } : c)));
}

function forget(chip: Chip) {
  uploads.get(chip.key)?.abort();
  uploads.delete(chip.key);
  if (chip.url) URL.revokeObjectURL(chip.url);
}

/** A box no message can be sent from any more (its conversation changed): every chip goes. Its
 * uploads are aborted, thumbnails released, and attached images deleted on the service. */
export function disposeBox(box: string) {
  const chips = chipsOf.get(box);
  if (!chips) return;
  chipsOf.delete(box);
  for (const c of chips) {
    forget(c);
    if (c.state === "done" && c.id) void removeAttachment(c.id).catch(() => undefined);
  }
  listeners.get(box)?.forEach((l) => l());
}

/** The box of a message box whose project is not known yet: always empty, never uploaded to. */
const NO_BOX = "\u0000none";

/** The box of a thread's message box in one conversation. */
export function boxKey(scope: string, conversation: string | null): string {
  return `${scope}\u0000${conversation ?? ""}`;
}

function thumbnail(file: File): string | null {
  try {
    return URL.createObjectURL(file);
  } catch {
    return null; // no thumbnail (an old browser or a test): the chip still names the file
  }
}

/** The chips of one message box (``scope``: its project and thread) in ``conversation``, and what
 * can be done to them. ``target`` is where uploads go (the session's card); null while there is
 * none. When the thread's conversation changes, the previous conversation's chips are disposed.
 * While the project is not known yet (``scope`` null) the box is empty, nothing it had is
 * disposed and nothing is uploaded. */
export function useAttachments(scope: string | null, conversation: string | null, target: { card: string } | null) {
  const box = scope === null ? NO_BOX : boxKey(scope, conversation);
  const upTo = scope === null ? null : target;
  useEffect(() => {
    if (scope === null) return;
    const before = boxOf.get(scope);
    if (before !== undefined && before !== box) disposeBox(before);
    boxOf.set(scope, box);
  }, [scope, box]);
  const subscribe = useCallback(
    (listener: () => void) => {
      const set = listeners.get(box) ?? new Set();
      set.add(listener);
      listeners.set(box, set);
      return () => {
        set.delete(listener);
        if (set.size === 0) listeners.delete(box);
      };
    },
    [box],
  );
  const chips = useSyncExternalStore(subscribe, () => read(box));

  const add = useCallback(
    (files: readonly File[]) => {
      if (files.length === 0 || box === NO_BOX) return; // no project yet: nothing to upload to
      const planned = planChips(read(box), files, () => `c${(counter += 1)}`);
      for (const p of planned) if (p.file) p.chip.url = thumbnail(p.file);
      write(box, (cur) => [...cur, ...planned.map((p) => p.chip)]);
      for (const { chip, file } of planned) {
        if (!file) continue;
        if (!upTo) {
          if (chip.url) URL.revokeObjectURL(chip.url);
          patch(box, chip.key, { state: "failed", url: null, error: { code: "no_conversation", params: {} } });
          continue;
        }
        const abort = new AbortController();
        uploads.set(chip.key, abort);
        uploadAttachment(upTo, file, (progress) => patch(box, chip.key, { progress }), abort.signal).then(
          (a: Attachment) => {
            uploads.delete(chip.key);
            // Removed while it uploaded: the service got it anyway, so take it back.
            if (!read(box).some((c) => c.key === chip.key)) void removeAttachment(a.id).catch(() => undefined);
            else patch(box, chip.key, { state: "done", progress: 1, id: a.id, name: a.name, size: a.size });
          },
          (err: unknown) => {
            uploads.delete(chip.key);
            if (err instanceof ApiError && err.code === "aborted") return; // removed by the user
            // A refused image shows no thumbnail (its chip says why): its object URL goes now.
            if (chip.url) URL.revokeObjectURL(chip.url);
            patch(box, chip.key, {
              state: "failed",
              url: null,
              error: err instanceof ApiError ? { code: err.code, params: err.params } : { code: "unknown_error", params: {} },
            });
          },
        );
      }
    },
    [box, upTo],
  );

  const remove = useCallback(
    (key: string) => {
      const chip = read(box).find((c) => c.key === key);
      if (!chip) return;
      forget(chip);
      write(box, (cur) => cur.filter((c) => c.key !== key));
      // An attached image is unsent until a message names it: removing it deletes it on the service.
      if (chip.state === "done" && chip.id) void removeAttachment(chip.id).catch(() => undefined);
    },
    [box],
  );

  /** After a delivery: the sent images leave the box (a refused one stays, with its reason). */
  const clearSent = useCallback(
    (ids: readonly string[]) => {
      const sent = new Set(ids);
      for (const c of read(box)) if (c.id && sent.has(c.id)) forget(c);
      write(box, (cur) => cur.filter((c) => !(c.id && sent.has(c.id))));
    },
    [box],
  );

  return { chips, add, remove, clearSent };
}

/** The files of a pick, paste or drop, in order (planChips refuses any that is not an image). */
export function filesOf(list: FileList | null | undefined): File[] {
  return Array.from(list ?? []);
}

/** A chip's refusal in words, from the catalogue. */
function useRefusal() {
  const { t, i18n } = useTranslation();
  return (error: NonNullable<Chip["error"]>) => {
    // Writing turned off is one concept with one text, the same the Attach button says.
    if (error.code === "composer_disabled") return t("attach.blocked.composer_disabled");
    const raw = typeof error.params.max === "number" ? error.params.max : null;
    const max =
      raw === null ? "" : error.code === "attachment_too_large" ? sizeText(raw, i18n.language) : formatCount(raw, i18n.language);
    return errorText(t, new ApiError(0, error.code, error.params), ["attach.errors", "errors"], { max });
  };
}

/** "Attach image": a button for a hidden file input. ``reason`` (with ``reasonId``) says why it is
 * off; ``describedBy`` points at a reason said elsewhere (the box's own). */
export function AttachButton({
  onFiles,
  disabled,
  reason,
  describedBy,
  compact = false,
  why = null,
}: {
  onFiles: (files: File[]) => void;
  disabled: boolean;
  reason: string | null;
  describedBy?: string;
  /** 010 (a phone's one-row box): the icon alone, named; off, it stays pressable and a press shows
   *  why (``reason``, else ``why``) on screen (FR-011). */
  compact?: boolean;
  why?: string | null;
}) {
  const { t } = useTranslation();
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const described = [reason ? `${id}-reason` : undefined, disabled ? describedBy : undefined].filter(Boolean).join(" ");
  // The file picker both forms open (never focusable itself: the button is).
  const picker = (
    <input
      ref={input}
      type="file"
      className="visually-hidden"
      accept={ACCEPT}
      multiple
      tabIndex={-1}
      aria-hidden="true"
      disabled={disabled}
      onChange={(e) => {
        onFiles(filesOf(e.target.files));
        e.target.value = ""; // the same file can be picked again after a removal
      }}
    />
  );
  if (compact)
    return (
      <span className="attach attach-compact">
        {picker}
        <button
          type="button"
          className="button button-quiet icon-button composer-tool attach-button touch-target"
          aria-label={t("attach.button")}
          aria-disabled={disabled || undefined}
          aria-describedby={described || undefined}
          onClick={(e) => {
            if (!disabled) input.current?.click();
            else if (reason ?? why) showWhy(reason ?? why ?? "", e.currentTarget);
          }}
        >
          <Icon name="image" size={20} />
        </button>
        {reason && (
          <span id={`${id}-reason`} className="visually-hidden">
            {reason}
          </span>
        )}
      </span>
    );
  return (
    <span className="attach">
      {picker}
      <button
        type="button"
        className="button button-quiet attach-button"
        disabled={disabled}
        aria-describedby={described || undefined}
        onClick={() => input.current?.click()}
      >
        <Icon name="image" size={18} />
        <span>{t("attach.button")}</span>
      </button>
      {reason && (
        <span id={`${id}-reason`} className="attach-reason">
          {reason}
        </span>
      )}
    </span>
  );
}

/** The chips in the message box, in the order they were added. ``describedBy`` says why removing
 * is off (the lock line), while ``disabled``. */
export function AttachmentChips({
  chips,
  onRemove,
  disabled,
  describedBy,
}: {
  chips: readonly Chip[];
  onRemove: (key: string) => void;
  disabled: boolean;
  describedBy?: string;
}) {
  const { t, i18n } = useTranslation();
  const refusal = useRefusal();
  if (chips.length === 0) return null;
  const percent = new Intl.NumberFormat(i18n.language, { style: "percent" });
  return (
    <ul className="attach-chips" aria-label={t("attach.list_label")}>
      {chips.map((c) => (
        <li key={c.key} className={`attach-chip${c.state === "failed" ? " is-failed" : ""}`}>
          <span className="attach-thumb" aria-hidden="true">
            {c.state === "failed" ? <Icon name="close" size={18} /> : c.url ? <img src={c.url} alt="" /> : <Icon name="image" size={18} />}
          </span>
          <span className="attach-meta">
            <span className="attach-name">
              <Ltr value={c.name} />
            </span>
            {c.state === "uploading" ? (
              <span className="attach-sub">
                <span>{t("attach.uploading", { percent: percent.format(c.progress) })}</span>
                <progress className="attach-progress" max={1} value={c.progress} aria-label={t("attach.progress_label", { name: c.name })} />
              </span>
            ) : c.state === "failed" && c.error ? (
              <span className="attach-sub attach-error" role="alert">
                {refusal(c.error)}
              </span>
            ) : (
              <span className="attach-sub">
                <bdi>{sizeText(c.size, i18n.language)}</bdi>
              </span>
            )}
          </span>
          <button
            type="button"
            className="chip-x attach-remove touch-target"
            disabled={disabled}
            aria-describedby={disabled ? describedBy : undefined}
            aria-label={t("attach.remove", { name: c.name })}
            onClick={() => onRemove(c.key)}
          >
            <Icon name="close" size={16} />
          </button>
        </li>
      ))}
    </ul>
  );
}

/** The images a message was sent with, in the thread's record: a fixed box (--thumb, no layout shift),
 * loaded lazily, opening full size in a new tab. */
export function SentAttachments({ attachments }: { attachments: readonly Attachment[] }) {
  const { t, i18n } = useTranslation();
  if (attachments.length === 0) return null;
  return (
    <ul className="attach-chips message-attachments" aria-label={t("attach.sent_label")}>
      {attachments.map((a) => (
        <li key={a.id}>
          <a
            className="attach-chip attach-chip-sent"
            href={attachmentUrl(a.id)}
            target="_blank"
            rel="noopener noreferrer"
            aria-label={t("attach.open", { name: a.name, size: sizeText(a.size, i18n.language) })}
          >
            <span className="attach-thumb">
              <img src={attachmentUrl(a.id)} alt="" loading="lazy" decoding="async" />
            </span>
            <span className="attach-meta">
              <span className="attach-name">
                <Ltr value={a.name} />
              </span>
              <span className="attach-sub">
                <bdi>{sizeText(a.size, i18n.language)}</bdi>
              </span>
            </span>
          </a>
        </li>
      ))}
    </ul>
  );
}
