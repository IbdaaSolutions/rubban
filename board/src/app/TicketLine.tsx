import { useTranslation } from "react-i18next";

import type { TicketItem, TicketLink } from "../api";
import { Ltr, slot, withIslands } from "../components/Ltr";
import { ticketHref } from "./router";
import { outcomeKey, titleSourceKey } from "./tickets";

// 011: which conversation this is, above a thread's name: its reference (an LTR island, never
// translated), its title exactly as written (FR-034: any language, never markup) and where the
// title came from (FR-035).
export function TicketLine({
  ticket,
}: {
  ticket: Pick<TicketItem, "ref" | "title" | "title_source"> & Partial<Pick<TicketItem, "state" | "project" | "outcome" | "replaces">>;
}) {
  const { t } = useTranslation();
  const title = ticket.title || t("history.untitled");
  const source = t(titleSourceKey(ticket.title_source));
  const closed = ticket.state !== undefined && ticket.state !== "open";
  // 013 FR-030: a closed conversation says how it ended with its state ("Closed · Done").
  const outcome = closed && ticket.outcome ? t(...outcomeKey(ticket.outcome)) : null;
  const project = ticket.project;
  return (
    <p className="ticket-line">
      <span className="ticket-ref">
        <Ltr value={ticket.ref} />
      </span>
      {/* A narrow head shows the title on one line: the whole of it, and its source, on hover. */}
      <span className="ticket-title" dir="auto" title={`${title}\n${source}`}>
        {title}
      </span>
      <span className="ticket-title-source">{source}</span>
      {/* 011 FR-040: a closed (or archived) conversation says so; reopening is in ⋯. */}
      {closed && ticket.state && (
        <span className="ticket-state">
          {outcome === null
            ? t(`roster.ticket_state.${ticket.state}`)
            : t("outcome.state_line", { state: t(`roster.ticket_state.${ticket.state}`), outcome })}
        </span>
      )}
      {/* 013 FR-003: the conversation that replaced this one, and those this one replaced. */}
      {closed && ticket.outcome?.value === "replaced" && (
        <TicketRefLink project={project} link={ticket.outcome.replaced_by} keyName="outcome.replaced_by" />
      )}
      {(ticket.replaces ?? []).map((r) => (
        <TicketRefLink key={r.id} project={project} link={r} keyName="outcome.replaces" />
      ))}
    </p>
  );
}

/** "Replaced by TA-9" / "Replaces TA-7": a link to that conversation, its reference an LTR
 *  island in the catalogue's sentence; a replacing conversation since removed says so. */
export function TicketRefLink({ project, link, keyName }: { project: string | undefined; link: TicketLink | null; keyName: string }) {
  const { t } = useTranslation();
  if (link === null) return <span className="ticket-link">{t("outcome.replaced_by_removed")}</span>;
  const text = withIslands(t(keyName, { ref: slot("ref") }), { ref: <Ltr value={link.ref} /> });
  if (project === undefined) return <span className="ticket-link">{text}</span>;
  return (
    <a className="ticket-link" href={ticketHref(project, link.ref)} title={link.title || undefined}>
      {text}
    </a>
  );
}
