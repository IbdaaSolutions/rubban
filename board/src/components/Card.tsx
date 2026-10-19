import { useTranslation } from "react-i18next";

import type { CardData } from "../api";
import { Composer } from "./Composer";
import { LaneIcon } from "./LaneIcon";
import { Ltr } from "./Ltr";

function relativeAge(ageSeconds: number | null, elapsed: number, locale: string): string | null {
  if (ageSeconds === null) return null;
  const seconds = Math.round(ageSeconds + elapsed);
  const rtf = new Intl.RelativeTimeFormat(locale, { numeric: "auto" });
  if (seconds < 60) return rtf.format(-seconds, "second");
  if (seconds < 3600) return rtf.format(-Math.round(seconds / 60), "minute");
  if (seconds < 86400) return rtf.format(-Math.round(seconds / 3600), "hour");
  return rtf.format(-Math.round(seconds / 86400), "day");
}

function sourceKey(source: string): { key: string; event?: string } {
  if (source.startsWith("hook:")) return { key: "source.hook", event: source.slice(5) };
  return { key: `source.${source}` };
}

export function Card({
  card,
  elapsed,
  onOpen,
  onTerminal,
}: {
  card: CardData;
  elapsed: number;
  onOpen: (card: CardData) => void;
  onTerminal: (card: CardData) => void;
}) {
  const { t, i18n } = useTranslation();
  const age = relativeAge(card.age_seconds, elapsed, i18n.language);
  const src = card.source ? sourceKey(card.source) : null;
  // A failed turn reads as one sentence; its error class (e.g. a rate limit) is Claude Code's own
  // code, shown as data, never dressed up as a translation.
  const reason = card.error
    ? t("card.turn_failed", { code: card.reason ?? "" })
    : card.reason
      ? t(`reasons.${card.reason}`, { defaultValue: card.reason })
      : null;
  const unread = card.lane === "ready_to_review";

  return (
    <li className={`card lane-${card.lane}`} data-lane={card.lane}>
      <div className="card-head">
        <h3 className="card-name">
          <Ltr value={card.name} />
        </h3>
        {card.kind === "member_session" && <span className="card-kind">{t("card.kind_member")}</span>}
      </div>
      <p className="badge">
        <LaneIcon lane={card.lane} />
        <span>{t(`lanes.${card.lane}`)}</span>
      </p>
      {reason && <p className="card-reason">{reason}</p>}
      {card.origin?.startsWith("message:") && <p className="card-reason">{t("card.origin_message")}</p>}
      <p className="card-meta card-observed">
        {src && age
          ? t("card.observed", { source: t(src.key, { event: src.event ?? "" }), age })
          : t("card.not_observed")}
      </p>
      {/* Whether this session accepts messages from other sessions; "unknown" unless observed (FR-031). */}
      <p className="card-meta">
        {t("card.message_policy", { policy: t(`message_policy.${card.message_policy}`, { defaultValue: t("message_policy.unknown") }) })}
      </p>
      {card.composer_block_reason !== "composer_disabled" && <Composer card={card} />}
      <div className="card-actions">
        {card.terminal_available && (
          <button type="button" className="button button-primary" onClick={() => onTerminal(card)}>
            {t("card.open_terminal")}
          </button>
        )}
        <a
          className="button"
          href={card.remote_control.url}
          target="_blank"
          rel="noreferrer noopener"
          onClick={() => onOpen(card)}
        >
          {t(card.remote_control.kind === "session" ? "card.open_remote" : "card.open_remote_generic")}
        </a>
        {unread && (
          <button type="button" className="button" onClick={() => onOpen(card)}>
            {t("card.mark_seen")}
          </button>
        )}
      </div>
    </li>
  );
}
