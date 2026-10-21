import { useTranslation } from "react-i18next";

import { stateClass, type DisplayState } from "./displayState";
import { StateIcon } from "./LaneIcon";

// A state as glyph + word, never colour alone (Constitution XII, 005 FR-012). Variants:
// inline (rows, headers, tiles), chip (team strip) and tab, where the word is the tab's
// accessible name and tooltip (the one compact exception FR-012 allows). `observed` is the
// source and age line, already worded by the caller.
export function StateBadge({
  shown,
  variant = "inline",
  observed,
}: {
  shown: { state: DisplayState };
  variant?: "inline" | "chip" | "tab";
  observed?: string | null;
}) {
  const { t } = useTranslation();
  const word = t(`display.${shown.state}`);
  if (variant === "tab") {
    return (
      <span className={`state state-tab ${stateClass(shown.state)}`} data-state={shown.state} title={word}>
        <StateIcon state={shown.state} />
        <span className="visually-hidden">{word}</span>
      </span>
    );
  }
  return (
    <span className={`state state-${variant} ${stateClass(shown.state)}`} data-state={shown.state}>
      <StateIcon state={shown.state} />
      <span className="state-word">{word}</span>
      {observed && <span className="state-observed">{observed}</span>}
    </span>
  );
}
