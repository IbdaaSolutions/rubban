import { useTranslation } from "react-i18next";

import type { CardData } from "../api";
import { FailedIcon, LaneIcon } from "./LaneIcon";

// A session's state as shape + word (never colour alone). A failed turn reads as a failure
// (FR-096); a session Rubban is not running reads as "Not running".
export function StatusBadge({ card, compact = false }: { card: CardData | null; compact?: boolean }) {
  const { t } = useTranslation();
  if (!card) {
    return (
      <span className="status status-offline">
        <LaneIcon lane="offline" />
        {!compact && <span>{t("nav.not_running")}</span>}
      </span>
    );
  }
  const failed = card.error;
  return (
    <span className={`status status-${failed ? "failed" : card.lane}`}>
      {failed ? <FailedIcon /> : <LaneIcon lane={card.lane} />}
      <span className={compact ? "visually-hidden" : undefined}>{failed ? t("status.failed") : t(`lanes.${card.lane}`)}</span>
    </span>
  );
}
