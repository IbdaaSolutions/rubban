import { useTranslation } from "react-i18next";

import type { Shown } from "./displayState";
import { stateClass } from "./displayState";
import { StateIcon } from "./LaneIcon";
import { Ltr } from "./Ltr";
import { useStateText } from "./stateText";

// Every agent's state in one line (005, the Lead's thread on a phone): glyph, name, word and age,
// each a way into that agent's thread. It scrolls sideways; the page never does.
// 011: a conversation's roster uses it too, under its own label, with the roster's word for an
// agent no session runs for here (not started, busy in another conversation).
export function TeamStrip({
  items,
  label,
}: {
  items: { thread: string; name: string; lead: boolean; href: string; shown: Shown; word?: string }[];
  label?: string;
}) {
  const { t } = useTranslation();
  const text = useStateText();
  return (
    <nav className="team-strip" aria-label={label ?? t("deck.team")}>
      <ul>
        {items.map((i) => (
          <li key={i.thread}>
            <a className={`team-chip touch-target${i.shown.state === "waiting_on_me" ? " is-attention" : ""}`} href={i.href}>
              <span className={`state ${stateClass(i.shown.state)}`} aria-hidden="true">
                <StateIcon state={i.shown.state} />
              </span>
              <strong>{i.lead ? i.name : <Ltr value={i.name} />}</strong>
              <span className="team-chip-word">{i.word ?? t(`display.${i.shown.state}`)}</span>
              <span className="team-chip-age">{text.age(i.shown)}</span>
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
