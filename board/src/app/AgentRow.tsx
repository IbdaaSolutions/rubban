import type { ReactNode } from "react";

import { stateClass, type Shown } from "../components/displayState";
import { StateIcon } from "../components/LaneIcon";
import { StatePress } from "../components/StatePress";

// 016 FR-020 to FR-022: one row of the sidebar. A link to the session or the item, its shape at the
// start, and its state as a press beside the link, never inside it. The name gives way before the
// word and age do (a long name is cut, then the state takes a line of its own): they never clip.
export function AgentRow({
  name,
  fullName,
  href,
  shown,
  word,
  selected = false,
  sub = false,
  shortcut,
  marks,
  note,
  extra,
}: {
  name: ReactNode;
  /** The whole name, for a pointer's title when it had to be cut. */
  fullName: string;
  href: string | undefined;
  shown: Shown;
  word?: string;
  selected?: boolean;
  /** One of the lead's: drawn under it (FR-030). */
  sub?: boolean;
  shortcut?: string;
  /** What stays visible beside the name at rest (the lock). */
  marks?: ReactNode;
  /** A small line beside the name (the project of a needs-you row). */
  note?: ReactNode;
  /** A control beside the row, never inside its link (Add). */
  extra?: ReactNode;
}) {
  return (
    <li className={`side-row${sub ? " is-sub" : ""}${selected ? " is-selected" : ""}`} data-state={shown.state}>
      <a className="side-link touch-target" href={href} aria-current={selected ? "page" : undefined} aria-keyshortcuts={shortcut} title={fullName}>
        <span className={`side-glyph state ${stateClass(shown.state)}`} aria-hidden="true">
          <StateIcon state={shown.state} />
        </span>
        <span className="side-name">{name}</span>
        {marks}
        {note && <span className="side-note">{note}</span>}
      </a>
      <StatePress shown={shown} word={word} />
      {extra}
    </li>
  );
}
