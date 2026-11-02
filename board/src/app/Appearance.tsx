import { useCallback, useId, useSyncExternalStore, type RefObject } from "react";
import { useTranslation } from "react-i18next";

import { Icon } from "../components/Icon";
import { Modal } from "../components/Modal";
import { useLayout } from "./layout";
import type { Field } from "./prefs";
import { OPACITY_MAX, OPACITY_MIN, OPACITY_STEP, setTerminalOpacity, useTerminalOpacity } from "./terminalOpacity";
import { PALETTES, type Palette, type Theme } from "./theme";

// 014 US2: how the board looks, in one place (FR-010 to FR-014). A bottom sheet on a phone, a
// dialog from 48rem (Modal variant="sheet"). Header holds the choices and their saving, and opens
// this on ``openAppearance()`` (appearanceStore.ts); every choice applies at once. In order: a
// live preview, Theme, Colours, Style, Effects, the Terminal window (this device's), and what could not
// be saved with Try again.

/** What the system asks for now, kept current (as layout.ts reads its own queries). */
function useMedia(query: string): boolean {
  const subscribe = useCallback(
    (notify: () => void) => {
      if (typeof window === "undefined" || !window.matchMedia) return () => undefined;
      const q = window.matchMedia(query);
      q.addEventListener("change", notify);
      return () => q.removeEventListener("change", notify);
    },
    [query],
  );
  return useSyncExternalStore(
    subscribe,
    () => typeof window !== "undefined" && !!window.matchMedia && window.matchMedia(query).matches,
    () => false,
  );
}

/** 010 FR-005: the palettes as swatch buttons. The chosen one is pressed (aria-pressed) and
 *  carries a check, so it never reads by colour alone; the name is always written. */
export function PaletteSwatches({ value, onChange }: { value: Palette; onChange: (p: Palette) => void }) {
  const { t } = useTranslation();
  return (
    <fieldset className="swatches">
      <legend>{t("settings.colours")}</legend>
      <div className="swatch-row">
        {PALETTES.map((p) => (
          <button
            key={p}
            type="button"
            className="swatch"
            data-swatch={p}
            aria-pressed={value === p}
            onClick={() => onChange(p)}
          >
            <span className="swatch-chip" aria-hidden="true">
              <span />
              <span />
              <span />
            </span>
            <span className="swatch-name">{t(`settings.colours_${p}`)}</span>
            <span className="swatch-check">
              <Icon name="check" size={16} />
            </span>
          </button>
        ))}
      </div>
    </fieldset>
  );
}

// 014: the board's style (comic.css), for the whole board: Plain or Comic style. Each option a
// radio with its name and note, never a colour.
const STYLES = [
  ["plain", "settings.style_plain", null],
  ["comic", "settings.comic_style", "settings.comic_style_note"],
] as const;

export function StyleChoice({ comic, onChange }: { comic: boolean; onChange: (comic: boolean) => void }) {
  const { t } = useTranslation();
  const name = useId();
  return (
    <fieldset className="appearance-effects">
      <legend>{t("settings.style")}</legend>
      {STYLES.map(([v, label, note]) => (
        <label key={v} className="choice">
          <input type="radio" name={name} value={v} checked={comic === (v === "comic")} onChange={() => onChange(v === "comic")} />
          <span>
            <strong>{t(label)}</strong>
            {note && <span className="choice-hint">{t(note)}</span>}
          </span>
        </label>
      ))}
    </fieldset>
  );
}

/** 014 US4: the cloud halo (halo.css), for what floats, whatever the style. A line says when the
 *  system keeps it from being drawn as chosen (FR-012b): hidden for more contrast, still for less
 *  motion. The box stays editable in every case. */
function HaloEffect({ value, onChange }: { value: boolean; onChange: (on: boolean) => void }) {
  const { t } = useTranslation();
  const contrast = useMedia("(prefers-contrast: more)");
  const forced = useMedia("(forced-colors: active)");
  const still = useMedia("(prefers-reduced-motion: reduce)");
  const why = contrast || forced ? "settings.halo_hidden_contrast" : still ? "settings.halo_still_motion" : null;
  return (
    <fieldset className="appearance-effects">
      <legend>{t("settings.effects")}</legend>
      <label className="choice">
        <input type="checkbox" checked={value} onChange={(e) => onChange(e.target.checked)} />
        <span>
          <strong>{t("settings.halo")}</strong>
          <span className="choice-hint">{t("settings.halo_note")}</span>
          {why && <span className="choice-hint choice-why">{t(why)}</span>}
        </span>
      </label>
    </fieldset>
  );
}

/** 014: the floating terminal's opacity on this device (terminalOpacity.ts), a native range. */
function TerminalOpacity() {
  const { t, i18n } = useTranslation();
  const value = useTerminalOpacity();
  const id = useId();
  const noteId = useId();
  const shown = new Intl.NumberFormat(i18n.language, { style: "percent" }).format(value / 100);
  return (
    <fieldset className="appearance-terminal">
      <legend>{t("settings.terminal_window")}</legend>
      <div className="range-field">
        <label htmlFor={id}>{t("settings.terminal_opacity")}</label>
        {/* Seen beside the name; the slider itself says it (aria-valuetext). */}
        <span className="range-value" aria-hidden="true">
          <bdi>{shown}</bdi>
        </span>
      </div>
      <input
        id={id}
        className="range"
        type="range"
        min={OPACITY_MIN}
        max={OPACITY_MAX}
        step={OPACITY_STEP}
        value={value}
        aria-valuetext={shown}
        aria-describedby={noteId}
        onChange={(e) => setTerminalOpacity(Number(e.target.value))}
      />
      <p id={noteId} className="choice-hint">
        {t("settings.terminal_opacity_note")}
      </p>
    </fieldset>
  );
}

// The name of the group each preference belongs to, for "Not saved: …" (FR-013).
const GROUP: Record<Field, string> = {
  locale: "settings.language",
  theme: "settings.theme",
  palette: "settings.colours",
  comic: "settings.style",
  halo: "settings.effects",
};

export function Appearance({
  theme,
  palette,
  comic,
  halo,
  onTheme,
  onPalette,
  onComic,
  onHalo,
  failed,
  onRetry,
  onClose,
  returnFocus,
}: {
  theme: Theme;
  palette: Palette;
  comic: boolean;
  halo: boolean;
  onTheme: (v: Theme) => void;
  onPalette: (v: Palette) => void;
  onComic: (on: boolean) => void;
  onHalo: (on: boolean) => void;
  /** The choices not saved (empty: all saved). */
  failed: ReadonlySet<Field>;
  onRetry: () => void;
  onClose: () => void;
  /** Where focus goes when it closes: what opened it, or the account button if that has gone
   *  (FR-014; Header sets it as it closes). */
  returnFocus?: RefObject<HTMLElement | null>;
}) {
  const { t, i18n } = useTranslation();
  const dark = useMedia("(prefers-color-scheme: dark)");
  const phone = useLayout() === "phone"; // a phone's terminal is always the solid full sheet
  const previewId = useId();
  const themeName = useId();
  const groups = [...new Set([...failed].map((f) => t(GROUP[f])))];
  const what = new Intl.ListFormat(i18n.language, { type: "conjunction" }).format(groups);
  return (
    <Modal variant="sheet" title={t("settings.appearance")} className="appearance" onClose={onClose} returnFocus={returnFocus}>
      <div className="appearance-body">
        {/* FR-012a: drawn in the current mode, palette and effects, so it changes as they do. */}
        <div className="appearance-preview" role="group" aria-labelledby={previewId}>
          <p id={previewId} className="appearance-legend">
            {t("settings.preview")}
          </p>
          <div className="appearance-samples">
            <div className="appearance-sample" data-halo-tone="tool" data-halo-size="sm">
              <p className="action-title">{t("palette.title")}</p>
              <p className="action-body">{t("settings.preview_tool_body")}</p>
            </div>
            <div className="action-card action-waiting appearance-sample" data-halo-tone="needs" data-halo-size="sm">
              <p className="action-title">{t("nav.needs_you")}</p>
              <p className="action-body">{t("settings.preview_needs_body")}</p>
            </div>
          </div>
        </div>
        <fieldset className="segmented">
          <legend>{t("settings.theme")}</legend>
          {(["system", "light", "dark"] as const).map((v) => (
            <label key={v} className="segment">
              <input type="radio" name={themeName} value={v} checked={theme === v} onChange={() => onTheme(v)} />
              <span>
                {v === "system"
                  ? t(dark ? "settings.theme_system_now_dark" : "settings.theme_system_now_light")
                  : t(`settings.theme_${v}`)}
              </span>
            </label>
          ))}
        </fieldset>
        <PaletteSwatches value={palette} onChange={onPalette} />
        <StyleChoice comic={comic} onChange={onComic} />
        <HaloEffect value={halo} onChange={onHalo} />
        {!phone && <TerminalOpacity />}
        {/* The status is always there, so what it says when a save fails is announced. */}
        <div className="appearance-unsaved">
          <p role="status">{failed.size > 0 ? t("settings.not_saved_what", { what }) : null}</p>
          {failed.size > 0 && (
            <button type="button" className="button" onClick={onRetry}>
              {t("wizard.try_again")}
            </button>
          )}
        </div>
      </div>
    </Modal>
  );
}
