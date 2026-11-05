import { useRef } from "react";
import { useTranslation } from "react-i18next";

import { Icon } from "../components/Icon";
import { formatCount } from "../components/numbers";
import {
  copyTerminalSelection,
  focusTerminal,
  FONT_MAX,
  FONT_MIN,
  setTerminalFont,
  setTerminalSelecting,
  terminalFocused,
  terminalInput,
  useTerminal,
  useTerminalFont,
} from "./terminal/terminalStore";
import { setTerminalPlace, TERMINAL_PLACES, useTerminalPlace } from "./terminalPlace";

// 010 FR-012, FR-019; 016: a terminal's text size, its place and a phone's key bar, wherever the
// terminal shows: a session's in its head's menu, the console's and a floating window's in their
// own head.

export function TerminalSizeControl() {
  const { t, i18n } = useTranslation();
  const font = useTerminalFont();
  return (
    <span className="terminal-size" role="group" aria-label={t("terminal.size")}>
      <button
        type="button"
        className="button button-quiet icon-button touch-target"
        aria-label={t("terminal.size_down")}
        disabled={font <= FONT_MIN}
        onClick={() => setTerminalFont(font - 1)}
      >
        <Icon name="text_down" size={20} />
      </button>
      <output className="terminal-size-now" aria-live="polite">
        <bdi dir="ltr">{formatCount(font, i18n.language)}</bdi>
      </output>
      <button
        type="button"
        className="button button-quiet icon-button touch-target"
        aria-label={t("terminal.size_up")}
        disabled={font >= FONT_MAX}
        onClick={() => setTerminalFont(font + 1)}
      >
        <Icon name="text_up" size={20} />
      </button>
    </span>
  );
}

export function TerminalPlaceControl({ onChosen }: { onChosen?: () => void }) {
  const { t } = useTranslation();
  const place = useTerminalPlace();
  return (
    <span className="terminal-place" role="group" aria-label={t("terminal.place")}>
      {TERMINAL_PLACES.map((p) => (
        <button
          key={p}
          type="button"
          className="button button-quiet terminal-place-option"
          aria-pressed={place === p}
          onClick={() => {
            if (p === place) return;
            setTerminalPlace(p);
            onChosen?.();
          }}
        >
          {/* Pressed shows a check, never colour alone (XII). */}
          {place === p && <Icon name="check" size={16} />}
          <span>{t(`terminal.place_${p}`)}</span>
        </button>
      ))}
    </span>
  );
}

// Each key sends exactly its one sequence, on a press, into this terminal (``term.input(data,
// true)``, as if typed there). It is the user typing into their own session; it never answers
// anything by itself (Constitution IV). The arrows keep their meaning in right-to-left: they sit in
// a left-to-right group.
export const TERMINAL_KEYS: readonly (readonly [string, string])[] = [
  ["esc", "\x1b"],
  ["tab", "\t"],
  ["shift_tab", "\x1b[Z"], // Claude Code's mode switch
  ["left", "\x1b[D"],
  ["up", "\x1b[A"],
  ["down", "\x1b[B"],
  ["right", "\x1b[C"],
  ["ctrl_c", "\x03"],
  ["enter", "\r"],
];
const ARROWS = new Set(["left", "up", "down", "right"]);
const NAMED = new Set([...ARROWS, "shift_tab"]); // keys whose glyph needs a spoken name

/** Always here on a touch screen (the CSS), so the terminal's first fit already leaves room for it. */
export function TerminalKeys({ termKey }: { termKey: string }) {
  const { t } = useTranslation();
  const state = useTerminal(termKey);
  const typing = useRef(false); // the terminal had focus when a key was pressed
  return (
    <div className="terminal-keys" role="toolbar" aria-label={t("terminal.keys")}>
      {[TERMINAL_KEYS.slice(0, 3), TERMINAL_KEYS.slice(3, 7), TERMINAL_KEYS.slice(7)].map((group, g) => (
        <span key={g} className="terminal-keys-group" dir={g === 1 ? "ltr" : undefined}>
          {group.map(([label, data]) => (
            <button
              key={label}
              type="button"
              className="button button-quiet terminal-key touch-target"
              disabled={!state.canType}
              aria-label={NAMED.has(label) ? t(`terminal.key_name.${label}`) : undefined}
              // The key never takes focus from the terminal, and gives it back only if
              // the terminal had it: the phone keyboard stays as it was, up or down.
              onPointerDown={(e) => {
                e.preventDefault();
                typing.current = terminalFocused(termKey);
              }}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => {
                // A press without a pointer (keyboard) has no pointerdown: read once.
                const refocus = typing.current;
                typing.current = false;
                terminalInput(termKey, data);
                if (refocus) focusTerminal(termKey);
              }}
            >
              {t(`terminal.key.${label}`)}
            </button>
          ))}
        </span>
      ))}
      {/* FR-005: on a phone, touch selects while this is pressed; Copy then takes it. */}
      <span className="terminal-keys-group terminal-keys-select">
        <button
          type="button"
          className="button button-quiet terminal-key touch-target"
          aria-pressed={state.selecting}
          disabled={!state.ready}
          onClick={() => setTerminalSelecting(termKey, !state.selecting)}
        >
          {state.selecting && <Icon name="check" size={14} />}
          {t("terminal.select")}
        </button>
        {state.selecting && (
          <button
            type="button"
            className="button button-quiet terminal-key touch-target"
            disabled={!state.hasSelection}
            onClick={() => copyTerminalSelection(termKey)}
          >
            {t("terminal.copy")}
          </button>
        )}
      </span>
    </div>
  );
}
