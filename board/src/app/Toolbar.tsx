import { useTranslation } from "react-i18next";

import type { CardData } from "../api";
import { Icon, type IconName } from "../components/Icon";
import { LockToggle } from "./LockToggle";
import { historyHref, openTerminal } from "./router";
import { closeTool, openTool, toolsFor, useOpenTool, useProjectTools, type ToolMode } from "./workbench";

/** Each workbench tool's icon and name, as the toolbar and a phone's ⋯ menu show it. */
export const TOOL_ICONS: Record<ToolMode, { icon: IconName; label: string }> = {
  files: { icon: "file", label: "toolbar.files" },
  prs: { icon: "pull_request", label: "toolbar.prs" },
  memory: { icon: "memory", label: "toolbar.memory" },
  partner: { icon: "shell", label: "toolbar.partner" },
};

// A session's tools (005 FR-018), in a fixed order: Attach, Terminal, Record, Files, PRs & CI,
// Memory, Partner, Browser, Lock. Only the tools that are built and turned on appear; in 005 that
// is Terminal (when the web terminal is on) and Record (this thread's conversations). The others
// arrive with 006 and 007 and have no placeholder until then (SC-007). 006: Lock, last, while a
// session runs (the lock is its conversation's); ``onNotice`` says what a press did. 007: Files,
// only while that tool is on for the project (its settings, whether or not the session runs); then PRs & CI,
// Memory and Partner (a member's; Partner the owner's alone, with the web terminal on).
export function Toolbar({
  project,
  thread,
  name,
  card,
  owner = false,
  onNotice,
}: {
  project: string | null;
  thread: string;
  name: string;
  card: CardData | null;
  owner?: boolean;
  onNotice: (text: string) => void;
}) {
  const { t } = useTranslation();
  const tool = useOpenTool();
  const tools = useProjectTools(project);
  return (
    <div className="toolbar" role="toolbar" aria-label={t("toolbar.label", { name })}>
      {card?.terminal_available && (
        <button type="button" className="tool touch-target" onClick={() => openTerminal(project, thread, card.id)}>
          <Icon name="terminal" size={18} />
          <span className="label">{t("thread.terminal")}</span>
        </button>
      )}
      <a className="tool touch-target" href={historyHref(project, thread)}>
        <Icon name="record" size={18} />
        <span className="label">{t("toolbar.record")}</span>
      </a>
      {toolsFor(tools, card, thread, owner).map((name) => {
        const open = tool?.tool === name && tool.thread === thread;
        return (
          <button
            key={name}
            type="button"
            className="tool touch-target"
            aria-pressed={open}
            onClick={() => (open ? closeTool() : openTool({ tool: name, project, thread }))}
          >
            <Icon name={TOOL_ICONS[name].icon} size={18} />
            <span className="label">{t(TOOL_ICONS[name].label)}</span>
          </button>
        );
      })}
      {card && <LockToggle card={card} name={name} onNotice={onNotice} />}
    </div>
  );
}
