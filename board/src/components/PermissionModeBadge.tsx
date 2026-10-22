import { useId } from "react";
import { useTranslation } from "react-i18next";

import type { CardPermissionMode } from "../api";
import { useStateText } from "./stateText";
import { showWhy } from "./WhyNote";

// A permission mode set outside Rubban (010 FR-021, US8; Constitution IV): when a session's own
// hooks report a mode other than default or plan, the board says so while it lasts, on the tile,
// the thread head and the queue row. The badge is shape + word, never colour alone (XII), and
// carries where the reading came from and how old it is (V). Shown only: nothing here, or
// anywhere on the board, acts on the mode or switches it.
//
// Two forms. "inline" (default) is plain text, safe inside a link (a tile, a queue row): the word,
// then the source and age in small type. "press" is for a cramped head (the phone's thread): the
// word alone, and a press says the source and age on screen (a touch screen never shows a title).

// The modes the catalogue has words for (plan.mode.value.*). Any other non-default value is said
// generically: a raw protocol code is never shown as if it were a word (XI).
const NAMED = new Set(["acceptEdits", "auto", "dontAsk", "bypassPermissions"]);

/** Whether a reported mode is one the board must show: known, and neither default nor plan. */
export function modeShown(mode: CardPermissionMode | null | undefined): mode is CardPermissionMode & { value: string } {
  const value = mode?.value ?? null;
  return value !== null && value !== "" && value !== "default" && value !== "plan";
}

/** A steering wheel's rim and hub: the same mark the plan panel uses for a mode it has no chart for. */
function ModeGlyph() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <circle cx="12" cy="12" r="8" fill="none" stroke="currentColor" strokeWidth="2" />
      <circle cx="12" cy="12" r="2.5" fill="currentColor" />
      <path d="M12 4v5.5M5.2 15.5l4.6-2.4M18.8 15.5l-4.6-2.4" fill="none" stroke="currentColor" strokeWidth="2" />
    </svg>
  );
}

export function PermissionModeBadge({
  mode,
  variant = "inline",
}: {
  mode: CardPermissionMode | null | undefined;
  variant?: "inline" | "press";
}) {
  const { t } = useTranslation();
  const text = useStateText();
  const id = useId();
  if (!modeShown(mode)) return null;
  const word = NAMED.has(mode.value) ? t(`plan.mode.value.${mode.value}`) : t("permission_mode.other");
  // Its age on the service clock, from when the hook reported it (the same reading on a card and
  // on a summary row).
  const observed = text.observed({ source: mode.source, ageSeconds: null, at: mode.at });
  if (variant === "press")
    return (
      <>
        <button
          type="button"
          className="mode-flag mode-flag-press touch-target"
          data-mode={mode.value}
          aria-describedby={observed ? `${id}-src ${id}-hint` : `${id}-hint`}
          onClick={(e) => showWhy(t("permission_mode.note", { mode: word, observed: observed ?? t("source.unknown") }), e.currentTarget)}
        >
          <ModeGlyph />
          <span className="visually-hidden">{t("permission_mode.label")} </span>
          <span className="mode-flag-word">{word}</span>
        </button>
        {/* Outside the button, so its name stays the mode and these stay its description. */}
        {observed && (
          <span className="visually-hidden" id={`${id}-src`}>
            {observed}
          </span>
        )}
        <span className="visually-hidden" id={`${id}-hint`}>
          {t("permission_mode.hint")}
        </span>
      </>
    );
  return (
    <span className="mode-flag" data-mode={mode.value}>
      <span className="mode-flag-mark">
        <ModeGlyph />
        <span className="visually-hidden">{t("permission_mode.label")} </span>
        <span className="mode-flag-word">{word}</span>
      </span>
      {observed && <span className="mode-flag-src">{observed}</span>}
      <span className="visually-hidden">{t("permission_mode.hint")}</span>
    </span>
  );
}
