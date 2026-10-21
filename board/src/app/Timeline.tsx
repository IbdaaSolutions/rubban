import { useId, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { api, type TimelineEvent } from "../api";
import { sourceText } from "../components/ConversationState";
import { UserName } from "../components/LockMark";
import { slot, withIslands } from "../components/Ltr";
import { errorText } from "./ConversationList";
import { fullTime } from "./DateGroups";

// A conversation's activity timeline (002 US4, FR-036): what Rubban observed happen to it
// (started, turns, waits, resumed, branched, stopped…), each with its source and time. Never
// content: the service sends kinds, sources and times only, and nothing else is shown.
// Loaded when opened, read again each time it is opened. 006: a lock and an unlock say who.
export function Timeline({ id }: { id: string }) {
  const titleId = useId();
  const { t, i18n } = useTranslation();
  const [events, setEvents] = useState<TimelineEvent[] | null>(null);
  const [failed, setFailed] = useState<string | null>(null);

  const load = () => {
    setFailed(null);
    api.timeline(id).then(
      (r) => setEvents(r.events),
      (err: unknown) => setFailed(errorText(t, err)),
    );
  };

  const what = (e: TimelineEvent): ReactNode => {
    const user = e.user ?? null;
    if ((e.kind === "locked" || e.kind === "unlocked") && user)
      return withIslands(t(`timeline.${e.kind}_by`, { user: slot("user") }), {
        user: <UserName name={user} removed={e.user_removed ?? false} />,
      });
    return kindText(e.kind);
  };
  const kindText = (kind: string): string =>
    kind.startsWith("notified:")
      ? t("timeline.notified", { type: kind.slice(9) })
      : t(`timeline.kind.${kind}`, { defaultValue: t("timeline.other", { kind }) });

  return (
    <details
      className="timeline"
      onToggle={(e) => {
        if ((e.target as HTMLDetailsElement).open) load();
      }}
    >
      <summary className="timeline-summary" id={titleId}>
        {t("timeline.title")}
      </summary>
      <p className="thread-record-note">{t("timeline.scope")}</p>
      {failed && (
        <p className="thread-result" role="alert">
          {failed}
        </p>
      )}
      {events === null ? (
        !failed && <p className="empty">{t("board.loading")}</p>
      ) : events.length === 0 ? (
        <p className="empty">{t("timeline.empty")}</p>
      ) : (
        // It scrolls when long: focusable, so the keyboard can scroll it too (axe).
        <ol className="timeline-list" tabIndex={0} aria-labelledby={titleId}>
          {events.map((e, i) => (
            <li key={`${e.at}-${e.kind}-${i}`} className="timeline-event">
              <span className="timeline-kind">{what(e)}</span>
              <span className="timeline-meta">
                <span>{sourceText(t, e.source)}</span>
                <time dateTime={e.at}>{fullTime(e.at, i18n.language)}</time>
              </span>
            </li>
          ))}
        </ol>
      )}
    </details>
  );
}
