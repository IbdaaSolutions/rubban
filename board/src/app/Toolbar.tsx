import { useTranslation } from "react-i18next";

import type { CardData } from "../api";
import { Icon } from "../components/Icon";
import { historyHref, openTerminal } from "./router";

// A session's tools (005 FR-018), in a fixed order: Attach, Terminal, Record, Files, PRs & CI,
// Memory, Partner, Browser, Lock. Only the tools that are built and turned on appear; in 005 that
// is Terminal (when the web terminal is on) and Record (this thread's conversations). The others
// arrive with 006 and 007 and have no placeholder until then (SC-007).
export function Toolbar({ project, thread, name, card }: { project: string | null; thread: string; name: string; card: CardData | null }) {
  const { t } = useTranslation();
  return (
    <div className="toolbar" role="toolbar" aria-label={t("toolbar.label", { name })}>
      {card?.terminal_available && (
        <button type="button" className="tool" onClick={() => openTerminal(project, thread, card.id)}>
          <Icon name="terminal" size={18} />
          <span className="label">{t("thread.terminal")}</span>
        </button>
      )}
      <a className="tool" href={historyHref(project, thread)}>
        <Icon name="record" size={18} />
        <span className="label">{t("toolbar.record")}</span>
      </a>
    </div>
  );
}
