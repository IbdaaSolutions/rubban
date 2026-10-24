import { useTranslation } from "react-i18next";

import { Ltr } from "../components/Ltr";
import type { OverlapKind } from "./wizardRules";

// A chosen lead folder (or an agent's new place) that meets another participant's folder (012
// FR-018a, FR-037, FR-038): which agent, where, and what sharing means. Same folder: both load the
// same instructions and share the folder's thread limit. One inside the other: the lead may load
// the agent's instruction files when it reads its files. Nothing is saved until the owner answers:
// keep both, drop the agent (where that is the owner's to do here) or pick another folder.

export interface OverlapView {
  key: string;
  /** The agent met; "lead" for a project's lead. */
  agent: string;
  /** Its project, when it is another project's (else null: this one). */
  project: string | null;
  path: string;
  kind: OverlapKind | null;
}

export function OverlapNote({
  items,
  onKeep,
  onDrop,
  onPickAnother,
  busy = false,
}: {
  items: readonly OverlapView[];
  onKeep: () => void;
  /** Offered for an agent of this project or draft only; never for another project's. */
  onDrop?: (item: OverlapView) => void;
  onPickAnother: () => void;
  busy?: boolean;
}) {
  const { t } = useTranslation();
  if (items.length === 0) return null;
  const who = (o: OverlapView) => (o.agent === "lead" ? t("room.lead") : o.agent);
  return (
    <div className="thread-notice notice-block overlap-note" role="alert">
      <p>
        <strong>{t("overlap.title")}</strong>
      </p>
      <ul className="overlap-list">
        {items.map((o) => (
          <li key={o.key} className="overlap-item">
            <span>
              {o.project === null
                ? t(`overlap.kind.${o.kind ?? "same"}`, { agent: who(o) })
                : t("overlap.other_project", { agent: who(o), project: o.project })}
            </span>
            <code className="path">
              <Ltr value={o.path} />
            </code>
            <span className="thread-record-note">{t(o.kind === null || o.kind === "same" ? "overlap.same_means" : "overlap.nested_means")}</span>
            {onDrop && o.project === null && o.agent !== "lead" && (
              <div className="action-buttons">
                <button type="button" className="button" disabled={busy} onClick={() => onDrop(o)}>
                  {t("overlap.drop", { agent: o.agent })}
                </button>
              </div>
            )}
          </li>
        ))}
      </ul>
      <div className="action-buttons">
        <button type="button" className="button button-primary" disabled={busy} onClick={onKeep}>
          {t("overlap.keep_both")}
        </button>
        <button type="button" className="button" disabled={busy} onClick={onPickAnother}>
          {t("overlap.pick_another")}
        </button>
      </div>
    </div>
  );
}
