import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type FileRef, type FileVersion, type WorkbenchFile } from "../api";
import { Icon } from "../components/Icon";
import { Ltr } from "../components/Ltr";
import { formatCount, sizeText } from "../components/numbers";
import { messageTime } from "../components/time";
import { errorText } from "./ConversationList";
import { ICONS } from "./FileViewer";
import { openFile, useOpenFile } from "./fileView";
import { ROOM, useLive } from "./live";
import { closeTool, toolOn, useProjectTools, type OpenTool } from "./workbench";

// 007 US1 (research W2, W9.6 to W9.8): every file this conversation's replies named, newest
// first, each with the versions Rubban saw. Rubban never copies a file, so only the version the
// file is now can be opened; an older one is listed as missing (Constitution V). When the list
// was read is said with it. Opening a version uses 004's viewer, which names that version on
// every request, so a file changed since shows nothing rather than something else.

// ``at``: when the service read the list (its clock), or null when it did not say: then no time
// is shown rather than this device's.
type Loaded = { state: "loading" } | { state: "failed"; message: string } | { state: "ready"; files: WorkbenchFile[]; more: boolean; at: string | null };

export function FilesPane({ tool, variant }: { tool: OpenTool; variant: "pane" | "sheet" }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language;
  const { threadMeta, threads } = useLive();
  const titleId = useId();
  const title = useRef<HTMLHeadingElement>(null);
  const name = tool.thread === ROOM ? t("room.lead") : tool.thread;
  const conversation = threadMeta[tool.thread]?.conversation ?? null;
  const notes = toolOn(useProjectTools(tool.project), "notes");
  const file = useOpenFile();
  // The newest reply's id as well as the count: once the thread's window is full the count stays
  // the same while new replies still arrive.
  const shown = threads[tool.thread] ?? [];
  const replies = `${shown.length}\u0000${shown[shown.length - 1]?.id ?? ""}`;
  const [loaded, setLoaded] = useState<{ key: string; conversation: string; value: Loaded } | null>(null);
  const [asked, setAsked] = useState(0); // Refresh
  // Read again when a reply arrives, when an opened file is closed (a mark may have changed) and
  // on Refresh: never kept from before.
  const key = `${conversation ?? ""}\u0000${replies}\u0000${file === null ? "" : "open"}\u0000${asked}`;

  useEffect(() => {
    if (!conversation || file !== null) return;
    let live = true;
    api.workbenchFiles(conversation).then(
      (r) =>
        live &&
        setLoaded({ key, conversation, value: { state: "ready", files: r.files, more: r.more, at: typeof r.at === "string" ? r.at : null } }),
      (err: unknown) =>
        live && setLoaded({ key, conversation, value: { state: "failed", message: errorText(t, err, ["workbench.files.errors", "workbench.errors", "errors"]) } }),
    );
    return () => {
      live = false;
    };
  }, [key, conversation, file, t]);

  useEffect(() => {
    if (variant === "pane") title.current?.focus();
  }, [variant]);

  // While a new read of the same conversation is on its way the last one stays, with when it was
  // read; another conversation's is never shown (loading until this one's arrives).
  const value: Loaded = loaded !== null && loaded.conversation === conversation ? loaded.value : { state: "loading" };

  const open = (f: WorkbenchFile, v: FileVersion) => {
    const ref: FileRef = { path: f.rel, rel: f.rel, size: v.size, kind: f.kind ?? "other" };
    openFile({
      conversation: conversation ?? "",
      file: ref,
      version: { id: v.id, v: v.v, n: v.n, of: v.of, mark: v.mark },
      notes: notes ? { project: tool.project, thread: tool.thread } : null,
    });
  };

  return (
    <div className={`files-pane files-pane-${variant}`} role="region" aria-labelledby={titleId}>
      <header className="context-head">
        <h2 id={titleId} ref={title} tabIndex={-1} className="context-title">
          {t("workbench.files.title", { name })}
        </h2>
        <button type="button" className="button button-quiet" onClick={() => closeTool()}>
          <Icon name="close" size={18} />
          <span>{t("context.close")}</span>
        </button>
      </header>
      <div className="files-body">
        {!conversation ? (
          <p className="empty">{t("workbench.files.no_conversation", { name })}</p>
        ) : value.state === "loading" ? (
          <p className="context-note">{t("board.loading")}</p>
        ) : value.state === "failed" ? (
          <p className="thread-result" role="alert">
            {value.message}
          </p>
        ) : (
          <>
            <p className="files-checked">
              {value.at !== null && <span>{t("workbench.files.checked", { time: messageTime(value.at, lang) })}</span>}
              <button type="button" className="button button-quiet" onClick={() => setAsked((n) => n + 1)}>
                <Icon name="retry" size={18} />
                <span>{t("workbench.files.refresh")}</span>
              </button>
            </p>
            {value.files.length === 0 ? (
              <p className="empty">{t("workbench.files.empty", { name })}</p>
            ) : (
              <ul className="files-list">
                {value.files.map((f) => (
                  <li key={f.rel} className="files-item">
                    <ul className="files-versions" aria-label={f.rel}>
                      {f.versions.map((v) => {
                        const body = (
                          <>
                            <span className="files-icon">
                              <Icon name={ICONS[f.kind ?? "other"]} size={18} />
                            </span>
                            <span className="files-text">
                              <span className="files-name" title={f.rel}>
                                <Ltr value={f.name} />
                              </span>
                              <span className="files-facts">
                                {t("workbench.files.version_size", {
                                  n: formatCount(v.n, lang),
                                  of: formatCount(v.of, lang),
                                  size: sizeText(v.size, lang),
                                })}
                                {!v.present && <span className="files-missing">{t("workbench.files.missing")}</span>}
                              </span>
                            </span>
                            {v.mark && (
                              <span className={`files-mark files-mark-${v.mark.mark}`}>
                                <Icon name={v.mark.mark === "approved" ? "task_done" : "flag"} size={16} />
                                <span>{t(`workbench.mark.${v.mark.mark}`)}</span>
                              </span>
                            )}
                          </>
                        );
                        return (
                          <li key={v.id}>
                            {v.present ? (
                              <button type="button" className={`files-row${v.current ? "" : " files-row-old"}`} onClick={() => open(f, v)}>
                                {body}
                              </button>
                            ) : (
                              <div className={`files-row files-row-missing${v.current ? "" : " files-row-old"}`}>{body}</div>
                            )}
                          </li>
                        );
                      })}
                    </ul>
                  </li>
                ))}
              </ul>
            )}
            {value.more && <p className="thread-record-note">{t("workbench.files.more")}</p>}
            <p className="thread-record-note">{t("workbench.files.footnote")}</p>
          </>
        )}
      </div>
    </div>
  );
}
