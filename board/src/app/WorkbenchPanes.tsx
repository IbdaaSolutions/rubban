import { useEffect, useId, useRef, useState, type ReactNode, type RefObject } from "react";
import { useTranslation } from "react-i18next";

import { api, type MemoryFile, type PrChecks, type PrsResult, type PullRequest } from "../api";
import { Icon, type IconName } from "../components/Icon";
import { Ltr, slot, withIslands } from "../components/Ltr";
import { Modal } from "../components/Modal";
import { sizeText } from "../components/numbers";
import { messageTime, relativeAge } from "../components/time";
import { errorText } from "./ConversationList";
import { FilesPane } from "./FilesPane";
import { ROOM, useLive } from "./live";
import { cardTerminal } from "./terminal/terminalRoutes";
import { TerminalSurface } from "./terminal/TerminalSurface";
import { ageSeconds, closeTool, PRS_POLL_MS, safeLink, type OpenTool } from "./workbench";

// 007 US2 to US4 (contracts/board-ui.md, research W4 to W6, W9): a member's PRs & CI, its Memory
// files and the owner's partner shell, each over the board (016: a drawer from 768px, a full-screen
// sheet on a phone), as Files is. Each says
// where what it shows came from and when it was read (Constitution V); nothing is kept from
// before, and nothing is written anywhere.

type Variant = "pane" | "sheet";

/** The pane of the tool open now. */
export function ToolPane({ tool, variant }: { tool: OpenTool; variant: Variant }) {
  if (tool.tool === "prs") return <PrsPane tool={tool} variant={variant} />;
  if (tool.tool === "memory") return <MemoryPane tool={tool} variant={variant} />;
  if (tool.tool === "partner") return <PartnerPane tool={tool} variant={variant} />;
  return <FilesPane tool={tool} variant={variant} />;
}

/** A tool's title, as its heading and its dialog's name. */
function useToolTitle(tool: OpenTool): string {
  const { t } = useTranslation();
  const name = tool.thread === ROOM ? t("room.lead") : tool.thread;
  if (tool.tool === "partner") return t("workbench.partner.title");
  return t(`workbench.${tool.tool}.title`, { name });
}

function ToolFrame({
  tool,
  variant,
  title,
  closeRef,
  children,
}: {
  tool: OpenTool;
  variant: Variant;
  title: string;
  closeRef?: RefObject<HTMLButtonElement | null>;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const titleId = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (variant === "pane") heading.current?.focus();
  }, [variant]);
  return (
    <div className={`files-pane files-pane-${variant} tool-pane tool-pane-${tool.tool}`} role="region" aria-labelledby={titleId}>
      <header className="context-head">
        <h2 id={titleId} ref={heading} tabIndex={-1} className="context-title">
          {title}
        </h2>
        <button ref={closeRef} type="button" className="button button-quiet" onClick={() => closeTool()}>
          <Icon name="close" size={18} />
          <span>{t("context.close")}</span>
        </button>
      </header>
      <div className="files-body">{children}</div>
    </div>
  );
}

/** The project the tool's routes name: its own, or the one the board shows. */
function useToolProject(tool: OpenTool): string | null {
  const { project } = useLive();
  return tool.project ?? project;
}

// --- PRs & CI ------------------------------------------------------------------------------------

const CHECK_ICONS: Record<PrChecks, IconName> = {
  passing: "check_passing",
  failing: "check_failing",
  pending: "check_pending",
  none: "check_none",
  unknown: "check_unknown",
};

type PrsLoaded = { state: "loading" } | { state: "failed"; message: string } | { state: "ready"; value: PrsResult };

export function PrsPane({ tool, variant }: { tool: OpenTool; variant: Variant }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language;
  const { serviceNow } = useLive();
  const project = useToolProject(tool);
  const member = tool.thread;
  const name = member;
  const [loaded, setLoaded] = useState<PrsLoaded>({ state: "loading" });
  const [asked, setAsked] = useState(0); // Refresh
  const [busy, setBusy] = useState(false);

  // Read on open, on Refresh and then once a minute while the pane is open; never after.
  useEffect(() => {
    if (!project) return;
    let live = true;
    const read = () => {
      setBusy(true);
      api.memberPrs(project, member).then(
        (value) => {
          if (!live) return;
          setLoaded({ state: "ready", value });
          setBusy(false);
        },
        (err: unknown) => {
          if (!live) return;
          setLoaded({ state: "failed", message: errorText(t, err, ["workbench.prs.errors", "workbench.errors", "errors"]) });
          setBusy(false);
        },
      );
    };
    read();
    const timer = window.setInterval(read, PRS_POLL_MS);
    return () => {
      live = false;
      window.clearInterval(timer);
    };
  }, [project, member, asked, t]);

  const value = loaded.state === "ready" ? loaded.value : null;
  const now = serviceNow();

  return (
    <ToolFrame tool={tool} variant={variant} title={t("workbench.prs.title", { name })}>
      {loaded.state === "loading" ? (
        <p className="context-note">{t("board.loading")}</p>
      ) : loaded.state === "failed" ? (
        <p className="thread-result" role="alert">
          {loaded.message}
        </p>
      ) : null}
      {value && (
        <>
          <p className="files-checked">
            <span>{t("workbench.prs.checked", { time: messageTime(value.at, lang) })}</span>
            <button type="button" className="button button-quiet" disabled={busy} aria-busy={busy} onClick={() => setAsked((n) => n + 1)}>
              <Icon name="retry" size={18} />
              <span>{t("workbench.files.refresh")}</span>
            </button>
          </p>
          {"error" in value ? (
            <p className="thread-result tool-error" role="alert">
              {value.error === "gh_signed_out"
                ? withIslands(t("workbench.prs.errors.gh_signed_out", { command: slot("command") }), {
                    command: (
                      <code>
                        <Ltr value="gh auth login" />
                      </code>
                    ),
                  })
                : t(`workbench.prs.errors.${value.error}`, {
                    name,
                    defaultValue: t(`workbench.errors.${value.error}`, { name, defaultValue: t("workbench.prs.errors.gh_failed") }),
                  })}
            </p>
          ) : value.prs.length === 0 ? (
            <p className="empty">{t("workbench.prs.empty", { name })}</p>
          ) : (
            <ul className="files-list">
              {value.prs.map((pr) => (
                <li key={pr.number} className="files-item">
                  <PrRow pr={pr} now={now} />
                </li>
              ))}
            </ul>
          )}
          {!("error" in value) && safeLink(value.repo) && (
            <a className="button button-quiet tool-link" href={safeLink(value.repo) ?? undefined} target="_blank" rel="noopener noreferrer">
              <Icon name="open_app" size={18} />
              <span>{t("workbench.prs.repo")}</span>
            </a>
          )}
        </>
      )}
      <p className="thread-record-note">{t("workbench.prs.footnote")}</p>
    </ToolFrame>
  );
}

function PrRow({ pr, now }: { pr: PullRequest; now: Date }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language;
  const href = safeLink(pr.url);
  const age = relativeAge(ageSeconds(pr.updated_at, now), lang);
  const body = (
    <>
      <span className="files-text">
        <span className="files-name" title={pr.title}>
          {/* The catalogue's own "#{{number}}" in the reader's direction; only the number is data. */}
          <span className="pr-number">
            {withIslands(t("workbench.prs.number", { number: slot("number") }), { number: <Ltr value={String(pr.number)} /> })}
          </span>
          <Ltr value={pr.title} />
        </span>
        <span className="files-facts">
          <span className={`pr-checks pr-checks-${pr.checks.state}`}>
            <Icon name={CHECK_ICONS[pr.checks.state]} size={16} />
            <span>{t(`workbench.prs.checks.${pr.checks.state}`)}</span>
          </span>
          <span className={`pr-review pr-review-${pr.review ?? "none"}`}>{t(`workbench.prs.review.${pr.review ?? "none"}`)}</span>
          {pr.branch && (
            <span className="mono">
              <Ltr value={pr.branch} />
            </span>
          )}
          {age && <span>{t("workbench.prs.updated", { age })}</span>}
        </span>
        {pr.checks.failing.length > 0 && (
          <span className="pr-failing">
            <span>{t("workbench.prs.failing")}</span>
            <span className="pr-failing-list" role="list">
              {pr.checks.failing.map((n) => (
                <span key={n} className="mono" role="listitem">
                  <Ltr value={n} />
                </span>
              ))}
            </span>
          </span>
        )}
      </span>
      {href && (
        <span className="files-icon pr-open">
          <Icon name="open_app" size={18} />
        </span>
      )}
    </>
  );
  return href ? (
    <a className="files-row pr-row" href={href} target="_blank" rel="noopener noreferrer">
      {body}
      <span className="visually-hidden">{t("workbench.prs.new_tab")}</span>
    </a>
  ) : (
    <div className="files-row pr-row">{body}</div>
  );
}

// --- Memory --------------------------------------------------------------------------------------

/** As the service reads it (research W5): the first 256 KB of a file. */
const MEMORY_SHOWN_MAX = 256 * 1024;

type MemoryLoaded =
  | { state: "loading" }
  | { state: "failed"; message: string }
  | { state: "ready"; files: MemoryFile[]; ambiguous: boolean; at: string | null }; // at: the service's read time, or none

type MemoryText = { state: "loading" } | { state: "failed"; message: string } | { state: "ready"; text: string; truncated: boolean; size: number };

export function MemoryPane({ tool, variant }: { tool: OpenTool; variant: Variant }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language;
  const { serviceNow } = useLive();
  const project = useToolProject(tool);
  const member = tool.thread;
  const name = member;
  const [loaded, setLoaded] = useState<MemoryLoaded>({ state: "loading" });
  const [asked, setAsked] = useState(0);
  const [shown, setShown] = useState<MemoryFile | null>(null);
  const [text, setText] = useState<MemoryText>({ state: "loading" });
  const back = useRef<HTMLButtonElement>(null);
  const opener = useRef<string | null>(null);

  useEffect(() => {
    if (!project) return;
    let live = true;
    api.memberMemory(project, member).then(
      (r) => live && setLoaded({ state: "ready", files: r.files, ambiguous: r.memory_ambiguous, at: typeof r.at === "string" ? r.at : null }),
      (err: unknown) => live && setLoaded({ state: "failed", message: errorText(t, err, ["workbench.memory.errors", "workbench.errors", "errors"]) }),
    );
    return () => {
      live = false;
    };
  }, [project, member, asked, t]);

  useEffect(() => {
    if (!project || !shown) return;
    let live = true;
    api.memberMemoryFile(project, member, shown.id).then(
      (r) => live && setText({ state: "ready", ...r }),
      (err: unknown) => live && setText({ state: "failed", message: errorText(t, err, ["workbench.memory.errors", "workbench.errors", "errors"]) }),
    );
    back.current?.focus();
    return () => {
      live = false;
    };
  }, [project, member, shown, t]);

  // Back to the list: focus returns to the row that opened the file.
  useEffect(() => {
    if (shown || !opener.current) return;
    const id = opener.current;
    opener.current = null;
    document.querySelector<HTMLElement>(`[data-memory-id="${CSS.escape(id)}"]`)?.focus();
  }, [shown]);

  const now = serviceNow();
  const shared = <p className="thread-record-note">{t("workbench.memory.shared")}</p>;

  if (shown)
    return (
      <ToolFrame tool={tool} variant={variant} title={t("workbench.memory.title", { name })}>
        <p className="files-checked">
          <button ref={back} type="button" className="button button-quiet" onClick={() => setShown(null)}>
            <Icon name="back" size={18} />
            <span>{t("workbench.memory.back")}</span>
          </button>
        </p>
        <h3 className="memory-label">
          <Ltr value={shown.label} />
        </h3>
        {text.state === "loading" ? (
          <p className="context-note">{t("board.loading")}</p>
        ) : text.state === "failed" ? (
          <p className="thread-result" role="alert">
            {text.message}
          </p>
        ) : (
          <>
            {text.truncated && (
              <p className="thread-record-note">
                {t("workbench.memory.truncated", { shown: sizeText(MEMORY_SHOWN_MAX, lang), size: sizeText(text.size, lang) })}
              </p>
            )}
            <pre className="memory-text" dir="auto" tabIndex={0} aria-label={shown.label}>
              {text.text}
            </pre>
          </>
        )}
        {shared}
      </ToolFrame>
    );

  return (
    <ToolFrame tool={tool} variant={variant} title={t("workbench.memory.title", { name })}>
      {loaded.state === "loading" ? (
        <p className="context-note">{t("board.loading")}</p>
      ) : loaded.state === "failed" ? (
        <p className="thread-result" role="alert">
          {loaded.message}
        </p>
      ) : (
        <>
          <p className="files-checked">
            {loaded.at !== null && <span>{t("workbench.memory.checked", { time: messageTime(loaded.at, lang) })}</span>}
            <button type="button" className="button button-quiet" onClick={() => setAsked((n) => n + 1)}>
              <Icon name="retry" size={18} />
              <span>{t("workbench.files.refresh")}</span>
            </button>
          </p>
          {loaded.ambiguous && (
            <p className="thread-notice" role="note">
              {t("workbench.memory.ambiguous")}
            </p>
          )}
          {loaded.files.length === 0 ? (
            <p className="empty">{t("workbench.memory.empty", { name })}</p>
          ) : (
            <ul className="files-list">
              {loaded.files.map((f) => (
                <li key={f.id} className="files-item">
                  <MemoryRow
                    file={f}
                    now={now}
                    onOpen={() => {
                      opener.current = f.id;
                      setText({ state: "loading" });
                      setShown(f);
                    }}
                  />
                </li>
              ))}
            </ul>
          )}
        </>
      )}
      {shared}
    </ToolFrame>
  );
}

/** One memory file in the list: its label, kind, size and age, and "Not changed in 30 days"
 *  as a word as well as an icon (Constitution XII). A file the service will not open (a link
 *  from elsewhere, or what looks like sign-in credentials) is listed with why, and no open
 *  action. */
function MemoryRow({ file: f, now, onOpen }: { file: MemoryFile; now: Date; onOpen: () => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language;
  const age = relativeAge(ageSeconds(f.mtime, now), lang);
  const refused = f.refused ?? null;
  const body = (
    <>
      <span className="files-icon">
        <Icon name={refused ? "lock" : f.kind === "memory" ? "memory" : "file"} size={18} />
      </span>
      <span className="files-text">
        <span className="files-name" title={f.label}>
          <Ltr value={f.label} />
        </span>
        <span className="files-facts">
          <span>{t(`workbench.memory.kind.${f.kind}`)}</span>
          {typeof f.size === "number" && <bdi>{sizeText(f.size, lang)}</bdi>}
          {age && <span>{t("workbench.memory.changed", { age })}</span>}
        </span>
        {refused && <span className="memory-refused">{t(`workbench.memory.refused.${refused}`)}</span>}
      </span>
      {f.stale && (
        <span className="files-mark memory-stale">
          <Icon name="check_pending" size={16} />
          <span>{t("workbench.memory.stale")}</span>
        </span>
      )}
    </>
  );
  if (refused)
    return (
      <div className="files-row memory-row-refused" data-memory-id={f.id}>
        {body}
      </div>
    );
  return (
    <button type="button" className="files-row" data-memory-id={f.id} onClick={onOpen}>
      {body}
    </button>
  );
}

// --- Partner -------------------------------------------------------------------------------------

type PartnerState = { state: "idle" } | { state: "opening" } | { state: "failed"; message: string } | { state: "open"; card: string };

/** The owner's own shell in the member's folder (research W6, W9.4): never the agent's session,
 *  and Rubban never types into it. Opened only when asked; the terminal is the one every session
 *  uses, by the card the service returns. */
export function PartnerPane({ tool, variant }: { tool: OpenTool; variant: Variant }) {
  const { t } = useTranslation();
  const project = useToolProject(tool);
  const member = tool.thread;
  const name = member;
  const [state, setState] = useState<PartnerState>({ state: "idle" });
  const close = useRef<HTMLButtonElement>(null);
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);

  const open = () => {
    if (!project) return;
    setState({ state: "opening" });
    api.openPartner(project, member).then(
      (r) => live.current && setState({ state: "open", card: r.card }),
      (err: unknown) => live.current && setState({ state: "failed", message: errorText(t, err, ["workbench.partner.errors", "workbench.errors", "errors"], { name }) }),
    );
  };

  return (
    <ToolFrame tool={tool} variant={variant} title={t("workbench.partner.title")} closeRef={close}>
      <p className="context-note tool-intro">
        {withIslands(t("workbench.partner.intro", { name: slot("name") }), { name: <Ltr value={name} /> })}
      </p>
      {state.state === "open" ? (
        <PaneTerminal cardId={state.card} title={t("workbench.partner.frame_title", { name })} leaveTo={() => close.current} />
      ) : (
        <>
          <button type="button" className="button" disabled={state.state === "opening" || !project} aria-busy={state.state === "opening"} onClick={open}>
            <Icon name="shell" size={18} />
            <span>{t("workbench.partner.open")}</span>
          </button>
          {state.state === "failed" && (
            <p className="thread-result" role="alert">
              {state.message}
            </p>
          )}
        </>
      )}
    </ToolFrame>
  );
}

/** The partner shell's terminal, by its card. Always left to right and never translated
 *  (Constitution XI). ``leaveTo``: where Ctrl+] takes focus. */
function PaneTerminal({ cardId, title, leaveTo }: { cardId: string; title: string; leaveTo: () => HTMLElement | null }) {
  const { t } = useTranslation();
  const terminal = cardTerminal(cardId);
  return (
    <>
      <p className="context-note terminal-hint">{t("terminal.leave_hint")}</p>
      <TerminalSurface termKey={terminal.key} path={terminal.path} title={title} leaveTo={leaveTo} className="context-terminal" />
    </>
  );
}

// --- over the board ------------------------------------------------------------------------------

/** The tool over the board: a drawer from the end side from
 *  768px, a full-screen sheet on a phone. Modal: focus stays inside, Escape closes it, and focus
 *  goes back to what opened it. */
export function ToolDialog({ tool, phone }: { tool: OpenTool; phone: boolean }) {
  const title = useToolTitle(tool);
  // closeTool returns focus to what opened the tool itself, once the dialog has gone.
  return (
    <Modal
      className={phone ? "file-sheet" : "drawer file-drawer"}
      label={title}
      onClose={() => closeTool()}
      initialFocus=".context-title"
      returnFocus={false}
      backdropClose
    >
      <ToolPane tool={tool} variant="sheet" />
    </Modal>
  );
}
