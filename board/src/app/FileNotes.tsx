import { useCallback, useEffect, useId, useRef, useState, type CSSProperties, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, type FileMark, type FileNote, type NoteKind } from "../api";
import { Icon } from "../components/Icon";
import { slot, withIslands } from "../components/Ltr";
import { UserName, useLockLine } from "../components/LockMark";
import { countOptions, formatCount } from "../components/numbers";
import { errorText } from "./ConversationList";
import type { OpenVersion } from "./fileView";
import { cardFor, ROOM, useLive } from "./live";
import { clockText, nudge, pinAt, pinsShown, unsentCount } from "./workbench";

// 007 US1 (research W3, W9.8 to W9.10): notes pinned on one version of a file an agent named.
// A pin is a place on an image or a video frame (with its time), a line of text, or a PDF page
// (a page note in the list: the PDF itself opens in a new tab). Notes are kept as typed (XI) and
// are never sent until Send is pressed; Send goes through the composer's own guards, so it is off
// with the composer's reason while the session is locked, busy or waiting on you (FR-003). Marks
// (Approved, Needs changes) are recorded and shown, never sent. Placing a pin works by touch,
// pointer and keyboard: "Add a note" puts it at the centre, a tap moves it, arrow keys nudge it.

type PinKind = Extract<NoteKind, "image" | "video" | "text" | "pdf">;

interface Draft {
  x_pct: number;
  y_pct: number;
  t_ms: number | null;
  page: number | null;
  text: string;
}

const NOTE_MAX = 1000; // characters (data-model file_note.text); the service checks it too

export function FileNotes({
  conversation,
  rel,
  name,
  kind,
  src,
  text,
  truncated,
  version,
  target,
  onMediaError,
}: {
  conversation: string;
  rel: string;
  name: string;
  kind: PinKind;
  src: string;
  text: string;
  truncated: boolean;
  version: OpenVersion;
  target: { project: string | null; thread: string };
  onMediaError: () => void;
}) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language;
  const { cards } = useLive();
  const card = cardFor(cards, target.thread);
  const who = target.thread === ROOM ? t("room.lead") : target.thread;
  const lockLine = useLockLine(card?.session_lock ?? null);
  const ids = useId();
  const [notes, setNotes] = useState<FileNote[] | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [result, setResult] = useState<{ text: string; alert: boolean } | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [mark, setMark] = useState<FileMark | null>(version.mark);
  const [stale, setStale] = useState(false);
  const [nowMs, setNowMs] = useState(0);
  const video = useRef<HTMLVideoElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const draftPin = useRef<HTMLButtonElement>(null);
  const pageInput = useRef<HTMLInputElement>(null);
  const focusDraft = useRef(false);

  // This version's notes, as the service has them now: one function for the first read and after
  // each change, so both always ask about the same version.
  const fetchNotes = useCallback(() => api.notes(conversation, rel, version.id).then((r) => r.notes), [conversation, rel, version.id]);
  useEffect(() => {
    let live = true;
    fetchNotes().then(
      (n) => live && setNotes(n),
      (err: unknown) => live && setFailed(errorText(t, err, ["workbench.notes.errors", "errors"])),
    );
    return () => {
      live = false;
    };
  }, [fetchNotes, t]);

  // A new draft takes focus where it is placed: its pin, or the page number of a PDF note.
  useEffect(() => {
    if (!draft || !focusDraft.current) return;
    focusDraft.current = false;
    (kind === "pdf" ? pageInput.current : draftPin.current)?.focus();
  }, [draft, kind]);

  const refresh = async () => {
    try {
      setNotes(await fetchNotes());
      setFailed(null);
    } catch (err) {
      setFailed(errorText(t, err, ["workbench.notes.errors", "errors"]));
    }
  };

  /** A refusal in the reader's words; a version changed since is said once, for the whole file. */
  const refused = (err: unknown) => {
    if (err instanceof ApiError && err.code === "stale_version") {
      setStale(true);
      setDraft(null);
      setResult(null);
      return;
    }
    const params: Record<string, string> = { name: who };
    if (err instanceof ApiError)
      for (const [k, v] of Object.entries(err.params)) params[k] = typeof v === "number" ? formatCount(v, lang) : String(v);
    if (err instanceof ApiError && err.code === "notes_too_long") {
      const fit = typeof err.params.fit === "number" ? err.params.fit : 0;
      setResult({ text: t("workbench.notes.errors.notes_too_long", countOptions(fit, lang)), alert: true });
      return;
    }
    if (err instanceof ApiError && err.code === "locked" && lockLine) {
      setResult({ text: lockLine.text, alert: true });
      return;
    }
    setResult({ text: errorText(t, err, ["workbench.notes.errors", "composer.result", "errors"], params), alert: true });
  };

  const act = async (work: () => Promise<string | null>) => {
    setBusy(true);
    setResult(null);
    try {
      const said = await work();
      if (said) setResult({ text: said, alert: false });
    } catch (err) {
      refused(err);
    } finally {
      setBusy(false);
    }
    await refresh();
  };

  const startDraft = () => {
    let at: Draft = { x_pct: 50, y_pct: 50, t_ms: null, page: null, text: "" };
    if (kind === "video" && video.current) {
      video.current.pause();
      at = { ...at, t_ms: Math.round(video.current.currentTime * 1000) };
    } else if (kind === "text") {
      // The middle of what is in view, at the start edge of the line.
      const box = scroller.current;
      const mid = box && box.scrollHeight > 0 ? ((box.scrollTop + box.clientHeight / 2) / box.scrollHeight) * 100 : 50;
      at = { ...at, x_pct: 0, y_pct: Math.round(Math.min(100, Math.max(0, mid)) * 10) / 10 };
    } else if (kind === "pdf") at = { ...at, x_pct: 0, y_pct: 0, page: 1 };
    focusDraft.current = true;
    setResult(null);
    setDraft(at);
  };

  const place = (e: MouseEvent<HTMLDivElement>) => {
    if (!draft) return;
    const at = pinAt(e.currentTarget.getBoundingClientRect(), e.clientX, e.clientY);
    setDraft({ ...draft, ...at, x_pct: kind === "text" ? 0 : at.x_pct });
    draftPin.current?.focus();
  };

  const onPinKey = (e: KeyboardEvent<HTMLButtonElement>) => {
    if (!draft) return;
    const moved = nudge(draft, e.key, e.shiftKey);
    if (!moved) return;
    e.preventDefault();
    setDraft({ ...draft, ...moved, x_pct: kind === "text" ? 0 : moved.x_pct });
  };

  const save = () =>
    draft &&
    void act(async () => {
      await api.addNote(conversation, {
        version_id: version.id,
        kind,
        x_pct: draft.x_pct,
        y_pct: draft.y_pct,
        t_ms: kind === "video" ? draft.t_ms : null,
        page: kind === "pdf" ? draft.page : null,
        text: draft.text,
      });
      setDraft(null);
      return t("workbench.notes.added");
    });

  const send = () =>
    void act(async () => {
      const r = await api.sendNotes(conversation, version.id);
      return t("workbench.notes.sent", countOptions(r.sent, lang, { name: who }));
    });

  const setMarkTo = (next: FileMark["mark"]) =>
    void act(async () => {
      const r = await api.markVersion(conversation, version.id, mark?.mark === next ? null : next);
      setMark(r.mark);
      return null;
    });

  const pct = (v: number) => new Intl.NumberFormat(lang, { style: "percent", maximumFractionDigits: 0 }).format(v / 100);
  const list = notes ?? [];
  const unsent = unsentCount(list);
  // As the composer: no session, or a box that is off, says why; the lock says who and when.
  const blocked = card === null ? "offline" : card.composer_available ? null : (card.composer_block_reason ?? "unknown");
  const blockedText =
    blocked === null
      ? null
      : blocked === "locked" && lockLine
        ? lockLine.text
        : t(`composer.blocked.${blocked}`, { defaultValue: t("composer.blocked.unknown") });
  const sendWhy = blockedText ?? (unsent === 0 ? t("workbench.notes.none_unsent") : null);
  const numbered = new Map(list.map((n, i) => [n.id, i + 1]));
  const shown = pinsShown(list, kind, nowMs);

  if (stale)
    return (
      <p className="context-note file-gone" role="alert">
        {t("workbench.files.stale")}
      </p>
    );

  const pins = (
    <>
      {shown.map((n) => (
        <span
          key={n.id}
          className={`pin${n.state === "unsent" ? "" : " pin-sent"}`}
          aria-hidden="true"
          style={pinStyle(kind, n.x_pct, n.y_pct)}
        >
          {formatCount(numbered.get(n.id) ?? 0, lang)}
        </span>
      ))}
      {draft && kind !== "pdf" && (
        <button
          ref={draftPin}
          type="button"
          className="pin pin-draft"
          style={pinStyle(kind, draft.x_pct, draft.y_pct)}
          aria-label={
            kind === "text"
              ? t("workbench.notes.pin_line", { y: pct(draft.y_pct) })
              : t("workbench.notes.pin_place", { x: pct(draft.x_pct), y: pct(draft.y_pct) })
          }
          aria-describedby={`${ids}-hint`}
          onKeyDown={onPinKey}
          onClick={(e) => e.stopPropagation()}
        >
          <Icon name="new" size={16} />
        </button>
      )}
    </>
  );

  const layer = (media: ReactNode, extra = "") => (
    <div className={`pin-frame ${extra}`.trim()}>
      {media}
      {/* Taps place the draft's pin; the list below is what assistive technology reads. */}
      <div className="pin-layer" data-placing={draft ? "true" : undefined} onClick={place}>
        {pins}
      </div>
    </div>
  );

  return (
    <div className="file-notes">
      {kind === "image" && layer(<img className="file-media pin-media" src={src} alt={name} onError={onMediaError} />)}
      {kind === "video" &&
        layer(
          <video
            ref={video}
            className="file-media pin-media"
            src={src}
            controls
            preload="metadata"
            onError={onMediaError}
            onTimeUpdate={(e) => setNowMs(Math.round(e.currentTarget.currentTime * 1000))}
            onSeeked={(e) => {
              const at = Math.round(e.currentTarget.currentTime * 1000);
              setNowMs(at);
              if (draft) setDraft({ ...draft, t_ms: at }); // the note is on the frame shown
            }}
          />,
        )}
      {kind === "text" && (
        <>
          {truncated && <p className="context-note">{t("file.truncated")}</p>}
          <div ref={scroller} className="file-text pin-text" tabIndex={0} role="region" aria-label={t("file.text_label", { name })}>
            {layer(<pre className="pin-text-body" dir="auto">{text}</pre>, "pin-frame-text")}
          </div>
        </>
      )}
      {kind === "pdf" && <p className="context-note">{t("file.pdf_hint")}</p>}

      <section className="notes" aria-labelledby={`${ids}-h`}>
        <h3 id={`${ids}-h`} className="notes-title">
          {t("workbench.notes.title")}
        </h3>
        {draft ? (
          <form
            className="note-draft"
            onSubmit={(e) => {
              e.preventDefault();
              save();
            }}
          >
            <p id={`${ids}-hint`} className="context-note">
              {t(kind === "pdf" ? "workbench.notes.hint_pdf" : kind === "text" ? "workbench.notes.hint_text" : "workbench.notes.hint_place")}
            </p>
            {kind === "video" && draft.t_ms !== null && (
              <p className="note-where">
                {t("workbench.notes.at_time", { time: clockText(draft.t_ms, lang) })}
              </p>
            )}
            {kind === "pdf" && (
              <label className="field" htmlFor={`${ids}-page`}>
                <span>{t("workbench.notes.page_label")}</span>
                <input
                  ref={pageInput}
                  id={`${ids}-page`}
                  type="number"
                  inputMode="numeric"
                  min={1}
                  step={1}
                  required
                  value={draft.page ?? ""}
                  onChange={(e) => setDraft({ ...draft, page: e.target.value === "" ? null : Math.max(1, Math.floor(Number(e.target.value))) })}
                />
              </label>
            )}
            <label className="field" htmlFor={`${ids}-text`}>
              <span>{t("workbench.notes.text_label")}</span>
              <textarea
                id={`${ids}-text`}
                dir="auto"
                rows={3}
                maxLength={NOTE_MAX}
                required
                value={draft.text}
                onChange={(e) => setDraft({ ...draft, text: e.target.value })}
              />
            </label>
            <div className="action-buttons">
              <button type="submit" className="button button-primary" disabled={busy || !draft.text.trim()} aria-busy={busy}>
                {t("workbench.notes.save")}
              </button>
              <button type="button" className="button" onClick={() => setDraft(null)}>
                {t("action.cancel")}
              </button>
            </div>
          </form>
        ) : (
          <div className="action-buttons">
            <button type="button" className="button" onClick={startDraft}>
              <Icon name="new" size={18} />
              <span>{t(kind === "pdf" ? "workbench.notes.add_page" : "workbench.notes.add")}</span>
            </button>
          </div>
        )}
        {failed && (
          <p className="thread-result" role="alert">
            {failed}
          </p>
        )}
        {notes === null && !failed ? (
          <p className="context-note">{t("board.loading")}</p>
        ) : list.length === 0 ? (
          notes !== null && <p className="empty">{t("workbench.notes.empty")}</p>
        ) : (
          <ol className="note-list">
            {list.map((n) => (
              <li key={n.id} className="note-item">
                <span className={`pin pin-static${n.state === "unsent" ? "" : " pin-sent"}`} aria-hidden="true">
                  {formatCount(numbered.get(n.id) ?? 0, lang)}
                </span>
                <div className="note-main">
                  <p className="note-meta">
                    {n.t_ms !== null && (
                      <button
                        type="button"
                        className="link-button"
                        onClick={() => {
                          if (video.current && n.t_ms !== null) video.current.currentTime = n.t_ms / 1000;
                        }}
                      >
                        {t("workbench.notes.at_time", { time: clockText(n.t_ms, lang) })}
                      </button>
                    )}
                    {n.page !== null && <span>{t("workbench.notes.page", { page: formatCount(n.page, lang) })}</span>}
                    {/* The pins on the media are hidden from assistive tech: the place is said here. */}
                    {(n.kind === "image" || n.kind === "video") && (
                      <span className="note-place">{t("workbench.notes.place", { x: pct(n.x_pct), y: pct(n.y_pct) })}</span>
                    )}
                    {n.kind === "text" && <span className="note-place">{t("workbench.notes.place_line", { y: pct(n.y_pct) })}</span>}
                    {!n.mine && (
                      <span>
                        <UserName name={n.author} removed={n.author_removed} />
                      </span>
                    )}
                    <span className="note-state">{t(`workbench.notes.state.${n.state}`)}</span>
                  </p>
                  {editing?.id === n.id ? (
                    <form
                      className="note-edit"
                      onSubmit={(e) => {
                        e.preventDefault();
                        const change = editing.text;
                        void act(async () => {
                          await api.editNote(n.id, { text: change });
                          setEditing(null);
                          return t("workbench.notes.saved");
                        });
                      }}
                    >
                      <label className="field" htmlFor={`${ids}-edit`}>
                        <span>{t("workbench.notes.text_label")}</span>
                        <textarea
                          id={`${ids}-edit`}
                          dir="auto"
                          rows={3}
                          maxLength={NOTE_MAX}
                          required
                          value={editing.text}
                          onChange={(e) => setEditing({ id: n.id, text: e.target.value })}
                        />
                      </label>
                      <div className="action-buttons">
                        <button type="submit" className="button button-primary" disabled={busy || !editing.text.trim()}>
                          {t("workbench.notes.save")}
                        </button>
                        <button type="button" className="button" onClick={() => setEditing(null)}>
                          {t("action.cancel")}
                        </button>
                      </div>
                    </form>
                  ) : (
                    <p className="note-text" dir="auto">
                      {n.text}
                    </p>
                  )}
                  {n.mine && n.state === "unsent" && editing?.id !== n.id && (
                    <div className="action-buttons">
                      <button type="button" className="button button-quiet" onClick={() => setEditing({ id: n.id, text: n.text })}>
                        {t("workbench.notes.edit")}
                      </button>
                      <button
                        type="button"
                        className="button button-quiet"
                        disabled={busy}
                        onClick={() =>
                          void act(async () => {
                            await api.deleteNote(n.id);
                            return t("workbench.notes.deleted");
                          })
                        }
                      >
                        {t("workbench.notes.delete")}
                      </button>
                    </div>
                  )}
                </div>
              </li>
            ))}
          </ol>
        )}
        <div className="action-buttons notes-actions">
          <button
            type="button"
            className="button button-primary"
            disabled={busy || unsent === 0 || blocked !== null}
            aria-busy={busy}
            aria-describedby={sendWhy ? `${ids}-why` : undefined}
            onClick={send}
          >
            <Icon name="send" size={18} />
            <span>{t("workbench.notes.send", countOptions(unsent, lang, { name: who }))}</span>
          </button>
          <button
            type="button"
            className="button"
            aria-pressed={mark?.mark === "approved"}
            disabled={busy}
            onClick={() => setMarkTo("approved")}
          >
            <Icon name="task_done" size={18} />
            <span>{t("workbench.mark.approved")}</span>
          </button>
          <button
            type="button"
            className="button"
            aria-pressed={mark?.mark === "changes"}
            disabled={busy}
            onClick={() => setMarkTo("changes")}
          >
            <Icon name="flag" size={18} />
            <span>{t("workbench.mark.changes")}</span>
          </button>
        </div>
        {sendWhy && (
          <p id={`${ids}-why`} className="thread-record-note">
            {sendWhy}
          </p>
        )}
        {mark && (
          <p className="thread-record-note">
            {mark.mine
              ? t(`workbench.mark.mine_${mark.mark}`)
              : withIslands(t(`workbench.mark.by_${mark.mark}`, { user: slot("user") }), { user: <UserName name={mark.user} removed={mark.user_removed} /> })}
          </p>
        )}
        <p className="thread-record-note">{t("workbench.notes.never_sent", { name: who })}</p>
        <p className={result?.alert ? "thread-result" : "file-result"} role={result?.alert ? "alert" : "status"}>
          {result?.text}
        </p>
      </section>
    </div>
  );
}

/** Where a pin sits on its media. Image and video coordinates are physical (from the left), as
 *  the media is never mirrored; a text pin sits at the start edge of its line. */
function pinStyle(kind: PinKind, x: number, y: number): CSSProperties {
  return kind === "text" ? { insetBlockStart: `${y}%`, insetInlineStart: "0" } : { left: `${x}%`, top: `${y}%` };
}
