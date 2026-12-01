import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, ApiError, fileStatus, fileUrl, type FileKind, type FileRef } from "../api";
import { Icon, type IconName } from "../components/Icon";
import { Ltr } from "../components/Ltr";
import { Modal } from "../components/Modal";
import { formatCount, sizeText } from "../components/numbers";
import { errorText } from "./ConversationList";
import { closeFile, fileName, openFile, type OpenFile } from "./fileView";
import { FileNotes } from "./FileNotes";
import { pinKind } from "./workbench";

// Files an agent named in a reply (004 US4, research P3 and P5): chips under the reply, and the
// file itself in a drawer or a phone sheet. Every look at a file asks the
// service again: a file that is gone says so, never a copy from before. Video, audio, an image
// and plain text show here; a PDF and anything else open in a new tab or download (embedding a
// PDF would need a looser CSP). Open on this computer only when the service says this browser is
// on its computer (`me.local`).

const KINDS: readonly FileKind[] = ["video", "audio", "image", "pdf", "text", "other"];

/** A kind the board knows; anything else is read as "other". */
export function kindOf(file: FileRef): FileKind {
  return KINDS.includes(file.kind) ? file.kind : "other";
}

export const ICONS: Record<FileKind, IconName> = {
  video: "video",
  audio: "audio",
  image: "image",
  pdf: "record",
  text: "record",
  other: "file",
};

/** The files a reply names, as chips (only from its own `files`, and only with its conversation). */
export function FileChips({ conversation, files }: { conversation: string | null; files: readonly FileRef[] | undefined }) {
  const { t, i18n } = useTranslation();
  if (!conversation || !files?.length) return null;
  return (
    <ul className="file-chips" aria-label={t("file.chips_label")}>
      {files.map((f) => {
        const kind = kindOf(f);
        return (
          <li key={f.rel}>
            <button type="button" className="file-chip" title={f.rel} onClick={() => openFile({ conversation, file: f })}>
              <Icon name={ICONS[kind]} size={18} />
              <span className="file-chip-name">
                <Ltr value={fileName(f)} />
              </span>
              <span className="visually-hidden">{t(`file.kind.${kind}`)}</span>
              <bdi className="file-chip-size">{sizeText(f.size, i18n.language)}</bdi>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

/** The board inside a desktop app's own window (WebKit with no browser around it, or pywebview).
 *  A new tab there opens the computer's browser, which holds none of the app's sign-in. */
export function inAppWindow(ua: string = navigator.userAgent, w: object = window): boolean {
  if ("pywebview" in w) return true;
  // A Mac app's WebKit view says AppleWebKit with none of a browser's own words after it.
  return /\(Macintosh;/.test(ua) && /AppleWebKit/.test(ua) && !/Safari\/|Firefox\/|Chrome\//.test(ua);
}

type Loaded =
  | { state: "loading" }
  | { state: "gone" }
  | { state: "stale" } // 007: the version asked for is not the file now; nothing is shown
  | { state: "ready"; text?: string; truncated?: boolean }
  | { state: "no_preview" }
  | { state: "failed"; message: string };

/** The open file: its name and actions, then the file itself where the board can show it. */
export function FileViewer({ open, local }: { open: OpenFile; local: boolean }) {
  const { t, i18n } = useTranslation();
  const titleId = useId();
  const { conversation, file } = open;
  const version = open.version ?? null;
  const v = version?.v ?? null;
  const kind = kindOf(file);
  const name = fileName(file);
  const [loaded, setLoaded] = useState<{ key: string; value: Loaded } | null>(null);
  const [opened, setOpened] = useState<{ busy: boolean; message: string | null }>({ busy: false, message: null });
  // Expanded over the whole window: where the video was and whether it played, so it goes on so.
  const [expanded, setExpanded] = useState<{ at: number; playing: boolean } | null>(null);
  const video = useRef<HTMLVideoElement>(null);
  const key = `${conversation}\u0000${file.rel}\u0000${v ?? ""}`;
  const [shownKey, setShownKey] = useState(key);
  if (shownKey !== key) {
    setShownKey(key);
    setOpened({ busy: false, message: null });
    setExpanded(null);
  }

  // Asked of the service each time a file is shown (never from before).
  useEffect(() => {
    let live = true;
    const done = (value: Loaded) => live && setLoaded({ key, value });
    const failed = (err: unknown) =>
      err instanceof ApiError && err.code === "not_found"
        ? done({ state: "gone" })
        : err instanceof ApiError && err.code === "stale_version"
          ? done({ state: "stale" })
          : err instanceof ApiError && err.code === "not_previewable"
          ? done({ state: "no_preview" })
            : done({ state: "failed", message: errorText(t, err, ["file.error", "errors"]) });
    if (kind === "text")
      api.filePreview(conversation, file.rel, v).then((p) => done({ state: "ready", text: p.text, truncated: p.truncated }), failed);
    else fileStatus(conversation, file.rel, v).then((s) => done(s === "gone" ? { state: "gone" } : { state: "ready" }), failed);
    return () => {
      live = false;
    };
  }, [key, kind, conversation, file.rel, v, t]);

  const value: Loaded = loaded?.key === key ? loaded.value : { state: "loading" };
  const gone = value.state === "gone" || value.state === "stale";
  const src = fileUrl(conversation, file.rel, false, v);
  // 007 US1: notes are pinned on one version the file still is, of a kind they can be placed on.
  const pins = open.notes && version ? pinKind(kind) : null;
  const showFailed = () => setLoaded({ key, value: { state: "no_preview" } });

  // The version shown, when one is: a file changed since opens nothing rather than something else.
  const openHere = async () => {
    setOpened({ busy: true, message: null });
    try {
      await api.fileOpen(conversation, file.rel, v);
      setOpened({ busy: false, message: t("file.opened_local") });
    } catch (err) {
      const code = err instanceof ApiError ? err.code : null;
      if (code === "not_found" || code === "stale_version") {
        // Said once, as the viewer says it: the file (or that version of it) is not there.
        setLoaded({ key, value: { state: code === "not_found" ? "gone" : "stale" } });
        setOpened({ busy: false, message: null });
        return;
      }
      setOpened({ busy: false, message: errorText(t, err, ["file.error", "errors"]) });
    }
  };

  const expand = () => {
    const at = video.current?.currentTime ?? 0;
    const playing = video.current ? !video.current.paused : false;
    video.current?.pause();
    setExpanded({ at, playing });
  };

  return (
    <div className="file-viewer" aria-labelledby={titleId} role="region">
      {expanded && value.state === "ready" && (
        // Over the whole window and inside the app, so it keeps the app's sign-in; Escape, Close
        // or the backdrop puts the viewer back as it was.
        <Modal className="file-expanded" label={name} onClose={() => setExpanded(null)} initialFocus=".file-expanded-close" backdropClose>
          <header className="file-expanded-head">
            <p className="file-expanded-name">
              <Ltr value={name} />
            </p>
            <button type="button" className="button button-quiet file-expanded-close" onClick={() => setExpanded(null)}>
              <Icon name="close" size={18} />
              <span>{t("context.close")}</span>
            </button>
          </header>
          {kind === "video" ? (
            <video
              className="file-expanded-media"
              src={src}
              controls
              autoPlay={expanded.playing}
              onLoadedMetadata={(e) => {
                e.currentTarget.currentTime = expanded.at;
              }}
            />
          ) : kind === "image" ? (
            <img className="file-expanded-media" src={src} alt={name} />
          ) : (
            <pre className="file-text file-expanded-text" dir="auto" tabIndex={0} aria-label={t("file.text_label", { name })}>
              {value.text}
            </pre>
          )}
        </Modal>
      )}
      <header className="file-head">
        <h2 id={titleId} className="file-title" tabIndex={-1} title={file.rel}>
          <Icon name={ICONS[kind]} size={18} />
          <span className="file-title-name">
            <Ltr value={name} />
          </span>
        </h2>
        <button type="button" className="button button-quiet file-close" onClick={() => closeFile()}>
          <Icon name="close" size={18} />
          <span>{t("context.close")}</span>
        </button>
      </header>
      <p className="file-facts">
        <span>{t(`file.kind.${kind}`)}</span>
        {version && <span>{t("workbench.files.version", { n: formatCount(version.n, i18n.language), of: formatCount(version.of, i18n.language) })}</span>}
        <bdi>{sizeText(file.size, i18n.language)}</bdi>
        <span className="file-path mono">
          <Ltr value={file.rel} />
        </span>
      </p>
      {!gone && (
        <div className="file-actions">
          <a className="button" href={fileUrl(conversation, file.rel, true, v)} download={name}>
            <Icon name="download" size={18} />
            <span>{t("file.download")}</span>
          </a>
          {value.state === "ready" && (kind === "video" || kind === "image" || kind === "text") && (
            <button type="button" className="button" onClick={expand}>
              <Icon name="expand" size={18} />
              <span>{t("file.expand")}</span>
            </button>
          )}
          {!inAppWindow() && (
            <a className="button" href={src} target="_blank" rel="noopener noreferrer">
              <Icon name="open_app" size={18} />
              <span>{t("file.new_tab")}</span>
            </a>
          )}
          {local && kind !== "other" && (
            <button type="button" className="button" disabled={opened.busy} aria-busy={opened.busy} onClick={() => void openHere()}>
              <Icon name="open_app" size={18} />
              <span>{t("file.open_local")}</span>
            </button>
          )}
        </div>
      )}
      <p className="file-result" role="status">
        {opened.message}
      </p>
      <div className="file-body">
        {value.state === "loading" ? (
          <p className="context-note">{t("board.loading")}</p>
        ) : value.state === "gone" ? (
          <p className="context-note file-gone" role="alert">
            {t("file.error.not_found")}
          </p>
        ) : value.state === "stale" ? (
          <p className="context-note file-gone" role="alert">
            {t("workbench.files.stale")}
          </p>
        ) : value.state === "failed" ? (
          <p className="thread-result" role="alert">
            {value.message}
          </p>
        ) : pins && open.notes && version && value.state === "ready" ? (
          <FileNotes
            key={version.id}
            conversation={conversation}
            rel={file.rel}
            name={name}
            kind={pins}
            src={src}
            text={value.text ?? ""}
            truncated={value.truncated === true}
            version={version}
            target={open.notes}
            onMediaError={showFailed}
          />
        ) : value.state === "no_preview" || kind === "other" ? (
          <p className="context-note">{t("file.no_preview")}</p>
        ) : kind === "pdf" ? (
          <p className="context-note">{t("file.pdf_hint")}</p>
        ) : kind === "video" ? (
          <video ref={video} className="file-media" src={src} controls preload="metadata" onError={showFailed} />
        ) : kind === "audio" ? (
          <audio className="file-audio" src={src} controls preload="metadata" onError={showFailed} />
        ) : kind === "image" ? (
          <img className="file-media" src={src} alt={name} onError={showFailed} />
        ) : (
          <>
            {value.truncated && <p className="context-note">{t("file.truncated")}</p>}
            <pre className="file-text" dir="auto" tabIndex={0} aria-label={t("file.text_label", { name })}>
              {value.text}
            </pre>
          </>
        )}
      </div>
    </div>
  );
}

/** The open file over the board (not beside a thread at wide widths): a drawer from the end side
 *  from 768px, as the live session's; a full-screen sheet on a phone. Modal: focus stays inside,
 *  Escape closes it, and focus goes back to the chip that opened it. */
export function FileDialog({ open, local, phone }: { open: OpenFile; local: boolean; phone: boolean }) {
  // closeFile returns focus to the chip itself, once the dialog has gone.
  return (
    <Modal
      className={phone ? "file-sheet" : "drawer file-drawer"}
      label={fileName(open.file)}
      onClose={() => closeFile()}
      initialFocus=".file-title"
      returnFocus={false}
      backdropClose
    >
      <FileViewer open={open} local={local} />
    </Modal>
  );
}
