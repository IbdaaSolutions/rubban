import { useTranslation } from "react-i18next";

import type { TicketItem } from "../api";
import { Ltr } from "../components/Ltr";
import { titleSourceKey } from "./tickets";

// 011: which conversation this is, above a thread's name: its reference (an LTR island, never
// translated), its title exactly as written (FR-034: any language, never markup) and where the
// title came from (FR-035).
export function TicketLine({ ticket }: { ticket: Pick<TicketItem, "ref" | "title" | "title_source"> & Partial<Pick<TicketItem, "state">> }) {
  const { t } = useTranslation();
  const title = ticket.title || t("history.untitled");
  const source = t(titleSourceKey(ticket.title_source));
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
      {ticket.state && ticket.state !== "open" && <span className="ticket-state">{t(`roster.ticket_state.${ticket.state}`)}</span>}
    </p>
  );
}
