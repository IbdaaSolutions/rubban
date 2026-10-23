import { useTranslation } from "react-i18next";

import type { ConversationItem } from "../api";
import { LaneIcon } from "./LaneIcon";
import { relativeAge } from "./time";

// A conversation's state as shape + word, never colour alone (Constitution XII). Only what was
// observed (Constitution V): "running" means a live launch is bound to it now. A conversation
// recorded as running with no live launch says "Not running", never "Running"; one launched whose
// session has not been seen yet says "Starting".
export type ShownState = "running" | "starting" | "stopped" | "archived" | "not_live";

export function shownState(c: Pick<ConversationItem, "state" | "running" | "starting">): ShownState {
  if (c.running) return "running";
  if (c.starting) return "starting";
  if (c.state === "archived") return "archived";
  if (c.state === "running") return "not_live";
  return "stopped";
}

const CLASS: Record<ShownState, string> = {
  running: "status-working",
  starting: "status-unknown",
  stopped: "status-idle",
  archived: "status-offline",
  not_live: "status-unknown",
};

function StateIcon({ state }: { state: ShownState }) {
  if (state === "not_live") return <LaneIcon lane="offline" />;
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      {state === "running" && (
        // A lit beacon: a filled light inside its ring.
        <>
          <circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" strokeWidth="2" />
          <circle cx="12" cy="12" r="4.5" fill="currentColor" />
        </>
      )}
      {state === "starting" && (
        // A beacon not yet lit: its ring, dashed, and no light inside.
        <circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" strokeWidth="2" strokeDasharray="4 3" />
      )}
      {state === "stopped" && (
        // A moored square: the stop mark.
        <rect x="6" y="6" width="12" height="12" rx="1.5" fill="none" stroke="currentColor" strokeWidth="2" />
      )}
      {state === "archived" && (
        // A chest with its lid.
        <path
          d="M3 5 H21 V9 H3 Z M5 9 V19 H19 V9 M10 13 H14"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      )}
    </svg>
  );
}

/** The state's word, on its own (for a row's meta line). */
export function stateWord(t: (key: string) => string, state: ShownState): string {
  return state === "not_live" ? t("nav.not_running") : t(`history.state.${state}`);
}

export function ConversationState({
  conversation,
  compact = false,
}: {
  conversation: Pick<ConversationItem, "state" | "running" | "starting">;
  compact?: boolean;
}) {
  const { t } = useTranslation();
  const state = shownState(conversation);
  return (
    <span className={`status status-still ${CLASS[state]}`}>
      <StateIcon state={state} />
      <span className={compact ? "visually-hidden" : undefined}>{stateWord(t, state)}</span>
    </span>
  );
}

/** Where a conversation's state was observed and how long ago (Constitution V, FR-081): "Claude
 * Code (SessionStart), 3 days ago". With nothing observed it says the source is unknown. */
export function stateObserved(
  t: (key: string, options?: Record<string, unknown>) => string,
  c: Pick<ConversationItem, "state_source" | "state_at">,
  locale: string,
  now: Date,
): string {
  const source = sourceText(t, c.state_source);
  const at = c.state_at === null ? NaN : Date.parse(c.state_at);
  // The age is measured on this device's clock; a time slightly ahead of it reads as just now.
  const age = Number.isNaN(at) ? null : relativeAge(Math.max(0, (now.getTime() - at) / 1000), locale);
  return age ? t("card.observed", { source, age }) : source;
}

/** Where an observation came from, in the catalogue's words; an unknown source is not guessed. */
export function sourceText(t: (key: string, options?: Record<string, unknown>) => string, src: string | null): string {
  if (src === null) return t("source.unknown");
  if (src.startsWith("hook:")) return t("source.hook", { event: src.slice(5) });
  if (src === "hook") return t("source.hook_unnamed"); // a hook whose event was not kept
  if (src === "board") return t("source.board_action");
  if (src === "board:answer") return t("source.board"); // the board's own answer to a request
  if (src.startsWith("board:")) return t("source.board_action"); // e.g. its Interrupt
  if (src === "rubban" || src === "launch") return t(`source.${src}`);
  if (src === "cli" || src === "tmux" || src === "pane_text") return t(`source.${src}`);
  if (src === "roster") return t("source.roster"); // 011: when it joined or left a conversation
  return t("source.unknown");
}

/** A conversation that runs in its own copy (US8): said with its slug, on rows and headers. */
export function CopyTag({ worktree }: { worktree: string | null }) {
  const { t } = useTranslation();
  if (!worktree) return null;
  return <span className="conv-tag copy-tag">{t("copy.tag", { slug: worktree })}</span>;
}

/** Stopping or archiving a copy conversation leaves its copy in place: Rubban never deletes,
 * merges or cleans it (FR-072). Said wherever that happens, with where the copy is. */
export function CopyIsYours({ conversation }: { conversation: Pick<ConversationItem, "worktree" | "copy_path"> }) {
  const { t } = useTranslation();
  if (!conversation.copy_path) return null;
  return (
    <div className="thread-notice copy-yours">
      <p>{t("copy.yours", { slug: conversation.worktree ?? "" })}</p>
      <code className="copy-path">
        <bdi dir="ltr">{conversation.copy_path}</bdi>
      </code>
    </div>
  );
}
