import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, connectLive, LANES, type CardData, type Me, type RoomMessage, type WorkspaceInfo } from "../api";
import { Card } from "../components/Card";
import { LaneIcon } from "../components/LaneIcon";
import { Ltr } from "../components/Ltr";
import { Room } from "../components/Room";
import { Masthead } from "./Masthead";

export function Board({ me, onTerminal, onUsers }: { me: Me; onTerminal: (c: CardData) => void; onUsers: () => void }) {
  const { t } = useTranslation();
  const [cards, setCards] = useState<CardData[] | null>(null);
  const [online, setOnline] = useState(true);
  const [workspace, setWorkspace] = useState<WorkspaceInfo | null>(null);
  const [room, setRoom] = useState<RoomMessage[]>([]);
  const [now, setNow] = useState(() => Date.now());
  // Ages come from the service's clock (age_seconds); the browser only adds time since receipt.
  const [receivedAt, setReceivedAt] = useState(() => Date.now());

  useEffect(() => {
    const stop = connectLive(
      (m) => {
        if (m.type === "workspace") setWorkspace(m);
        if (m.type === "room") setRoom(m.messages);
        if (m.type === "cards") {
          setCards(m.cards);
          setReceivedAt(Date.now());
        }
      },
      setOnline,
    );
    const tick = window.setInterval(() => setNow(Date.now()), 15000);
    return () => {
      stop();
      window.clearInterval(tick);
    };
  }, []);

  // The lead is the room, shown above the lanes; the lanes hold the members (FR-083).
  const lead = (cards ?? []).find((c) => c.kind === "lead_session") ?? null;
  const memberCards = useMemo(() => (cards ?? []).filter((c) => c.kind !== "lead_session"), [cards]);
  const byLane = useMemo(() => {
    const groups = new Map(LANES.map((l) => [l, [] as CardData[]]));
    for (const c of memberCards) groups.get(c.lane)?.push(c);
    return groups;
  }, [memberCards]);

  const leadRunning = lead !== null;
  const leadEnabled = workspace?.lead?.enabled ?? true;
  const terminalMissing = (cards ?? []).some((c) => c.terminal_state === "missing");

  const open = (c: CardData) => {
    api.opened(c.id).catch(() => undefined);
  };
  const openTerminal = (c: CardData) => {
    open(c);
    onTerminal(c);
  };

  return (
    <div className="shell">
      <Masthead me={me} workspace={workspace?.workspace ?? null} cards={memberCards} onUsers={onUsers} />
      {!online && (
        <p className="banner" role="status">
          {t("board.offline")}
        </p>
      )}
      {cards === null ? (
        <p className="lanes" role="status">
          {t("board.loading")}
        </p>
      ) : workspace?.workspace === null ? (
        <section className="center">
          <div className="panel">
            <h2>{t("board.no_workspace_title")}</h2>
            <p>{t("board.no_workspace_body")}</p>
            <p>
              <Ltr value="rub up" />
            </p>
          </div>
        </section>
      ) : (
        <main className="lanes" aria-label={t("board.lanes_label")}>
          {leadEnabled && !leadRunning && (
            <p className="lane-empty lead-note" role="note">
              {t("board.no_lead")}
            </p>
          )}
          {lead && (
            <Room
              lead={lead}
              messages={room}
              members={(workspace?.members ?? []).map((m) => m.name)}
              onConversation={openTerminal}
            />
          )}
          {terminalMissing && (
            <p className="lane-empty lead-note" role="note">
              {t("board.terminal_missing")}
            </p>
          )}
          {LANES.map((lane) => {
            const list = byLane.get(lane) ?? [];
            return (
              <section key={lane} className={`lane-${lane}`} aria-labelledby={`lane-${lane}`}>
                <h2 className="lane-title" id={`lane-${lane}`}>
                  <LaneIcon lane={lane} />
                  <span>{t(`lanes.${lane}`)}</span>
                  <span className="lane-count">{list.length}</span>
                </h2>
                {list.length === 0 ? (
                  <p className="lane-empty">{t(`board.empty.${lane}`)}</p>
                ) : (
                  <ul className="lane-list">
                    {list.map((c) => (
                      <Card key={c.id} card={c} elapsed={Math.max(0, (now - receivedAt) / 1000)} onOpen={open} onTerminal={openTerminal} />
                    ))}
                  </ul>
                )}
              </section>
            );
          })}
        </main>
      )}
    </div>
  );
}
